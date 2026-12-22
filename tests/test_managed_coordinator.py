from copy import deepcopy
import hashlib
import json
import logging
import os
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from pokesim.app import trade_settings
from pokesim.app.coordinator import STALLED_TRAVEL_SECONDS, SUMMARY_SECONDS, Coordinator, travel_failures
from pokesim.app.registry import Registry, identifier
from pokesim.interactions.cable_metadata import ADAPTER_ID


class Peer:
    def __init__(self, aid, key):
        self.aid = aid
        self.key = key
        self.calls = []
        self.records = {}
        self.failures = {}
        self.owned = [1]
        self.dex = 2
        self.offer = {}
        self.outgoing = {'struct': '00', 'nickname': '00', 'trainer': '00'}
        self.generation = 1
        self.capsule_ready = False
        self.manual_reason = ''
        self.trade_blocked = ''
        self.pokemon = [{'trade_key': key, 'dex': 2, 'name': 'Ivysaur', 'location': 'box', 'box': 1, 'slot': 1,
                         'cartridge_generation': 1, 'blocked': None},
                        {'trade_key': 'party-' + key, 'dex': 25, 'name': 'Pikachu', 'location': 'party', 'slot': 1,
                         'cartridge_generation': 1, 'blocked': None}]
        self.prepared = []

    def request(self, method, path, data=None, timeout=None):
        operation = path.rsplit('/', 1)[-1]
        self.calls.append(operation)
        if self.failures.get(operation, 0):
            self.failures[operation] -= 1
            raise RuntimeError('Injected ' + operation + ' failure')
        if operation == 'inventory':
            if self.trade_blocked:
                return {'offers': [], 'owned': self.owned, 'trade_blocked': self.trade_blocked}
            return {'offers': [{'trade_key': self.key, 'dex': self.dex, 'arrived_dex': self.dex,
                                **self.offer}], 'owned': self.owned}
        if operation == 'manual-inventory':
            return {'adventure_id': self.aid, 'cartridge_generation': self.generation, 'holding': False,
                    'time_capsule_ready': self.capsule_ready, 'reason': self.manual_reason,
                    'pokemon': deepcopy(self.pokemon)}
        if operation == 'collection_demand':
            self.collection_requests = data['requests']
            self.collection_payload = data
            return {'requests': data['requests']}
        if operation == 'would_keep':
            return {'keep': True}
        tid = data['id']
        if operation == 'prepare':
            self.prepared.append(dict(data))
            result = {'id': tid, 'phase': 'prepared', 'plan_digest': data['plan_digest'], 'selected_key': data['selected_key'],
                'source': {'adventure_id': self.aid, 'rom_path': '/rom', 'checkpoint_path': '/state',
                           'checkpoint_sha256': 'original', 'party_slot': 0, 'selected_key': data['selected_key']},
                'outgoing': deepcopy(self.outgoing)}
            self.records[tid] = result
        elif operation == 'stage':
            self.records[tid].update(phase='staged', attempt_id=data['attempt_id'], staged=data['result'])
        elif operation == 'apply':
            self.records[tid].update(phase='applied', decision='COMMIT')
        elif operation == 'release':
            self.records[tid].update(phase='released')
        elif operation == 'abort':
            self.records.setdefault(tid, {'id': tid}).update(phase='aborted', decision='ABORT')
        return deepcopy(self.records[tid])


class Supervisor:
    def __init__(self, registry, peers):
        self.registry = registry
        self.peers = peers
        self.starts = []
        self.stops = []

    def child(self, aid):
        return self.peers[aid]

    def start(self, aid, recovery=False):
        self.starts.append((aid, recovery))
        assert recovery

    def stop(self, aid, preserve_desired=False, only_if_stopped=False):
        if only_if_stopped and self.registry.adventure(aid)['desired_state'] != 'stopped':
            return None
        self.stops.append(aid)
        return self.registry.transition(aid, 'stopped', 'test setup')


def test_collection_requests_work_for_one_or_multiple_adventures(setup):
    c = setup.coordinator
    left, right = setup.data['left_id'], setup.data['right_id']
    c._refresh_collection_demand([(left, {'owned': list(range(1, 152))}),
                                 (right, {'owned': [dex for dex in range(1, 152) if dex != 69]})])
    assert setup.peers[left].collection_requests == {'69': 1}
    assert setup.peers[right].collection_requests == {}
    c._refresh_collection_demand([(left, {'owned': list(range(1, 152))})])
    assert setup.peers[left].collection_requests == {}


def test_a_game_left_out_of_automatic_trades_asks_nothing_of_the_others(setup):
    """Live, a postgame Gold run spent two game hours catching the same species for a stuck Red whose
    trades all ran out their travel deadline, and each copy left in a trade with another game."""
    c = setup.coordinator
    left, right = setup.data['left_id'], setup.data['right_id']
    c._refresh_collection_demand([
        (left, {'owned': [dex for dex in range(1, 152) if dex != 70], 'offers': [{'trade_key': 'a', 'dex': 69}]}),
        (right, {'owned': [dex for dex in range(1, 152) if dex != 69], 'offers': [{'trade_key': 'b', 'dex': 70}]})],
        {right})
    assert setup.peers[left].collection_requests == {}
    assert setup.peers[left].collection_payload['supply'] == []
    # It is still asked to collect for the others.
    assert setup.peers[right].collection_requests == {'70': 1}
    assert setup.peers[right].collection_payload['supply'] == [69]


def test_a_game_whose_trades_keep_running_out_of_travel_time_drops_out_of_the_demand(setup):
    c, left, right = setup.coordinator, setup.data['left_id'], setup.data['right_id']
    for _ in range(2):
        row = c.propose({**setup.data, 'request_id': identifier()})
        setup.registry.update_transaction(row['id'], phase='aborted', decision='ABORT',
                                          error=f'Cable Club preparation exceeded its travel deadline (adventure {left})')
    assert c.schedule_once() is None
    # Both games miss everything but Bulbasaur. Only the one that can still trade is collected for.
    assert setup.peers[right].collection_requests == {}
    assert setup.peers[left].collection_requests == {str(dex): 1 for dex in range(2, 152)}


def test_a_pass_asks_every_adventure_at_the_same_time(setup):
    """A worker answers between two steps of its game, so each request first waits for the step under way.
    Measured with 8 adventures, asking them one after another spent 5.6 s of a 7.4 s pass on those waits."""
    together = {operation: threading.Barrier(len(setup.peers), timeout=5) for operation in ('inventory', 'collection_demand')}
    for peer in setup.peers.values():
        # Neither offers anything, so the pass picks no trade.
        peer.trade_blocked = 'In a battle'
        def request(method, path, data=None, timeout=None, ask=peer.request):
            barrier = together.get(path.rsplit('/', 1)[-1])
            if barrier is not None:
                barrier.wait()
            return ask(method, path, data, timeout)
        peer.request = request
    assert setup.coordinator.schedule_once() is None
    assert not any(barrier.broken for barrier in together.values())
    assert all(peer.calls.count('collection_demand') == 1 for peer in setup.peers.values())


@pytest.fixture
def setup(tmp_path):
    registry = Registry(tmp_path)
    registry.add_rom('rom', 'sha', 'red')
    games = [registry.create(name, 'rom', {}, identifier()) for name in ['First Red', 'Second Red']]
    for game in games:
        registry.transition(game['id'], 'running', 'test setup', desired_state='running')
    peers = {game['id']: Peer(game['id'], str(index)) for index, game in enumerate(games)}
    supervisor = Supervisor(registry, peers)
    manager = SimpleNamespace(root=tmp_path, registry=registry, supervisor=supervisor, suspended=False,
                              assets=SimpleNamespace(game_data_dir=tmp_path), maintenance=threading.RLock())
    announced = []
    manager.notifications = SimpleNamespace(trade_completed=lambda row, display: announced.append(row['id']))
    coordinator = Coordinator(manager)
    cable_calls = []
    def cable(row, plan):
        cable_calls.append(row['id'])
        return {'status': 'verified', 'schema_version': 1, 'interaction_id': row['id'],
                'attempt_id': row['plan']['attempt_id'], 'adapter_id': ADAPTER_ID,
                'plan_sha256': hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
                'participants': {aid: {'adventure_id': aid, 'checkpoint_sha256': 'new-' + aid}
                                 for aid in row['plan']['participants']}}
    coordinator._run_cable = cable
    data = {'left_id': games[0]['id'], 'right_id': games[1]['id'], 'left_key': '0', 'right_key': '1', 'request_id': identifier()}
    yield SimpleNamespace(coordinator=coordinator, registry=registry, peers=peers, supervisor=supervisor,
                          data=data, cable_calls=cable_calls, manager=manager, announced=announced)
    coordinator.close()
    registry.close()


@pytest.mark.parametrize('versions, variant', [(('yellow', 'yellow'), 'yellow'), (('red', 'yellow'), 'red'),
                                               (('yellow', 'gold'), 'yellow'), (('red', 'blue'), 'red')])
def test_cable_worker_reads_yellow_maps_only_when_every_gen1_side_is_yellow(setup, monkeypatch, versions, variant):
    from pokesim.app import coordinator as module
    from pokesim.game_data import VARIANT_ENV
    c, registry = setup.coordinator, setup.registry
    participants = []
    for index, version in enumerate(versions):
        registry.add_rom(version + '-rom', 'sha-' + version, version)
        participants.append(registry.create(f'{version} {index}', version + '-rom', {}, identifier())['id'])
    seen = {}
    def popen(command, **kwargs):
        seen.update(kwargs['env'])
        raise OSError('stop before running')
    monkeypatch.setattr(module.subprocess, 'Popen', popen)
    monkeypatch.setenv(VARIANT_ENV, 'yellow' if variant == 'red' else 'red')
    row = {'id': identifier(), 'plan': {'attempt_id': identifier(), 'participants': participants}}
    with pytest.raises(OSError):
        Coordinator._run_cable(c, row, {})
    assert seen[VARIANT_ENV] == variant


def test_same_request_is_idempotent_and_different_selection_is_rejected(setup):
    c = setup.coordinator
    row = c.propose(setup.data)
    assert c.propose(setup.data)['id'] == row['id']
    with pytest.raises(ValueError, match='another exchange'):
        c.propose({**setup.data, 'left_key': 'changed'})
    with pytest.raises(ValueError, match='current Cable Club'):
        c.propose({**setup.data, 'request_id': identifier()})
    assert c.reserved(setup.data['left_id'])


def test_a_trade_waits_for_a_grant_under_way(setup):
    """A grant holds the adventure's turn while the worker takes control. The trade sees its lease."""
    from pokesim.app.coordinator import Waiting
    from pokesim.app.lease import Leases
    leases = setup.manager.leases = Leases(setup.manager)
    aid, entered = setup.data['left_id'], threading.Event()

    def grant():
        with leases.turn(aid):
            entered.set()
            threading.Event().wait(0.3)
            with leases.lock:
                leases.leases[aid] = SimpleNamespace(user_id='someone', queue=[])
    granting = threading.Thread(target=grant, daemon=True)
    granting.start()
    assert entered.wait(5)
    with pytest.raises(Waiting, match='by hand'):
        setup.coordinator.propose(setup.data)
    granting.join(5)
    assert not setup.coordinator.reserved(aid)


def test_a_hand_picked_trade_never_waits_on_a_worker_under_its_locks(setup):
    """The trade ends the lease and the worker hears in the background, so a hung worker holds
    up neither maintenance nor the trade."""
    from pokesim.app.lease import Lease, Leases
    leases = setup.manager.leases = Leases(setup.manager)
    aid, asked, answer = setup.data['left_id'], threading.Event(), threading.Event()
    leases.leases[aid] = Lease('someone', 'Someone', 0, 0, 0)
    peer = setup.peers[aid]
    original = peer.request

    def hung(method, path, data=None, timeout=None, headers=None):
        if path == '/api/control':
            asked.set()
            answer.wait(10)
            return {'ok': True, 'applied': True}
        return original(method, path, data, timeout)
    peer.request = hung
    made = []
    proposing = threading.Thread(target=lambda: made.append(setup.coordinator.propose({**manual_request(setup), 'manual': True})),
                                 daemon=True)
    try:
        proposing.start()
        assert asked.wait(5)
        # The worker is still deciding, and maintenance is free.
        assert setup.manager.maintenance.acquire(timeout=5)
        setup.manager.maintenance.release()
        proposing.join(5)
        assert made and not leases.holder(aid)
    finally:
        answer.set()
        proposing.join(5)


def test_a_hand_picked_trade_prepares_once_the_worker_left_manual_control(setup):
    """The trade ended the lease under its locks. Preparing waits, with no lock held, for the
    worker to run the end of manual control, since a game under it cannot prepare."""
    from pokesim.app.lease import Lease, Leases
    leases = setup.manager.leases = Leases(setup.manager)
    aid, answer, reached = setup.data['left_id'], threading.Event(), threading.Event()
    leases.leases[aid] = Lease('someone', 'Someone', 0, 0, 0)
    peer = setup.peers[aid]
    original, order = peer.request, []

    def hung(method, path, data=None, timeout=None, headers=None):
        if path == '/api/control':
            answer.wait(10)
            order.append('control')
            return {'ok': True, 'applied': True}
        if path.endswith('/prepare'):
            order.append('prepare')
            reached.set()
        return original(method, path, data, timeout)
    peer.request = hung
    settle = leases.settle

    def waiting(*args):
        reached.set()
        return settle(*args)
    leases.settle = waiting
    row = setup.coordinator.propose({**manual_request(setup), 'manual': True})
    running = threading.Thread(target=setup.coordinator.execute, args=(row['id'],), daemon=True)
    try:
        running.start()
        assert reached.wait(5)
        assert 'prepare' not in order
    finally:
        answer.set()
    running.join(10)
    assert order[:2] == ['control', 'prepare']


def test_a_cancel_ends_the_wait_for_a_worker_to_leave_manual_control(setup):
    """The worker never runs the end of manual control. A Cancel stops the trade waiting for it,
    so it waits neither for the 15 minute preparation limit nor for the trade lock."""
    from pokesim.app.lease import Lease, Leases
    leases = setup.manager.leases = Leases(setup.manager)
    aid, answer, waiting = setup.data['left_id'], threading.Event(), threading.Event()
    leases.leases[aid] = Lease('someone', 'Someone', 0, 0, 0)
    peer = setup.peers[aid]
    original = peer.request

    def hung(method, path, data=None, timeout=None, headers=None):
        if path == '/api/control':
            answer.wait(30)
            return {'ok': True, 'applied': True}
        return original(method, path, data, timeout)
    peer.request = hung
    settle = leases.settle

    def reached(*args):
        waiting.set()
        return settle(*args)
    leases.settle = reached
    row = setup.coordinator.propose({**manual_request(setup), 'manual': True})
    running = threading.Thread(target=setup.coordinator.execute, args=(row['id'],), daemon=True)
    cancelling = threading.Thread(target=setup.coordinator.cancel, args=(row['id'],), daemon=True)
    try:
        running.start()
        assert waiting.wait(5)
        cancelling.start()
        cancelling.join(5)
        assert not cancelling.is_alive()
        running.join(5)
        assert not running.is_alive()
        assert setup.registry.transaction(row['id'])['decision'] == 'ABORT'
    finally:
        answer.set()


def test_a_trade_that_stops_the_adventure_leaves_no_pause_for_its_next_run(setup):
    """The owner stopped the adventure during the trade, after the trade ended a lease into
    a Pause. The trade stops it, and the next Start hears nothing from that run."""
    from pokesim.app.lease import Desired, Leases
    leases = setup.manager.leases = Leases(setup.manager)
    aid = setup.data['left_id']
    row = setup.coordinator.propose(setup.data)
    leases.desired[aid] = Desired('pause', leases.advance(aid), confirmed=True, boot='first')
    setup.registry.update(aid, desired_state='stopped')
    assert setup.coordinator.execute(row['id'])['phase'] == 'completed'
    assert aid in setup.supervisor.stops
    assert leases.intended(aid) is None


def test_a_stop_that_fails_after_a_trade_leaves_no_pause_for_the_next_run(setup):
    """The trade ended a lease into a Pause and the owner stopped the adventure. The stop
    after the trade fails, and the next Start still hears nothing from that run."""
    from pokesim.app.lease import Desired, Leases
    leases = setup.manager.leases = Leases(setup.manager)
    aid = setup.data['left_id']
    row = setup.coordinator.propose(setup.data)
    leases.desired[aid] = Desired('pause', leases.advance(aid), confirmed=True, boot='first')

    def failing(aid, **options):
        setup.registry.transition(aid, 'failed', 'test setup', error='Worker exited with code 1')
        raise RuntimeError('Worker exited with code 1')
    setup.supervisor.stop = failing
    setup.registry.update(aid, desired_state='stopped')
    assert setup.coordinator.execute(row['id'])['phase'] == 'completed'
    assert leases.intended(aid) is None


def test_a_stop_that_fails_after_a_trade_still_stops_the_other_adventure(setup):
    """Both owners stopped their adventure during the trade. The first stop fails, and the
    finished trade still stops the second, stays final and keeps no error of its own."""
    left, right = setup.data['left_id'], setup.data['right_id']
    row = setup.coordinator.propose(setup.data)
    stop = setup.supervisor.stop

    def failing(aid, **options):
        if aid == left:
            setup.registry.transition(aid, 'failed', 'test setup', error='Worker exceeded the shutdown deadline')
            raise RuntimeError('Worker exceeded the shutdown deadline')
        return stop(aid, **options)
    setup.supervisor.stop = failing
    for aid in (left, right):
        setup.registry.update(aid, desired_state='stopped')
    setup.coordinator.execute(row['id'])
    stored = setup.registry.transaction(row['id'])
    assert stored['phase'] == 'completed' and stored['error'] is None
    assert setup.supervisor.stops == [right]
    assert setup.registry.adventure(left)['state'] == 'failed'


def test_a_start_just_before_the_stop_after_a_trade_keeps_the_adventure_running(setup):
    """The owner stopped the adventure during the trade, then started it again just as the
    trade went to stop it. The Start wins, and the adventure stays wanted running."""
    from pokesim.app.supervisor import Supervisor as Real
    aid = setup.data['left_id']
    real = Real(setup.registry, None, 'http://127.0.0.1:1')
    lock, started = real._lock(aid), threading.Event()

    class Starting:
        # The owner's Start gets in just before the stop takes the adventure's lock.
        def __enter__(self):
            if not started.is_set():
                started.set()
                setup.registry.update(aid, desired_state='running')
            return lock.__enter__()

        def __exit__(self, *details):
            return lock.__exit__(*details)
    real._lock = lambda _: Starting()
    setup.supervisor.stop = real.stop
    row = setup.coordinator.propose(setup.data)
    setup.registry.update(aid, desired_state='stopped')
    assert setup.coordinator.execute(row['id'])['phase'] == 'completed'
    assert started.is_set()
    assert setup.registry.adventure(aid)['desired_state'] == 'running'


def test_both_stages_precede_commit_and_both_apply_precede_release(setup):
    c = setup.coordinator
    row = c.propose(setup.data)
    observed = []
    for peer in setup.peers.values():
        original = peer.request
        def request(method, path, data=None, timeout=None, original=original):
            operation = path.rsplit('/', 1)[-1]
            if operation == 'stage':
                assert setup.registry.transaction(row['id'])['decision'] is None
            if operation == 'apply':
                assert setup.registry.transaction(row['id'])['decision'] == 'COMMIT'
                assert observed.count('stage') == 2
            if operation == 'release':
                assert observed.count('apply') == 2
            observed.append(operation)
            return original(method, path, data, timeout)
        peer.request = request
    result = c.execute(row['id'])
    assert result['phase'] == 'completed'
    assert result['decision'] == 'COMMIT'
    assert not c.reserved(setup.data['left_id'])
    calls = len(observed)
    assert c.execute(row['id'])['phase'] == 'completed'
    assert len(observed) == calls
    assert setup.cable_calls == [row['id']]
    assert setup.announced == [row['id']]


def test_failed_second_stage_aborts_without_applying_either_output(setup):
    setup.peers[setup.data['right_id']].failures['stage'] = 1
    row = setup.coordinator.propose(setup.data)
    result = setup.coordinator.execute(row['id'])
    assert result['decision'] == 'ABORT'
    assert result['phase'] == 'aborted'
    assert all('apply' not in peer.calls for peer in setup.peers.values())
    assert all(peer.records[row['id']]['phase'] == 'aborted' for peer in setup.peers.values())


def test_partial_commit_recovery_replays_staged_results_without_another_cable_trade(setup):
    setup.peers[setup.data['right_id']].failures['apply'] = 2
    row = setup.coordinator.propose(setup.data)
    result = setup.coordinator.execute(row['id'])
    assert result['decision'] == 'COMMIT'
    assert result['phase'] == 'recovering'
    assert setup.coordinator.reserved(setup.data['left_id'])
    assert all('release' not in peer.calls for peer in setup.peers.values())
    with pytest.raises(ValueError, match='committed'):
        setup.coordinator.cancel(row['id'])
    result = setup.coordinator.recover_one(row['id'])
    assert result['phase'] == 'completed'
    assert setup.cable_calls == [row['id']]
    assert all(recovery for _, recovery in setup.supervisor.starts)


def test_cancel_before_execution_durably_aborts_both_participants(setup):
    row = setup.coordinator.propose(setup.data)
    result = setup.coordinator.cancel(row['id'])
    assert result['decision'] == 'ABORT'
    assert result['phase'] == 'aborted'
    assert setup.cable_calls == []


def test_recovery_aborts_undecided_intent_and_preserves_stop_request(setup):
    row = setup.coordinator.propose(setup.data)
    setup.registry.update(setup.data['left_id'], desired_state='stopped')
    result = setup.coordinator.recover_one(row['id'])
    assert result['phase'] == 'aborted'
    assert setup.data['left_id'] in setup.supervisor.stops
    assert setup.registry.adventure(setup.data['right_id'])['state'] == 'running'
    assert setup.cable_calls == []


def test_failed_abort_keeps_reservation_until_peer_recovers(setup):
    row = setup.coordinator.propose(setup.data)
    setup.peers[setup.data['right_id']].failures['abort'] = 1
    result = setup.coordinator.recover_one(row['id'])
    assert result['phase'] == 'recovering'
    assert result['decision'] == 'ABORT'
    assert setup.coordinator.reserved(setup.data['right_id'])
    assert setup.coordinator.recover_one(row['id'])['phase'] == 'aborted'


def test_wrong_attempt_manifest_cannot_commit(setup):
    original = setup.coordinator._run_cable
    setup.coordinator._run_cable = lambda row, plan: {**original(row, plan), 'attempt_id': 'stale'}
    row = setup.coordinator.propose(setup.data)
    result = setup.coordinator.execute(row['id'])
    assert result['decision'] == 'ABORT'
    assert all('stage' not in peer.calls for peer in setup.peers.values())


def test_selection_respects_current_owner_eligibility(setup):
    with pytest.raises(ValueError, match='no longer eligible'):
        setup.coordinator.propose({**setup.data, 'left_key': 'locked-or-protected'})
    assert setup.registry.transactions() == []


def test_scheduler_uses_useful_eligible_offers_and_cooldown(setup):
    c = setup.coordinator
    result = c.schedule_once()
    assert result['phase'] == 'completed'
    assert c.schedule_once() is None
    assert len(setup.cable_calls) == 1


def test_scheduler_leaves_out_a_stalled_game_until_it_makes_progress_again(setup, monkeypatch):
    """Live, a game stuck in a battle that never ended was picked for three trades in under an
    hour, and each one ran out its travel deadline. Its partner waited for nothing each time."""
    import pokesim.app.coordinator as coordinator
    monkeypatch.setattr(coordinator, 'COOLDOWN_SECONDS', 0)
    c, left = setup.coordinator, setup.data['left_id']
    row = c.propose(setup.data)
    setup.registry.update_transaction(row['id'], phase='aborted', decision='ABORT',
                                      error=f'Cable Club preparation exceeded its travel deadline (adventure {left})')
    setup.registry.update(left, summary={'stalled': True})
    calls = len(setup.cable_calls)
    assert c.schedule_once() is None
    assert len(setup.cable_calls) == calls
    # The stalled game still counts towards what the other is asked to collect.
    assert all('collection_demand' in peer.calls for peer in setup.peers.values())
    setup.registry.update(left, summary={'stalled': False})
    assert c.schedule_once()['phase'] == 'completed'


def test_a_stalled_game_that_can_still_travel_keeps_trading(setup):
    """Red, Blue and Yellow have no waiting state, so a game whose next Pokédex entry needs a
    trade can show as stalled. Leaving it out on the flag alone would never trade it."""
    setup.registry.update(setup.data['left_id'], summary={'stalled': True})
    assert setup.coordinator.schedule_once()['phase'] == 'completed'


def test_a_late_trade_leaves_a_stalled_game_out_for_two_hours_at_most():
    left, right = 'a' * 32, 'b' * 32
    late = {'plan': {'left_id': left, 'right_id': right}, 'phase': 'aborted', 'decision': 'ABORT',
            'updated_at': 1000.0, 'error': f'Cable Club preparation exceeded its travel deadline (adventure {left})'}
    assert travel_failures([late], now=1000.0 + 60) == {left}
    assert travel_failures([late], now=1000.0 + STALLED_TRAVEL_SECONDS) == set()
    traded = {'plan': {'left_id': left, 'right_id': right}, 'phase': 'completed', 'decision': 'COMMIT',
              'updated_at': 1100.0, 'error': None}
    assert travel_failures([late, traded], now=1200.0) == set()
    other = {**late, 'error': f'No supported walking route to the Cable Club (adventure {left})'}
    assert travel_failures([other], now=1060.0) == set()


def test_a_trade_the_owner_chose_still_reaches_a_stalled_game(setup, monkeypatch):
    c = setup.coordinator
    setup.registry.update(setup.data['left_id'], summary={'stalled': True})
    monkeypatch.setattr(c, '_kick_manual', lambda: None)    # Only the scheduler drives the queue here.
    entry = c.enqueue_manual(manual_request(setup))
    assert c.schedule_once()['id'] == entry['id']
    assert c.manual_status(entry['id'])['phase'] == 'completed'


def test_a_stalled_game_that_ran_out_of_travel_time_is_named_as_stuck(setup):
    c, left = setup.coordinator, setup.data['left_id']
    row = c.propose(setup.data)
    setup.registry.update_transaction(row['id'], phase='aborted', decision='ABORT',
                                      error=f'Cable Club preparation exceeded its travel deadline (adventure {left})')
    setup.registry.update(left, summary={'stalled': True})
    message = c.status()['attention']['message']
    assert 'First Red (Red) took too long' in message
    assert 'looks stuck, so automatic trading leaves it out until it makes progress again' in message
    setup.registry.update(left, summary={'stalled': False})
    assert 'Automatic trading will try again.' in c.status()['attention']['message']


def test_failed_trades_remain_visible_after_idle_poll_and_coordinator_restart(setup):
    c = setup.coordinator
    error = 'No supported walking route to the Cable Club is available yet'
    for _ in range(3):
        row = c.propose({**setup.data, 'request_id': identifier()})
        setup.registry.update_transaction(row['id'], phase='aborted', decision='ABORT', error=error)
    assert c.schedule_once() is None
    restarted = Coordinator(setup.manager)
    for coordinator in (c, restarted):
        global_status = coordinator.status()
        scoped = coordinator.adventure_status(setup.data['left_id'])
        for status in (global_status, scoped):
            assert status['attention']['recent_failure_count'] == 3
            assert 'could not reach the Cable Club' in status['attention']['reason']
            assert len(status['recent_failures']) == 3
        assert '3 recent trade attempts did not complete' in global_status['message']
        assert scoped['history'] == []
        assert scoped['recent_failures'][0]['peer_name'] == 'Second Red'
        assert 'error' not in scoped['recent_failures'][0]


def test_failure_warning_is_scoped_and_clears_after_success(setup):
    c = setup.coordinator
    row = c.propose(setup.data)
    setup.registry.update_transaction(row['id'], phase='aborted', decision='ABORT', error='private /worker/path')
    other = setup.registry.create('Unrelated Red', 'rom', {}, identifier())
    assert c.adventure_status(other['id'])['attention'] is None
    assert c.adventure_status(other['id'])['recent_failures'] == []
    assert 'private' not in c.status()['attention']['message']
    successful = c.propose({**setup.data, 'request_id': identifier()})
    c.execute(successful['id'])
    for status in (c.status(), c.adventure_status(setup.data['left_id'])):
        assert status['attention'] is None
        assert len(status['recent_failures']) == 1


@pytest.mark.parametrize(('error', 'reason'), [
    ('The route to the Cable Club is blocked by an unresolved obstacle', 'obstacle still blocks'),
    ('Cable Club preparation exceeded its travel deadline', 'took too long'),
    ('Every PC box is full and no spare duplicate can be safely released to make room for this trade', 'safely release'),
    ('The route to the Cable Club needs a partner with Strength', 'partner with Strength'),
    ('Cable Club preparation stopped making progress', 'stopped making progress'),
    ('No safe unprotected reserve can leave the party for this trade', 'safely make room'),
])
def test_preparation_failure_has_a_specific_explanation_in_both_views(setup, error, reason):
    c = setup.coordinator
    row = c.propose(setup.data)
    setup.registry.update_transaction(row['id'], phase='aborted', decision='ABORT', error=error)
    for status in (c.status(), c.adventure_status(setup.data['left_id'])):
        assert reason in status['attention']['reason']
        assert status['recent_failures'][0]['failure_reason'] == status['attention']['reason']


def test_an_unreadable_prepare_answer_names_its_adventure(setup):
    """Regression: a JSONDecodeError could not be rebuilt from a message, so the label became a TypeError."""
    c, right = setup.coordinator, setup.data['right_id']
    original = setup.peers[right].request

    def garbled(method, path, data=None, timeout=None):
        if path.endswith('/prepare'):
            raise json.JSONDecodeError('Expecting value', '<html>', 0)
        return original(method, path, data, timeout)
    setup.peers[right].request = garbled
    row = c.execute(c.propose(setup.data)['id'])
    assert row['phase'] == 'aborted'
    assert row['error'].startswith('Expecting value') and row['error'].endswith(f'(adventure {right})')


def test_a_full_pc_names_its_game_and_stops_automatic_retries(setup, monkeypatch):
    """Regression: Gold's party and PC were full, so each trade Crystal was offered with it failed
    while the banner only said that "an adventure" needed a free PC slot and would try again."""
    import pokesim.app.coordinator as coordinator
    monkeypatch.setattr(coordinator, 'COOLDOWN_SECONDS', 0)
    c, left, right = setup.coordinator, setup.data['left_id'], setup.data['right_id']
    setup.registry.update(right, name='Chaotic Escape')
    error = 'Every PC box is full. Release or move some Pokémon, then prepare the trade again'
    setup.peers[right].failures['prepare'] = 1
    original = setup.peers[right].request

    def full(method, path, data=None, timeout=None):
        if path.endswith('/prepare') and setup.peers[right].failures.get('prepare'):
            setup.peers[right].failures['prepare'] -= 1
            raise RuntimeError(error)
        return original(method, path, data, timeout)
    setup.peers[right].request = full
    row = c.execute(c.propose(setup.data)['id'])
    assert row['phase'] == 'aborted' and f'(adventure {right})' in row['error']
    reason = 'Chaotic Escape (Red) has a full PC and no spare duplicate it can safely release to make room for this trade.'
    for status in (c.status(), c.adventure_status(left)):
        assert status['attention']['reason'] == reason
        assert status['attention']['message'].endswith('Automatic trading will try again.')
    # A record from before the tag cannot name its game on its own.
    old = c.propose({**setup.data, 'request_id': identifier()})
    setup.registry.update_transaction(old['id'], phase='aborted', decision='ABORT', error=error)
    assert c.status()['attention']['reason'].startswith('An adventure has a full PC')
    # The full game reports it has no room, so it is left out, and that names it in the banner too.
    setup.peers[right].trade_blocked = 'The party and every PC box are full'
    calls = len(setup.peers[right].calls)
    assert c.schedule_once() is None
    assert 'prepare' not in setup.peers[right].calls[calls:]
    assert c.status()['attention']['reason'] == reason
    assert c.status()['attention']['message'].endswith(
        'Chaotic Escape (Red) has a full PC and no spare duplicate it can safely release to make room for this trade. '
        'It is left out of automatic trades until its PC has room.')
    # Once it has room again, the next automatic trade goes ahead.
    setup.peers[right].trade_blocked = ''
    assert c.schedule_once()['phase'] == 'completed'
    assert c.status()['attention'] is None


def test_new_games_join_automatically_despite_obsolete_group_settings(setup):
    setup.registry.set_setting('trading', {'enabled': False, 'participants': []})
    old_id = setup.data['left_id']
    setup.registry.transition(old_id, 'stopped', 'test setup', desired_state='stopped', archived=True)
    new = setup.registry.create('New Red', 'rom', {}, identifier())
    setup.registry.transition(new['id'], 'running', 'test setup', desired_state='running')
    setup.peers[new['id']] = Peer(new['id'], 'new-offer')
    status = setup.coordinator.status()
    assert status['enabled']
    assert old_id not in status['participants']
    assert new['id'] in status['participants']
    result = setup.coordinator.schedule_once()
    assert result['phase'] == 'completed'
    assert new['id'] in result['plan']['participants']
    assert old_id not in result['plan']['participants']


def test_scheduler_recovers_committed_exchange_without_manual_action(setup):
    setup.peers[setup.data['right_id']].failures['apply'] = 2
    row = setup.coordinator.propose(setup.data)
    assert setup.coordinator.execute(row['id'])['phase'] == 'recovering'
    assert setup.coordinator.schedule_once()['phase'] == 'completed'
    assert setup.cable_calls == [row['id']]


def test_failed_automatic_recovery_is_bounded_and_preserves_reservation(setup):
    peer = setup.peers[setup.data['right_id']]
    peer.failures['apply'] = 10
    row = setup.coordinator.propose(setup.data)
    assert setup.coordinator.execute(row['id'])['phase'] == 'recovering'
    assert setup.coordinator.schedule_once()['phase'] == 'recovering'
    calls = len(peer.calls)
    assert setup.coordinator.schedule_once() is None
    assert len(peer.calls) == calls
    assert setup.coordinator.reserved(peer.aid)
    assert setup.cable_calls == [row['id']]


@pytest.mark.parametrize('change', [
    {'state': 'stopped', 'desired_state': 'stopped'},
    {'desired_state': 'stopped'},
    {'provenance': {'trading_blocked': True}},
])
def test_automatic_scheduler_skips_ineligible_adventures(setup, change):
    change = dict(change)
    state = change.pop('state', None)
    if state:
        setup.registry.transition(setup.data['left_id'], state, 'test setup', **change)
    else:
        setup.registry.update(setup.data['left_id'], **change)
    assert setup.coordinator.schedule_once() is None
    assert setup.cable_calls == []


def test_scheduler_skips_a_last_copy_that_lost_its_point_before_the_exchange(setup, caplog):
    # Scored, the left game's last copy is a new entry for the right game. By the time the exchange
    # reads both again, the right game has caught one, so the exchange refuses the pick. Live, this
    # failed the whole pass with an error alert on the main page.
    left, right = (setup.peers[setup.data[side]] for side in ('left_id', 'right_id'))
    left.offer = {'last_copy': True}
    reads = right.request

    def request(method, path, data=None, timeout=None):
        result = reads(method, path, data, timeout)
        if path.endswith('/inventory'):
            right.owned = [1, 2]
        return result

    right.request = request
    with caplog.at_level(logging.INFO, logger='pokesim.app.coordinator'):
        assert setup.coordinator.schedule_once() is None
        assert setup.coordinator.schedule_once() is None
    assert setup.cable_calls == []
    assert 'Automatic trade skipped: A last copy needs a new Pokédex entry' in caplog.text
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_scheduler_does_not_abort_an_exchange_waiting_for_execution(setup):
    row = setup.coordinator.propose(setup.data)
    assert setup.coordinator.schedule_once() is None
    assert setup.registry.transaction(row['id'])['decision'] is None


def test_unknown_adapter_cannot_reach_staging(setup):
    original = setup.coordinator._run_cable
    setup.coordinator._run_cable = lambda row, plan: {**original(row, plan), 'adapter_id': 'untrusted-adapter'}
    row = setup.coordinator.propose(setup.data)
    result = setup.coordinator.execute(row['id'])
    assert result['decision'] == 'ABORT'
    assert all('stage' not in peer.calls for peer in setup.peers.values())


def test_legacy_trade_provenance_blocks_new_exchange(setup):
    setup.registry.update(setup.data['left_id'], provenance={'trading_blocked': True, 'reason': 'Reconcile legacy peers'})
    with pytest.raises(ValueError, match='Reconcile legacy peers'):
        setup.coordinator.propose(setup.data)
    assert setup.registry.transactions() == []


def test_closing_never_starts_another_participant_request(setup):
    setup.coordinator.closed.set()
    with pytest.raises(RuntimeError, match='shutting down'):
        setup.coordinator.inventory(setup.data['left_id'])
    assert not setup.peers[setup.data['left_id']].calls


def test_scheduler_preserves_quality_benefits_without_new_dex_entries():
    from pokesim.trade.worth import gain
    inventory = {'owned': [25, 26], 'version': 'red', 'storage': {'pokemon': []},
                 'party': [{'dex': 25, 'level': 10, 'dvs': [0, 6, 6, 6, 6]}]}
    assert gain(inventory, {'dex': 25, 'level': 10, 'dvs': [0, 12, 12, 12, 12]}).points == 5
    # Any copy can be trained, so a stronger one alone is no gain.
    assert gain(inventory, {'dex': 25, 'level': 20}).points == 0


def test_a_rating_builds_rows_only_for_the_offers_species_line(monkeypatch):
    """The coordinator rates every offer against every linked adventure, so a rating builds the PC rows
    of the offer's species and its later stages only. A deep Red holds 246 Pokémon."""
    from pokesim.trade import worth
    stored = [{'dex': 129, 'level': 5, 'box': 1, 'position': position} for position in range(1, 21)]
    inventory = {'owned': [25, 26, 129], 'version': 'red', 'party': [{'dex': 25, 'level': 10}],
                 'storage': {'pokemon': [*stored, {'dex': 26, 'level': 30, 'box': 2, 'position': 1}]}}
    built, experience = [], worth.experience
    monkeypatch.setattr(worth, 'experience', lambda mon: built.append(mon['dex']) or experience(mon))
    worth.gain(inventory, {'dex': 25, 'level': 10, 'dvs': [0, 12, 12, 12, 12]})
    assert sorted(built) == [25, 26]


def test_gen2_experience_progress_rates_like_its_total():
    """Gold, Silver and Crystal payloads carry each Pokémon's experience as pokecore's progress dict, in
    the party, the boxes and the offers. Live, the first trade pass rated an offer against one and
    raised TypeError, since pcvalue.rate keys its rows by Entry."""
    from pokecore.formulas import experience_progress
    from pokesim.trade.worth import entries, gain, spares

    def record(box, position, dvs, progress):
        total = 6400 + position if position else 6400
        return {'species': 25, 'dex': 25, 'name': 'Pikachu', 'nick': 'PIKACHU', 'level': 20, 'dvs': dvs,
                'stat_exp': (0,) * 5, 'egg': False, 'box': box, 'position': position,
                'experience': experience_progress(total, 20, 'FAST') if progress else total}

    def payload(progress):
        return {'version': 'crystal', 'generation': 2, 'owned': [25],
                'party': [record(None, None, (8, 8, 8, 8, 8), progress)],
                'storage': {'pokemon': [record(1, position, (position,) * 5, progress) for position in (1, 2, 3)]}}

    shown, plain = payload(True), payload(False)
    rows = entries(shown['party'], shown['storage']['pokemon'])
    assert [row.experience for row in rows] == [6400, 6401, 6402, 6403]
    assert len({*rows}) == 4
    offer = {'dex': 25, 'level': 20, 'name': 'Pikachu', 'dvs': [15, 15, 15, 15, 15],
             'experience': experience_progress(6400, 20, 'FAST')}
    assert gain(shown, offer) == gain(plain, offer)

    def spare_slots(inventory):
        return [(mon['box'], mon['position']) for mon in spares(inventory['party'], inventory['storage']['pokemon'], inventory)]
    assert spare_slots(shown) == spare_slots(plain) != []


APP_PROCESS_RATING = '''
import json, sys
from pathlib import Path
from pokesim.app.manager import Manager

if sys.argv[3]:
    # The cartridge is in the library before this start, as on a restart.
    first = Manager(Path(sys.argv[1]), game_data_dir=sys.argv[2])
    try:
        first.assets.install_rom(Path(sys.argv[3]).read_bytes())
    finally:
        first.close()
manager = Manager(Path(sys.argv[1]), game_data_dir=sys.argv[2])
try:
    manager.assets.prepare()
    from pokesim import config, investment
    from pokesim.trade.worth import gain, spares
    mon = lambda box, position, dvs: {'dex': 25, 'name': 'Pikachu', 'level': 20, 'dvs': dvs, 'egg': False,
                                      'box': box, 'position': position, 'experience': 6400}
    inventory = {'version': 'red', 'generation': 1, 'owned': [25], 'party': [mon(None, None, [8] * 5)],
                 'storage': {'pokemon': [mon(1, position, [position] * 5) for position in (1, 2, 3)]}}
    offer = {'dex': 25, 'name': 'Pikachu', 'level': 20, 'dvs': [15] * 5, 'experience': 6400}
    print(json.dumps({'points': gain(inventory, offer).points,
                      'spares': len(spares(inventory['party'], inventory['storage']['pokemon'], inventory)),
                      'problem': investment.rating_problem(),
                      'library': config.ROM_PATH.is_relative_to(manager.assets.root)}))
finally:
    manager.close()
'''


@pytest.mark.parametrize('cartridge', [False, True], ids=['no cartridge', 'red cartridge'])
def test_the_app_process_rates_red_offers_with_the_game_data_it_keeps(tmp_path, cartridge):
    """The image runs the app with DATA_DIR set to its data folder and no GAME_DATA_DIR, and keeps the
    Gen I tables in that folder's assets. Live, the first Red or Blue offer the trade pass rated
    looked for them in DATA_DIR/game-data, which does not exist there, and every pass failed.

    The image also sets ROM_PATH to a cartridge it does not hold. A trial of the image found the first
    rating logged an error and rated no PC, so the app now reads the library's own cartridge."""
    import subprocess
    import sys
    from pathlib import Path
    from pokesim import game_data
    red = Path(os.environ.get('ROM_PATH', 'roms/pokered.gb'))
    if cartridge and not red.is_file():
        pytest.skip('Set ROM_PATH to a Red cartridge')
    data = tmp_path / 'data'
    env = {key: value for key, value in os.environ.items() if key != 'GAME_DATA_DIR'}
    env.update(DATA_DIR=str(data), ROM_PATH=str(tmp_path / 'roms' / 'pokered.gb'), PYTHONPATH=os.pathsep.join(
        filter(None, (str(Path(__file__).resolve().parents[1]), os.environ.get('PYTHONPATH')))))
    done = subprocess.run([sys.executable, '-c', APP_PROCESS_RATING, str(data), str(game_data.directory()),
                           str(red.resolve()) if cartridge else ''],
                          env=env, cwd=tmp_path, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
    assert 'could not be read' not in done.stderr
    result = json.loads(done.stdout.splitlines()[-1])
    assert result['points'] > 0 and result['spares'] > 0
    assert result['problem'] is None
    assert result['library'] is cartridge


def trade_display_fixture(setup, nickname='HAUNTER'):
    c = setup.coordinator
    c.display_species = {'147': {'name': 'Haunter', 'dex': 93},
                         '14': {'name': 'Gengar', 'dex': 94},
                         '185': {'name': 'Oddish', 'dex': 43}}
    left, right = setup.data['left_id'], setup.data['right_id']
    for aid, species, name, nick, level in [(left, 147, 'Haunter', nickname, 32),
                                           (right, 185, 'Oddish', 'SPROUT', 12)]:
        peer = setup.peers[aid]
        peer.offer = {'species': species, 'name': name, 'nick': nick, 'level': level,
                      'dex': c.display_species[str(species)]['dex']}
        raw = bytearray(44)
        raw[0] = species
        raw[33] = level + (1 if aid == left else 0)
        encoded = bytes(ord(char) - ord('A') + 0x80 for char in nick).ljust(11, b'\x50')
        peer.outgoing = {'struct': raw.hex(), 'nickname': encoded.hex(), 'trainer': 'private-trainer'}
    original = c._run_cable

    def cable(row, plan):
        result = original(row, plan)
        result['participants'][left]['evidence'] = {
            'incoming_species': 185, 'received_species': 185, 'default_name_evolved': False}
        result['participants'][right]['evidence'] = {
            'incoming_species': 147, 'received_species': 14, 'default_name_evolved': nickname == 'HAUNTER'}
        return result

    c._run_cable = cable
    return left, right


def test_active_trade_display_persists_each_selected_offer(setup):
    left, right = trade_display_fixture(setup)
    row = setup.coordinator.propose(setup.data)
    for peer in setup.peers.values():
        peer.offer = {'name': 'Changed after proposal', 'nick': 'DIFFERENT', 'level': 99}
        peer.failures['inventory'] = 1
    for aid, peer_id, sent_name, received_name in [(left, right, 'Haunter', 'Oddish'),
                                                  (right, left, 'Oddish', 'Haunter')]:
        entry = setup.coordinator.adventure_status(aid)['active'][0]
        assert entry['peer_id'] == peer_id
        assert entry['sent']['name'] == sent_name
        assert entry['received']['name'] == received_name
        assert entry['received']['evolved_from'] is None
        assert entry['sent']['sprite_url'] == f"/games/{aid}/sprites/{entry['sent']['dex']}.png?v=rom-portraits-1"
        assert 'trade_key' not in entry['sent']
    assert row['plan']['display_offers'][left]['level'] == 32


@pytest.mark.parametrize('nickname,received_nickname', [('HAUNTER', 'GENGAR'), ('CASPER', 'CASPER')])
def test_completed_display_uses_actual_receipts_and_evolution(setup, nickname, received_nickname):
    left, right = trade_display_fixture(setup, nickname)
    c = setup.coordinator
    row = c.propose(setup.data)
    result = c.execute(row['id'])
    assert result['phase'] == 'completed'
    assert result['result']['display'][left]['sent']['level'] == 33
    restarted = Coordinator(setup.manager)
    restarted.display_species = c.display_species
    restarted._historical_receipt = lambda *args: pytest.fail('New results already contain durable display details')
    for coordinator in (c, restarted):
        shared = coordinator.status()['history'][0]['display']
        assert shared[left]['received']['name'] == 'Oddish'
        assert shared[right]['received']['name'] == 'Gengar'
        assert shared[right]['received']['evolved_from']['name'] == 'Haunter'
        assert shared[right]['received']['level'] == 33
        sent = coordinator.adventure_status(left)['history'][0]
        received = coordinator.adventure_status(right)['history'][0]
        assert sent['sent']['name'] == 'Haunter'
        assert sent['sent']['nickname'] == nickname
        assert sent['sent']['level'] == 33
        assert sent['received']['name'] == 'Oddish'
        assert sent['received']['nickname'] == 'SPROUT'
        assert received['sent']['name'] == 'Oddish'
        assert received['received']['name'] == 'Gengar'
        assert received['received']['nickname'] == received_nickname
        assert received['received']['dex'] == 94
        assert received['received']['evolved_from'] == {'name': 'Haunter', 'species': 147, 'dex': 93}
        assert received['received']['level'] == 33
        assert not any(private in json.dumps(received) for private in ('private-trainer', 'outgoing', 'struct', 'checkpoint'))


def legacy_completed_trade(setup, *, receipts=True, evidence=True):
    import sqlite3
    left, right = trade_display_fixture(setup)
    c = setup.coordinator
    row = c.propose(setup.data)
    result = c.execute(row['id'])
    plan = dict(result['plan'])
    plan.pop('display_offers')
    with setup.registry.db:
        setup.registry.db.execute('UPDATE interactions SET plan=? WHERE id=?', (json.dumps(plan), row['id']))
    manifest = deepcopy(result['result'])
    manifest.pop('display')
    if not evidence:
        for participant in manifest['participants'].values():
            participant.pop('evidence')
    setup.registry.update_transaction(row['id'], result=manifest)
    if receipts:
        for aid in (left, right):
            path = setup.manager.root / 'adventures' / aid / 'pokesim.sqlite'
            with sqlite3.connect(path) as connection:
                connection.execute('CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)')
                connection.execute('INSERT INTO kv VALUES (?, ?)',
                    ('managed_interaction:' + row['id'], json.dumps(setup.peers[aid].records[row['id']])))
    return left, right, row['id']


def test_historical_trade_uses_read_only_receipts_and_caches_without_workers(setup):
    left, right, tid = legacy_completed_trade(setup)
    for peer in setup.peers.values():
        peer.request = lambda *args, **kwargs: pytest.fail('History must not inspect current inventory')
    entry = setup.coordinator.adventure_status(right)['history'][0]
    assert entry['sent']['nickname'] == 'SPROUT'
    assert entry['received']['name'] == 'Gengar'
    assert entry['received']['nickname'] == 'GENGAR'
    assert entry['received']['level'] == 33
    setup.coordinator._historical_receipt = lambda *args: pytest.fail('Repeated history polls should use cached details')
    assert setup.coordinator.adventure_status(right)['history'][0] == entry
    assert setup.coordinator.adventure_status(left)['history'][0]['sent']['nickname'] == 'HAUNTER'


def test_historical_trade_with_only_species_evidence_keeps_unknown_fields_empty(setup):
    left, right, tid = legacy_completed_trade(setup, receipts=False)
    entry = setup.coordinator.adventure_status(right)['history'][0]
    assert entry['sent']['name'] == 'Oddish'
    assert entry['sent']['nickname'] is None
    assert entry['sent']['level'] is None
    assert entry['received']['name'] == 'Gengar'
    assert entry['received']['level'] is None


def test_historical_trade_without_details_does_not_guess_from_current_inventory(setup):
    left, right, tid = legacy_completed_trade(setup, receipts=False, evidence=False)
    for aid in (left, right):
        entry = setup.coordinator.adventure_status(aid)['history'][0]
        assert entry['sent'] is None
        assert entry['received'] is None
        assert not (setup.manager.root / 'adventures' / aid / 'pokesim.sqlite').exists()


def test_resolved_interaction_directories_are_pruned_but_unresolved_ones_are_kept(setup):
    """Each attempt keeps two save states, two cartridge saves and two screenshots.

    Nothing reads them once the exchange is resolved, and every backup copies the whole
    tree, so a library that has traded for months otherwise carries all of it forever.
    """
    root = setup.manager.root / 'interactions'
    for index in range(25):
        attempt = root / f'old-{index:02d}' / 'attempts' / 'a'
        attempt.mkdir(parents=True)
        (attempt / 'plan.json').write_bytes(b'{}')
        # Filesystem timestamp resolution must not decide the retention order.
        timestamp = 1_700_000_000 + index
        os.utime(root / f'old-{index:02d}', (timestamp, timestamp))

    row = setup.coordinator.propose(setup.data)
    live = root / row['id'] / 'attempts' / row['plan']['attempt_id']
    live.mkdir(parents=True, exist_ok=True)
    (live / 'plan.json').write_bytes(b'{}')

    removed = setup.coordinator._prune_interactions(keep=10)
    remaining = {path.name for path in root.iterdir() if path.is_dir()}
    assert removed == 15
    assert row['id'] in remaining, 'an unresolved exchange must keep its outputs for recovery'
    assert len(remaining) == 11
    assert 'old-24' in remaining and 'old-00' not in remaining


def test_pruning_keeps_everything_when_retention_is_zero(setup):
    """Zero means unlimited here, the same as it does for autosaves and stall bundles."""
    root = setup.manager.root / 'interactions'
    for index in range(3):
        (root / f'old-{index}').mkdir(parents=True)
    assert setup.coordinator._prune_interactions(keep=0) == 0
    assert len([path for path in root.iterdir() if path.is_dir()]) == 3


def test_a_failing_recovery_backs_off_instead_of_retrying_every_thirty_seconds(setup):
    """A recovery that cannot succeed used to be re-driven twice a minute forever.

    Each pass calls supervisor.start(recovery=True), so the churn also restarts a worker
    the operator had stopped. Retries still never give up — a committed exchange has to be
    finished on both sides — they just stop consuming the machine while they wait.
    """
    coordinator = setup.coordinator
    tid = 'c' * 32
    assert coordinator.recovery_delay(tid) == 30

    for expected in (30, 60, 120, 240, 480, 600, 600):
        coordinator.recovery_failures[tid] = coordinator.recovery_failures.get(tid, 0) + 1
        assert coordinator.recovery_delay(tid) == expected

    coordinator.recovery_failures.pop(tid, None)
    assert coordinator.recovery_delay(tid) == 30


def test_a_successful_recovery_clears_the_backoff(setup):
    row = setup.coordinator.propose(setup.data)
    setup.coordinator.recovery_failures[row['id']] = 4
    setup.coordinator.recover_one(row['id'])
    assert row['id'] not in setup.coordinator.recovery_failures


def test_a_slow_inventory_blocks_neither_the_trading_page_nor_adventure_starts(setup):
    c = setup.coordinator
    left = setup.peers[setup.data['left_id']]
    asked, answer = threading.Event(), threading.Event()
    original = left.request

    def slow(method, path, data=None, timeout=None):
        if path.endswith('/inventory'):
            asked.set()
            assert answer.wait(10)
        return original(method, path, data, timeout)

    left.request = slow
    result = {}
    worker = threading.Thread(target=lambda: result.update(row=c.propose(setup.data)))
    worker.start()
    assert asked.wait(10)
    try:
        # The page and a start both answer while the worker is still thinking.
        for lock in (c.view_guard, c.guard, setup.manager.maintenance):
            acquired = []
            reader = threading.Thread(target=lambda: acquired.append(lock.acquire(timeout=1) and lock.release() is None))
            reader.start()
            reader.join()
            assert acquired == [True]
        assert c.status()['active'] == []
        assert c.preview(setup.data['left_id']) is None
    finally:
        answer.set()
        worker.join(10)
    assert result['row']['phase'] and c.reserved(setup.data['left_id'])


def test_an_exchange_started_meanwhile_wins_over_a_slow_proposal(setup):
    c = setup.coordinator
    left = setup.peers[setup.data['left_id']]
    original = left.request
    first = []

    def racing(method, path, data=None, timeout=None):
        if path.endswith('/inventory') and not first:
            first.append(True)
            c.propose({**setup.data, 'request_id': identifier()})
        return original(method, path, data, timeout)

    left.request = racing
    with pytest.raises(ValueError, match='current Cable Club'):
        c.propose(setup.data)
    assert len(setup.registry.transactions(unresolved=True)) == 1


def test_an_adventure_stopped_meanwhile_cancels_a_slow_proposal(setup):
    c = setup.coordinator
    left = setup.peers[setup.data['left_id']]
    original = left.request

    def stopping(method, path, data=None, timeout=None):
        if path.endswith('/inventory'):
            setup.registry.transition(setup.data['right_id'], 'stopped', 'test setup', desired_state='stopped')
        return original(method, path, data, timeout)

    left.request = stopping
    with pytest.raises(ValueError, match='must be running'):
        c.propose(setup.data)
    assert setup.registry.transactions(unresolved=True) == []


@pytest.mark.parametrize('speeds,expected', [((4, 16), 4), ((0, 4), 4), ((8, 0), 8), ((0, 0), 0), ((0.5, 1), 0.5)])
def test_cable_uses_slower_participant_without_changing_individual_paces(setup, speeds, expected):
    ids = (setup.data['left_id'], setup.data['right_id'])
    prepared = {}
    for aid, speed in zip(ids, speeds):
        setup.registry.update(aid, settings={'speed': speed})
        prepared[aid] = {'source': {'adventure_id': aid, 'rom_path': '/rom', 'checkpoint_path': '/state'}}
    row = {'id': identifier(), 'plan': {'attempt_id': identifier(), 'participants': ids}}
    assert setup.coordinator._session_plan(row, prepared)['speed'] == expected
    assert tuple(setup.registry.adventure(aid)['settings']['speed'] for aid in ids) == speeds


def test_time_capsule_pair_requires_readiness_and_compatible_offer():
    old = {'cartridge_generation': 1}
    modern = {'cartridge_generation': 2, 'time_capsule_ready': True}
    offer = {'time_capsule_compatible': True, 'cartridge_generation': 2, 'dex': 95, 'arrived_dex': 208}
    assert Coordinator._compatible_pair(old, modern, {}, offer)
    assert Coordinator._compatible_pair(modern, old, offer, {})
    assert not Coordinator._compatible_pair(old, {**modern, 'time_capsule_ready': False}, {}, offer)
    assert not Coordinator._compatible_pair(old, modern, {}, {**offer, 'time_capsule_compatible': False})
    assert Coordinator._offer_for(offer, old)['arrived_dex'] == 95
    assert Coordinator._offer_for(offer, modern)['arrived_dex'] == 208
    assert Coordinator._offer_for({**offer, 'dex': 64}, old)['arrived_dex'] == 65


def test_collection_requests_cross_generations_only_for_kanto_species(setup):
    left, right = setup.data['left_id'], setup.data['right_id']
    setup.coordinator._refresh_collection_demand([
        (left, {'cartridge_generation': 1, 'owned': list(range(1, 152))}),
        (right, {'cartridge_generation': 2, 'dex_total': 251,
                 'owned': [dex for dex in range(1, 252) if dex not in {1, 251}]})])
    assert setup.peers[left].collection_requests == {'1': 1}
    assert setup.peers[right].collection_requests == {}


def test_collection_demand_names_the_missing_species_a_peer_offers(setup):
    left, right = setup.data['left_id'], setup.data['right_id']
    setup.coordinator._refresh_collection_demand([
        (left, {'owned': list(range(1, 152)), 'offers': [{'trade_key': 'a', 'dex': 69}, {'trade_key': 'b', 'dex': 70}]}),
        (right, {'owned': [dex for dex in range(1, 152) if dex not in {69, 103}], 'offers': [{'trade_key': 'c', 'dex': 19}]})])
    # Bellsprout can come by trade, so a store item waits. Nobody offers Exeggutor.
    assert setup.peers[right].collection_payload['supply'] == [69]
    assert setup.peers[right].collection_payload['peers'] == 1
    assert setup.peers[left].collection_payload['supply'] == []


@pytest.mark.parametrize('mine, supply', [([], []), ([False], []), ([False, True], [121])],
                         ids=['nothing', 'only Johto', 'one Kanto'])
def test_an_offer_the_receiver_can_give_nothing_back_for_is_no_supply(setup, mine, supply):
    """A trade needs a Pokémon from each side. A Gold run whose spare Pokémon are all from Johto has
    nothing a Gen I game can take, so the Starmie it waited for instead of a Water Stone never came."""
    left, right = setup.data['left_id'], setup.data['right_id']
    setup.coordinator._refresh_collection_demand([
        (left, {'cartridge_generation': 2, 'dex_total': 251, 'time_capsule_ready': True,
                'owned': [dex for dex in range(1, 252) if dex != 121],
                'offers': [{'trade_key': str(index), 'dex': 19 if kanto else 161, 'time_capsule_compatible': kanto}
                           for index, kanto in enumerate(mine)]}),
        (right, {'cartridge_generation': 1, 'owned': list(range(1, 152)), 'offers': [{'trade_key': 'b', 'dex': 121}]})])
    assert setup.peers[left].collection_payload['supply'] == supply


def test_an_offer_no_automatic_trade_may_bring_is_no_supply(setup):
    """A Gold run waiting on another owner's Starmie stopped buying its Water Stone, yet without
    consent from both owners the two are never paired, so the Starmie never came either."""
    c, registry = setup.coordinator, setup.registry
    left, right = setup.data['left_id'], setup.data['right_id']
    setup.peers[left].owned = [dex for dex in range(1, 152) if dex != 121]
    setup.peers[right].dex = 121
    with registry.db:
        registry.db.execute('UPDATE adventures SET owner_id=? WHERE id=?', ('c' * 32, right))
    assert c.schedule_once() is None
    assert setup.peers[left].collection_payload['supply'] == []
    for aid in (left, right):
        trade_settings.update(registry, aid, across_owners=True)
    assert c.schedule_once()['phase'] == 'completed'
    assert setup.peers[left].collection_payload['supply'] == [121]
    # Nor does a game whose automatic trading is off.
    trade_settings.update(registry, right, enabled=False)
    c.schedule_once()
    assert setup.peers[left].collection_payload['supply'] == []


@pytest.mark.parametrize('barred', ['shiny', 'failing', 'vanished', 'chosen'])
def test_a_pokemon_automatic_trading_leaves_out_is_no_supply(setup, barred):
    """A Gen II store purchase waits while a linked game offers the species it would buy, so a
    Pokémon no automatic trade will bring must not hold it back."""
    c, registry = setup.coordinator, setup.registry
    left, right = setup.data['left_id'], setup.data['right_id']
    assert c.schedule_once()['phase'] == 'completed'
    assert setup.peers[left].collection_payload['supply'] == [2]
    if barred == 'shiny':
        setup.peers[right].offer = {'shiny': True}
    elif barred == 'failing':
        setup.peers[right].key = 'fails'
        for index in range(2):
            row = c.propose({**setup.data, 'left_key': '0', 'right_key': 'fails', 'request_id': identifier()})
            registry.update_transaction(row['id'], phase='aborted', decision='ABORT', error='The same refusal')
    elif barred == 'vanished':
        c.ineligible = {(right, '1'): time.monotonic() + 60}
    else:
        setup.manager.auth_mode = 'accounts'
        registry.trade_offers = lambda *args, **kwargs: [
            {'from_id': right, 'from_key': '1', 'to_id': left, 'to_key': None}]
    assert c.schedule_once() is None
    assert setup.peers[left].collection_payload['supply'] == []
    # The game is still asked to collect what the other misses.
    assert '2' in setup.peers[right].collection_requests


def test_collection_demand_passes_every_other_adventures_trainer_id(setup):
    left, right = setup.data['left_id'], setup.data['right_id']
    setup.coordinator._refresh_collection_demand([
        (left, {'owned': list(range(1, 152)), 'player_id': 47325}),
        (right, {'owned': list(range(1, 152)), 'player_id': 13132})])
    assert setup.peers[left].collection_payload['partners'] == [13132]
    assert setup.peers[right].collection_payload['partners'] == [47325]
    # An older adventure that does not report its trainer adds nothing.
    setup.coordinator._refresh_collection_demand([
        (left, {'owned': list(range(1, 152)), 'player_id': 47325}), (right, {'owned': list(range(1, 152))})])
    assert setup.peers[left].collection_payload['partners'] == []


def manual_request(setup, left_key='party-0', right_key='party-1'):
    return {'left_id': setup.data['left_id'], 'right_id': setup.data['right_id'],
            'left_key': left_key, 'right_key': right_key, 'request_id': identifier()}


def test_manual_trade_ignores_offers_locks_and_last_copies(setup):
    c = setup.coordinator
    for peer in setup.peers.values():
        peer.owned = []    # Every automatic last-copy rule would refuse this pair.
        peer.offer = {'trade_key': 'something-else'}
    entry = c.enqueue_manual(manual_request(setup))
    assert c.manual_status(entry['id'])['state'] == 'queued'
    assert c.manual_status(entry['id'])['position'] == 1
    result = c.drain_manual()
    assert result['phase'] == 'completed'
    row = setup.registry.transaction(entry['id'])
    assert row['plan']['manual'] is True
    assert row['plan']['left_key'] == 'party-0'
    assert setup.cable_calls == [entry['id']]
    assert all(peer.prepared[-1]['manual'] is True for peer in setup.peers.values())
    status = c.manual_status(entry['id'])
    assert status['state'] == 'started'
    assert status['phase'] == 'completed'
    assert status['cancellable'] is False
    assert not c.manual_waiting()


def test_a_queued_trade_that_leaves_the_queue_mid_read_still_reports(setup, monkeypatch):
    """The status read the queue twice, so a trade that started in between raised ValueError."""
    c = setup.coordinator
    entry = c.enqueue_manual(manual_request(setup))
    read = c._manual_entries
    reads = iter([read(), [{**item, 'state': 'starting'} for item in read()]])
    monkeypatch.setattr(c, '_manual_entries', lambda: next(reads, None) or read())
    assert c.manual_status(entry['id'])['position'] == 1


def test_manual_trade_is_idempotent_and_rejects_hard_limits_with_a_reason(setup):
    c = setup.coordinator
    data = manual_request(setup)
    entry = c.enqueue_manual(data)
    assert c.enqueue_manual(data)['id'] == entry['id']
    with pytest.raises(ValueError, match='another trade'):
        c.enqueue_manual({**data, 'left_key': 'other'})
    with pytest.raises(ValueError, match='different adventures'):
        c.enqueue_manual({**manual_request(setup), 'right_id': data['left_id']})
    setup.peers[data['left_id']].pokemon[1]['blocked'] = 'Eggs cannot be traded'
    c.drain_manual()
    status = c.manual_status(entry['id'])
    assert status['state'] == 'rejected'
    assert status['error'] == 'Eggs cannot be traded'
    assert setup.cable_calls == []


def test_manual_trade_is_rejected_when_a_worker_does_not_answer(setup):
    c = setup.coordinator
    entry = c.enqueue_manual(manual_request(setup))
    peer = setup.peers[setup.data['left_id']]
    answer = peer.request

    def hung(method, path, data=None, timeout=None):
        if path.endswith('manual-inventory'):
            raise httpx.ReadTimeout('timed out')
        return answer(method, path, data, timeout)

    peer.request = hung
    c.drain_manual()
    status = c.manual_status(entry['id'])
    assert status['state'] == 'rejected'
    assert 'did not answer' in status['error']
    assert setup.cable_calls == []

def test_manual_trade_explains_time_capsule_limits(setup):
    c = setup.coordinator
    modern = setup.peers[setup.data['right_id']]
    modern.generation = 2
    for mon in modern.pokemon:
        mon.update(cartridge_generation=2, time_capsule_compatible=False, time_capsule_reason='Togepi did not exist in Gen I')
    first = c.enqueue_manual(manual_request(setup))
    c.drain_manual()
    assert 'cannot use the Time Capsule yet' in c.manual_status(first['id'])['error']
    modern.capsule_ready = True
    second = c.enqueue_manual(manual_request(setup))
    c.drain_manual()
    assert 'Togepi did not exist in Gen I' in c.manual_status(second['id'])['error']
    assert setup.registry.transactions() == []


def test_manual_trades_run_in_order_ahead_of_the_scheduler(setup):
    c = setup.coordinator
    first = c.enqueue_manual(manual_request(setup))
    second = c.enqueue_manual(manual_request(setup, '0', '1'))
    assert c.manual_status(second['id'])['position'] == 2
    result = c.schedule_once()
    assert result['phase'] == 'completed'
    assert setup.cable_calls == [first['id'], second['id']]
    assert all(row['plan'].get('manual') for row in setup.registry.transactions())


def test_manual_trade_waits_for_a_busy_cable_club_and_sets_aside_automatic_trades(setup):
    c = setup.coordinator
    automatic = c.propose(setup.data)
    entry = c.enqueue_manual(manual_request(setup))
    assert c.drain_manual() is None
    row = setup.registry.transaction(automatic['id'])
    assert row['decision'] == 'ABORT'
    assert c._failure_reason({**row, 'phase': 'aborted'}) == 'This automatic trade made way for a trade you chose.'
    assert c.manual_status(entry['id'])['state'] == 'queued'
    assert c.recover_one(automatic['id'])['phase'] == 'aborted'
    assert c.drain_manual()['phase'] == 'completed'
    assert setup.cable_calls == [entry['id']]


def test_manual_trade_waits_when_execution_is_already_running(setup):
    c = setup.coordinator
    entry = c.enqueue_manual(manual_request(setup))
    assert c.execution.acquire(blocking=False)
    try:
        assert c.drain_manual() is None
    finally:
        c.execution.release()
    assert c.manual_status(entry['id'])['state'] == 'queued'


def test_cancelling_manual_trades_before_commit(setup):
    c = setup.coordinator
    queued = c.enqueue_manual(manual_request(setup))
    status = c.cancel_queued(queued['id'])
    assert status['state'] == 'cancelled'
    assert status['cancellable'] is False
    assert not c.manual_waiting()
    starting = c.enqueue_manual(manual_request(setup))
    # A trade whose game changes hands while it starts is asked to stop.
    c._manual_update(starting['id'], state='starting', cancel_requested=True)
    assert c.manual_status(starting['id'])['cancellable'] is False
    c._manual_update(starting['id'], state='queued')    # A restart puts it back in line with the request kept.
    # Its turn comes, and the cancel asked for is kept: nothing is recorded or sent.
    assert c.drain_manual() is None
    status = c.manual_status(starting['id'])
    assert status['state'] == 'cancelled' and status['error'] == 'Cancelled by the owner'
    with pytest.raises(KeyError):
        setup.registry.transaction(starting['id'])
    assert setup.cable_calls == []
    started = c.enqueue_manual(manual_request(setup))
    row = c.propose({**{name: started[name] for name in ('left_id', 'right_id', 'left_key', 'right_key')},
                     'request_id': started['id'], 'manual': True})
    c._manual_update(started['id'], state='started')
    assert c.manual_status(started['id'])['cancellable'] is True
    c.cancel(row['id'])
    status = c.manual_status(row['id'])
    assert status['phase'] == 'aborted'
    assert status['failure_reason'] == 'This exchange was cancelled.'
    with pytest.raises(KeyError):
        c.cancel_queued(identifier())


def test_a_trade_cancelled_while_the_queue_is_read_stays_cancelled(setup, monkeypatch):
    c, registry = setup.coordinator, setup.registry
    entry = c.enqueue_manual(manual_request(setup))
    unresolved = registry.transactions
    def cancel_then_check(*args, **kwargs):
        # The drain has read this trade as the head of the queue but not yet claimed it.
        if kwargs.get('unresolved') and c.manual_status(entry['id'])['state'] == 'queued':
            c.cancel_queued(entry['id'])
        return unresolved(*args, **kwargs)
    monkeypatch.setattr(registry, 'transactions', cancel_then_check)
    assert c.drain_manual() is None
    status = c.manual_status(entry['id'])
    assert status['state'] == 'cancelled' and status['error'] == 'Cancelled by the owner'
    assert setup.cable_calls == []
    assert unresolved() == []


def test_a_waiting_chosen_trade_comes_before_automatic_trades_for_its_adventures(setup, monkeypatch):
    c, registry = setup.coordinator, setup.registry
    for name in ('Third Red', 'Fourth Red'):
        game = registry.create(name, 'rom', {}, identifier())
        registry.transition(game['id'], 'running', 'test setup', desired_state='running')
        setup.peers[game['id']] = Peer(game['id'], str(len(setup.peers)))
    others = [aid for aid in setup.peers if aid not in (setup.data['left_id'], setup.data['right_id'])]
    # Second Red's worker still holds it after its last exchange, so the chosen trade must wait.
    peer = setup.peers[setup.data['right_id']]
    plain, held = peer.request, {'on': True}
    def holding(method, path, data=None, timeout=None):
        result = plain(method, path, data, timeout)
        return {**result, 'holding': True} if held['on'] and path.endswith('inventory') else result
    monkeypatch.setattr(peer, 'request', holding)
    monkeypatch.setattr(c, '_kick_manual', lambda: None)    # Only the scheduler drives the queue here.
    entry = c.enqueue_manual(manual_request(setup))
    # The two other games still trade with each other. Neither game in the chosen trade is used.
    row = c.schedule_once()
    assert row['phase'] == 'completed' and row['plan'].get('manual') is None
    assert set(row['plan']['participants']) == set(others)
    assert c.manual_status(entry['id'])['state'] == 'queued'
    assert c.schedule_once() is None    # The other two cool down. Nothing takes the chosen games.
    held['on'] = False
    assert c.schedule_once()['id'] == entry['id']
    assert c.manual_status(entry['id'])['phase'] == 'completed'
    assert setup.cable_calls == [row['id'], entry['id']]


def test_a_trade_cut_off_while_starting_is_resumed_after_restart(setup):
    c = setup.coordinator
    entry = c.enqueue_manual(manual_request(setup))
    c._manual_update(entry['id'], state='starting')
    assert c.drain_manual()['phase'] == 'completed'
    assert c.manual_status(entry['id'])['phase'] == 'completed'


def test_a_hand_picked_trade_needs_both_adventures_running(setup):
    setup.registry.transition(setup.data['right_id'], 'stopped', 'test setup', desired_state='stopped')
    assert setup.coordinator.manual_game_reason(setup.registry.adventure(setup.data['right_id'])) == 'Start this adventure to trade from it'
    with pytest.raises(ValueError, match='Start this adventure'):
        setup.coordinator.enqueue_manual(manual_request(setup))


def test_gen2_trade_displays_read_species_data_once(setup, monkeypatch):
    """Loading a Gen II bundle parses and checksums about 3 MB; the trading page polls every few seconds."""
    from pokesim.gen2.data import GameData
    (setup.manager.root / 'gen2' / 'crystal').mkdir(parents=True)
    loads = []
    def load(root, game):
        loads.append(game)
        return SimpleNamespace(species={152: {'name': 'Chikorita'}})
    monkeypatch.setattr(GameData, 'load', load)
    c = setup.coordinator
    for _ in range(50):
        shown = c._mon_display({'species': 152, 'cartridge_generation': 2, 'level': 5})
        assert shown['name'] == 'Chikorita' and shown['dex'] == 152 and shown['level'] == 5
    assert loads == ['crystal']


def test_trade_views_build_only_the_rows_they_return(setup):
    registry, c = setup.registry, setup.coordinator
    left, right = setup.data['left_id'], setup.data['right_id']
    for phase, decision in [('completed', 'COMMIT')] * 300 + [('aborted', 'ABORT')] * 10:
        row = registry.create_transaction(identifier(), {'participants': [left, right], 'left_id': left, 'right_id': right})
        registry.update_transaction(row['id'], phase=phase, decision=decision)
    built = []
    original = c._trade_display
    c._trade_display = lambda row, *args, **kwargs: built.append(row['id']) or original(row, *args, **kwargs)
    status = c.status()
    assert len(status['history']) == 100 and len(status['recent_failures']) == 5
    assert len(built) <= 105
    built.clear()
    mine = c.adventure_status(left)
    assert len(mine['history']) == 20 and len(mine['recent_failures']) == 5 and mine['active'] == []
    assert len(built) <= 25


def test_the_scheduler_logs_a_count_of_its_passes_every_five_minutes(setup, caplog):
    # A pass that goes well logs nothing else, so this line is what shows trading runs at all.
    c = setup.coordinator
    caplog.set_level(logging.INFO, logger='pokesim.app.coordinator')
    summaries = lambda: [r.getMessage() for r in caplog.records if r.getMessage().startswith('Automatic trading over')]
    c._schedule()
    assert setup.cable_calls and summaries() == []

    def broken():
        raise RuntimeError('Game data is missing')
    c.schedule_once = broken
    with pytest.raises(RuntimeError):
        c._schedule()
    del c.schedule_once
    c.summary_started = time.monotonic() - SUMMARY_SECONDS
    c._schedule()
    # The two Red games rated each other's offers in the first pass. The failed pass counts apart.
    line, = summaries()
    assert line == ('Automatic trading over 5 minutes: 2 passes, 1 failed, 1 rated Red, Blue or Yellow offers, '
                    '0 rated Gold, Silver or Crystal offers')
    assert not any(aid in line for aid in setup.peers)
    c._schedule()
    assert len(summaries()) == 1


def test_finished_trade_visits_are_read_once_and_each_new_trade_adds_its_own(setup):
    """The scheduler asks for every finished trade's visits on each pass, and the history only grows."""
    c, registry, left, right = setup.coordinator, setup.registry, setup.data['left_id'], setup.data['right_id']
    assert not registry.completed_trade_visits()
    c.enqueue_manual(setup.data)
    assert c.drain_manual()['phase'] == 'completed'
    visits = registry.completed_trade_visits()
    assert {(aid, key) for aid, _, key in visits} == {(left, '0'), (left, '1'), (right, '0'), (right, '1')}
    queries = []
    registry.db.set_trace_callback(queries.append)
    assert registry.completed_trade_visits() == visits
    registry.db.set_trace_callback(None)
    assert not [query for query in queries if 'json_each' in query]
