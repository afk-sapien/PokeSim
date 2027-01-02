"""An extra shiny goes to a linked adventure that gains it while a better one of its species stays
(worth.extra_shinies), and never otherwise."""
import random
import threading
import time
import uuid
from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest

from pokesim import pcvalue
from pokesim.app import coordinator as coordinator_module
from pokesim.app import trade_settings
from pokesim.app.errors import Conflict
from pokesim.gen2 import trading
from pokesim.pcvalue import climbed, incoming, rate
from pokesim.runtime.participant import PREFIX, Participant, wanted_shinies
from pokesim.store import Store
from pokesim.trade.worth import POINTS, Receiver, extra_shinies
from test_accounts import library, people  # noqa: F401  (fixtures)
from test_managed_coordinator import setup  # noqa: F401  (fixture)
from test_trade_diversity import completed, plain, selection, settled


class Pc:
    """Shinies of species 16 and others, each written as level, "one in N" and DVs."""
    def __init__(self):
        self.shares, self.rows = {}, []
        self.inputs = pcvalue.Inputs(rarity=lambda dex, dvs: self.shares.get(tuple(dvs)))

    def add(self, level, one_in, dvs, dex=16, **fields):
        self.shares[dvs] = 1 / one_in
        place = len(self.rows)
        self.rows.append(pcvalue.Entry((place // 20, place % 20), (dex, 0), f'#{dex}', level, dvs=dvs, **fields))
        return self.rows[-1]

    def going(self, **inputs):
        """What a full PC lets go, one at a time with a new rating after each."""
        left, gone = list(self.rows), []
        while (line := pcvalue.lowest(rate(left, pcvalue.replace(self.inputs, **inputs)), 1)):
            gone.append(line[0].entry)
            left.remove(line[0].entry)
        return gone


# A better attack is rarer among shinies of species 16.
SHINIES = {attack: ((attack & 1) * 8, attack, 10, 10, 10) for attack in (2, 3, 6, 7, 10, 11, 14, 15)}
BEST, GOOD, LOW = SHINIES[15], SHINIES[11], SHINIES[2]


def two(**better):
    """A PC with a better shiny of a species and an extra one, and its rating."""
    pc = Pc()
    pc.add(100, 8, BEST, **better)
    pc.add(20, 2, GOOD)
    return rate(pc.rows, pc.inputs)


def test_only_a_shiny_behind_a_better_one_is_extra():
    assert extra_shinies(two()) == {(1, 2)}
    pc = Pc()
    pc.add(20, 2, GOOD)
    assert extra_shinies(rate(pc.rows, pc.inputs)) == set()
    # The rarer one is better, unless only the other is at level 100.
    pc.add(5, 8, BEST)
    assert extra_shinies(rate(pc.rows, pc.inputs)) == {(1, 1)}
    pc.add(100, 2, LOW)
    assert extra_shinies(rate(pc.rows, pc.inputs)) == {(1, 1), (1, 2)}


@pytest.mark.parametrize('claim', [{'requested': True}, {'stock': True, 'trade': True}])
def test_a_better_shiny_that_is_about_to_leave_covers_none(claim):
    assert extra_shinies(two(**claim)) == set()


@pytest.mark.parametrize('claim', ['locked', 'requested', 'stock', 'role'])
def test_a_claimed_extra_shiny_stays(claim):
    pc = Pc()
    pc.add(100, 8, BEST)
    pc.add(20, 2, GOOD, **{claim: True})
    assert extra_shinies(rate(pc.rows, pc.inputs)) == set()


def test_a_wanted_extra_shiny_goes_after_the_others_but_still_counts_as_room():
    pc = Pc()
    pc.add(100, 8, BEST)
    extra = pc.add(20, 2, GOOD)
    pc.add(100, 500, (1, 2, 3, 4, 5), dex=19)
    better = pc.add(100, 8, BEST, dex=21)
    other = pc.add(20, 2, GOOD, dex=21)
    second = pc.add(60, 300, (1, 2, 3, 4, 6), dex=19)
    wanted = frozenset({(extra.dex, extra.dvs)})
    assert pc.going(wanted=wanted) == [second, other, extra] and better not in pc.going(wanted=wanted)
    assert set(pc.going()) == {extra, other, second}
    assert all(pcvalue.may_go(row) for row in rate(pc.rows, pcvalue.replace(pc.inputs, wanted=wanted)) if row.entry in (extra, other))


def test_an_earlier_rating_hears_of_a_new_wish():
    pc = Pc()
    pc.add(100, 8, BEST)
    extra = pc.add(20, 2, GOOD)
    first = rate(pc.rows, pc.inputs)
    inputs = pcvalue.replace(pc.inputs, wanted=frozenset({(extra.dex, extra.dvs)}))
    assert [row.wanted for row in rate(pc.rows, inputs, first)] == [False, True]
    assert [row.wanted for row in rate(pc.rows, pc.inputs, rate(pc.rows, inputs))] == [False, False]


def shiny(key, dvs=GOOD, level=20, dex=16, **changes):
    return {**plain(key, dex, level=level), 'dvs': list(dvs), 'shiny': True, 'covered': True, 'extra_shiny': True, **changes}


def holding(game, *mons):
    return {**game, 'storage': {'pokemon': [{'box': 1, 'position': place, 'species': mon['dex'], **mon}
                                            for place, mon in enumerate(mons, 1)]}}


def copy(dvs, level=20, dex=16, **fields):
    return {'dex': dex, 'level': level, 'dvs': list(dvs), 'name': '?', **fields}


@pytest.mark.parametrize('held, gains', [((), True), ((LOW,), True), ((GOOD,), False), ((BEST,), False), ((LOW, BEST), False)])
def test_only_a_game_without_one_as_rare_gains_it(held, gains):
    receiver = Receiver(holding(settled(), *(copy(dvs) for dvs in held)))
    assert bool(receiver.gain(shiny('extra')).points) is gains


@pytest.mark.parametrize('care', [lambda mon: mon, lambda mon: {'parents': [None, mon]}])
def test_a_shiny_in_the_day_care_counts_as_held(care):
    for dvs, gains in ((GOOD, False), (BEST, False), (LOW, True), ((8, 9, 9, 9, 9), True)):
        receiver = Receiver({**settled(), 'daycare': care({**copy(dvs), 'species': 16})})
        assert bool(receiver.gain(shiny('extra')).points) is gains
    egg = {**settled(), 'daycare': care({**copy(BEST), 'species': 16, 'egg': True})}
    assert Receiver(egg).gain(shiny('extra')).points


def test_an_extra_shiny_is_no_return_to_wait_for(setup):  # noqa: F811
    left, right = setup.data['left_id'], setup.data['right_id']
    for give, supply in ((shiny('extra'), []), (plain('spare', 16), [19])):
        setup.coordinator._refresh_collection_demand([
            (left, {**settled(give), 'owned': [16]}), (right, {**settled(plain('yours', 19)), 'owned': [16, 19]})])
        assert setup.peers[left].collection_payload['supply'] == supply


@pytest.fixture
def games(setup, monkeypatch):  # noqa: F811
    left, right = setup.data['left_id'], setup.data['right_id']
    completed(setup, at=time.time() - 9000)
    asked = {}
    real = setup.coordinator._refresh_collection_demand

    def refresh(inventories, left_out, paired, shinies):
        asked.update(shinies)
        return real(inventories, left_out, paired, shinies)
    monkeypatch.setattr(setup.coordinator, '_refresh_collection_demand', refresh)

    def play(mine, yours):
        asked.clear()
        found = selection(setup, monkeypatch, {left: mine, right: yours})
        return found and 'extra' in found.values(), asked[left]
    return SimpleNamespace(play=play, left=left, right=right, setup=setup)


def test_an_extra_shiny_is_traded_and_held_for_it(games):
    mine = settled(shiny('extra'))
    assert games.play(mine, settled(plain('yours', 19))) == (True, [[16, *GOOD]])
    assert games.play(mine, holding(settled(plain('yours', 19)), copy(BEST))) == (None, [])


def test_an_unmarked_shiny_is_never_traded(games):
    mine = settled(shiny('extra', covered=False, extra_shiny=False))
    assert games.play(mine, settled(plain('yours', 19))) == (None, [])


@pytest.mark.parametrize('switch', ['enabled', 'extra_shinies'])
def test_the_switches_keep_extra_shinies_home(games, switch):
    trade_settings.update(games.setup.registry, games.left, **{switch: False})
    assert games.play(settled(shiny('extra')), settled(plain('yours', 19))) == (None, [])


def test_it_waits_for_the_pair_like_any_useful_trade(games):
    completed(games.setup, at=time.time() - 1000)
    assert games.play(settled(shiny('extra')), settled(plain('yours', 19))) == (None, [[16, *GOOD]])


def test_it_never_goes_back(games):
    completed(games.setup, right_key='extra', at=time.time() - 8000)
    assert games.play(settled(shiny('extra')), settled(plain('yours', 19)))[0] is None


def test_a_pause_changes_no_wish_and_a_full_day_bounds_them(games):
    many = [shiny(f'extra-{number}', dex=dex, dvs=dvs) for number, (dex, dvs) in
            enumerate((dex, dvs) for dex in range(1, 100) for dvs in (GOOD, LOW))]
    yours = settled(plain('yours', 19))
    assert len(games.play(settled(*many), yours)[1]) == coordinator_module.SHINIES_HELD == 48
    assert games.play({**settled(), 'trade_pause': 'In a battle'}, yours)[1] is None


def test_an_extra_shiny_stays_while_one_of_its_species_is_hand_picked(games, monkeypatch):
    mine = holding(settled(shiny('extra')), copy(BEST, 100, trade_key='better'), copy(GOOD, trade_key='extra'))
    yours = settled(plain('yours', 19))
    assert games.play(mine, yours)[0]
    monkeypatch.setattr(games.setup.coordinator, 'hand_picked_keys', lambda: {(games.left, 'better')})
    assert games.play(mine, yours) == (None, [])
    picked = {'left_id': games.left, 'right_id': games.right, 'left_key': 'extra', 'right_key': 'yours'}
    with pytest.raises(coordinator_module.Waiting, match='stays home'):
        games.setup.coordinator._still_free(picked, [mine, yours], [mine['offers'][0], yours['offers'][0]])


def participant(rated):
    worker = object.__new__(Participant)
    worker.emu = SimpleNamespace(policy=SimpleNamespace(pc_rated=lambda snapshot: rated()))
    return worker


@pytest.mark.parametrize('changed', ['', 'better left', 'better leaves', 'extra locked', 'better lower'])
def test_the_last_check_calls_the_trade_off_when_its_cover_is_gone(changed):
    pc = Pc()
    pc.add(100 if changed == 'better lower' else 20, 2, GOOD)
    pc.add(5 if changed == 'better lower' else 100, 8, BEST, requested=changed == 'better leaves')
    sent, better = pc.rows
    sent = pcvalue.replace(sent, slot=None, locked=changed == 'extra locked')
    worker = participant(lambda: rate([sent, *([] if changed == 'better left' else [better])], pc.inputs))
    if changed:
        with pytest.raises(ValueError, match='was locked' if changed == 'extra locked' else 'No better shiny'):
            worker.better_stays({}, None, 0)
    else:
        worker.better_stays({}, None, 0)
    # A person's own trade is never checked.
    worker.better_stays({'manual': True}, None, 0)


@pytest.mark.parametrize('owner', [Participant, trading.Participant])
def test_nothing_is_staged_once_the_last_check_refuses(tmp_path, monkeypatch, owner):
    with closing(Store(tmp_path)) as store:
        tid, sha = uuid.uuid4().hex, '0' * 64
        store.set(PREFIX + tid, {'id': tid, 'phase': 'prepared', 'plan_digest': 'plan', 'selected_key': 'extra',
                                 'source': {'checkpoint_sha256': sha, 'party_slot': 3}})
        store.set('trade_hold', {'id': tid})
        worker = object.__new__(owner)
        worker.store, worker.bootstrap = store, SimpleNamespace(adventure_id='here')
        asked = []

        def refuse(record, snapshot, slot):
            asked.append((record['id'], snapshot, slot))
            raise ValueError('No better shiny')
        monkeypatch.setattr(worker, 'held_snapshot', lambda: 'now')
        monkeypatch.setattr(worker, 'better_stays', refuse)
        with pytest.raises(ValueError, match='No better shiny'):
            worker.stage({'id': tid, 'plan_digest': 'plan', 'attempt_id': 'one', 'incoming': {}, 'result': {
                'adventure_id': 'here', 'selected_key': 'extra', 'source': {'checkpoint_sha256': sha}}})
        assert asked == [(tid, 'now', 3)]
        assert store.get(PREFIX + tid)['phase'] == 'prepared'


@pytest.mark.parametrize('owner', [Participant, trading.Participant])
def test_nothing_is_staged_once_the_receiver_refuses(tmp_path, monkeypatch, owner):
    with closing(Store(tmp_path / 'data' / 'adventures' / 'here')) as store:
        tid, sha, asked = uuid.uuid4().hex, '0' * 64, []
        store.set(PREFIX + tid, {'id': tid, 'phase': 'prepared', 'plan_digest': 'plan', 'selected_key': 'extra',
                                 'source': {'checkpoint_sha256': sha, 'party_slot': 3}})
        store.set('trade_hold', {'id': tid})
        worker = object.__new__(owner)
        worker.store, worker.bootstrap = store, SimpleNamespace(adventure_id='here')
        for name, answer in {'held_snapshot': None, 'better_stays': None, 'verify_result': None, 'incoming_record': 'arriving'}.items():
            monkeypatch.setattr(worker, name, lambda *args, answer=answer: answer)
        monkeypatch.setattr('pokesim.runtime.participant._artifact', lambda path, digest: b'')

        def refuse(record, mon):
            asked.append((record['id'], mon))
            raise ValueError('as rare')
        monkeypatch.setattr(worker, 'still_gains', refuse)
        outputs = store.dir.parent.parent / 'interactions' / tid / 'attempts' / 'one' / 'outputs'
        with pytest.raises(ValueError, match='as rare'):
            worker.stage({'id': tid, 'plan_digest': 'plan', 'attempt_id': 'one', 'incoming': {}, 'result': {
                'adventure_id': 'here', 'selected_key': 'extra', 'source': {'checkpoint_sha256': sha}, 'checkpoint_sha256': sha,
                'cartridge_sha256': sha, 'state_path': str(outputs / 'a.state'), 'cartridge_save_path': str(outputs / 'a.sav')}})
        assert asked == [(tid, 'arriving')]
        assert store.get(PREFIX + tid)['phase'] == 'prepared'


def test_the_last_check_lets_a_plain_one_pass_until_it_is_locked():
    pc = Pc()
    sent = pcvalue.replace(pc.add(20, 2, (1, 2, 3, 4, 5)), slot=None)
    participant(lambda: rate([sent], pc.inputs)).better_stays({}, None, 0)
    with pytest.raises(ValueError, match='was locked'):
        participant(lambda: rate([pcvalue.replace(sent, locked=True)], pc.inputs)).better_stays({}, None, 0)


@pytest.mark.parametrize('first', ['lock', 'last step'])
def test_a_lock_and_the_last_step_of_a_trade_never_both_win(setup, first):  # noqa: F811
    c, aid = setup.coordinator, setup.data['left_id']
    row, locked, answers = c.propose(setup.data), [], []
    peer, cable = setup.peers[aid], c._run_cable
    ask = peer.request

    def lock():
        try:
            answers.append(c.lock(aid, '0', lambda: locked.append('0') or 'saved'))
        except Conflict as error:
            answers.append(str(error))
    press = threading.Thread(target=lock)

    def run_cable(*args):
        if first == 'lock':
            press.start()
            press.join(5)
        return cable(*args)

    def request(method, path, data=None, timeout=None):
        if path.endswith('/stage'):
            if locked:
                raise ValueError('This Pokémon was locked')
            press.start()
            # The lock has to wait here until the exchange is final.
            press.join(0.3)
            assert press.is_alive() and not answers
        return ask(method, path, data, timeout)
    c._run_cable, peer.request = run_cable, request
    result = c.execute(row['id'])
    press.join(5)
    if first == 'lock':
        assert (result['decision'], locked, answers) == ('ABORT', ['0'], ['saved'])
    else:
        assert (result['decision'], locked) == ('COMMIT', [])
        assert answers == ['This Pokémon is being traded right now']


@pytest.mark.parametrize('change, said', [
    (None, None), ('better picked', 'stays home'), ('extra picked', 'somebody chose'), ('other picked', None),
    ('shinies off', 'stays home'), ('all off', 'Auto trading was turned off'), ('receiver off', 'Auto trading was turned off')])
def test_the_last_step_asks_again_what_the_choice_asked(setup, monkeypatch, change, said):  # noqa: F811
    c, (left, right) = setup.coordinator, (setup.data['left_id'], setup.data['right_id'])
    peer, cable, picked = setup.peers[left], c._run_cable, set()
    peer.offer = {'extra_shiny': True, 'dex': 16}
    real = c.inventory
    monkeypatch.setattr(c, 'hand_picked_keys', lambda: picked)
    monkeypatch.setattr(c, 'inventory', lambda aid: holding(real(aid), copy(BEST, trade_key='better'), copy(
        LOW, dex=19, trade_key='other')) if aid == left else real(aid))
    row = c.propose(setup.data)

    def run_cable(*args):
        if change and 'picked' in change:
            picked.add((left, {'better': 'better', 'extra': '0', 'other': 'other'}[change.split()[0]]))
        elif change:
            trade_settings.update(c.registry, right if change == 'receiver off' else left,
                                  **{'extra_shinies' if change == 'shinies off' else 'enabled': False})
        return cable(*args)
    c._run_cable = run_cable
    result = c.execute(row['id'])
    assert result['decision'] == ('ABORT' if said else 'COMMIT')
    assert said is None or said in result['error']
    assert ('apply' in peer.calls) is (said is None)


@pytest.mark.parametrize('silent', [None, 'stage', 'inventory'])
def test_no_worker_is_asked_while_offers_and_the_queue_wait(setup, silent):  # noqa: F811
    """A worker that never answers holds the exchange for its timeout, never the offers or the queue."""
    c, aid = setup.coordinator, setup.data['left_id']
    setup.manager.offers = SimpleNamespace(guard=threading.Lock())
    setup.peers[aid].offer = {'extra_shiny': True, 'dex': 16}
    row, asked = c.propose(setup.data), []
    for peer in setup.peers.values():
        def request(method, path, data=None, timeout=None, ask=peer.request):
            asked.append((path.rsplit('/', 1)[-1], setup.manager.offers.guard.locked() or c.manual_guard.locked()))
            if asked[-1][0] == silent:
                raise httpx.ReadTimeout('timed out')
            return ask(method, path, data, timeout)
        peer.request = request
    result = c.execute(row['id'])
    assert result['decision'] == ('ABORT' if silent else 'COMMIT')
    assert silent is None or 'did not answer' in result['error']
    assert {'stage'} <= {name for name, _ in asked} and not any(held for _, held in asked)
    assert all(guard.acquire(blocking=False) for guard in (setup.manager.offers.guard, c.guard, c.manual_guard))


def test_a_lock_is_refused_from_staging_on(setup, monkeypatch):  # noqa: F811
    c, aid = setup.coordinator, setup.data['left_id']
    row = {'decision': None, 'phase': 'staging', 'plan': {'participants': [aid], 'left_key': 'a', 'right_key': 'b'}}
    monkeypatch.setattr(c.registry, 'transactions', lambda unresolved: [row])
    with pytest.raises(Conflict, match='being traded right now'):
        c.lock(aid, 'a', lambda: pytest.fail('saved'))


def test_a_switch_turned_off_stops_no_trade_a_person_set_up(setup):  # noqa: F811
    c, cable = setup.coordinator, setup.coordinator._run_cable
    keys = {'left_key': '0', 'right_key': '1'}
    row = c.propose({**setup.data, **keys, 'manual': True})

    def run_cable(*args):
        trade_settings.update(c.registry, setup.data['left_id'], enabled=False)
        return cable(*args)
    c._run_cable = run_cable
    assert c.execute(row['id'])['decision'] == 'COMMIT'


@pytest.mark.parametrize('held, refused', [((), False), ((LOW,), False), ((GOOD,), True), ((BEST,), True)])
def test_the_receiver_asks_again_whether_it_gains_the_shiny(monkeypatch, held, refused):
    worker = object.__new__(Participant)
    monkeypatch.setattr(worker, 'inventory', lambda: holding(settled(), *(copy(dvs) for dvs in held)), raising=False)
    arriving = {'dex': 16, 'arrived_dex': 16, 'level': 20, 'dvs': GOOD, 'stat_exp': (0,) * 5}
    if refused:
        with pytest.raises(ValueError, match='as rare'):
            worker.still_gains({}, arriving)
    else:
        worker.still_gains({}, arriving)
    worker.still_gains({'manual': True}, arriving)
    worker.still_gains({}, {**arriving, 'dvs': (8, 9, 9, 9, 9)})


def test_a_lock_never_stops_a_trade_a_person_set_up(setup, monkeypatch):  # noqa: F811
    c, aid = setup.coordinator, setup.data['left_id']
    row = {'decision': None, 'phase': 'preparing',
           'plan': {'participants': [aid], 'left_key': 'a', 'right_key': 'b', 'manual': True}}
    monkeypatch.setattr(c.registry, 'transactions', lambda unresolved: [row])
    for key, said in (('a', 'being traded right now'), ('other', 'when it is over')):
        with pytest.raises(Conflict, match=said):
            c.lock(aid, key, lambda: pytest.fail('saved'))
    row['plan'].pop('manual')
    assert c.lock(aid, 'a', lambda: 'saved') == 'saved'


def test_the_page_gets_the_answer_of_a_lock_during_a_trade(library, people, monkeypatch):  # noqa: F811
    coordinator, asked = library.manager.coordinator, []
    monkeypatch.setattr(coordinator, 'reserved', lambda aid: True)
    monkeypatch.setattr(coordinator, 'lock', lambda aid, key, save: asked.append((aid, key)) or save())
    alice = library.login('alice')
    lock = lambda: alice.post(f'/games/{people.red}/api/trading/preferences', json={'key': 'k', 'state': 'keep'})  # noqa: E731
    answer = lock()
    assert (answer.status_code, answer.json(), asked) == (200, {'ok': True}, [(people.red, 'k')])
    assert alice.post(f'/games/{people.red}/api/control', json={'action': 'pause'}).status_code == 409

    def refuse(*args):
        raise Conflict('This Pokémon is being traded right now')
    monkeypatch.setattr(coordinator, 'lock', refuse)
    answer = lock()
    assert (answer.status_code, answer.json()['detail']) == (409, 'This Pokémon is being traded right now')
    assert not library.forwarded


def test_a_bad_wish_is_refused():
    assert wanted_shinies({'shinies': [[16, *GOOD]]}, frozenset()) == {(16, GOOD)}
    assert wanted_shinies({'shinies': None}, {(16, GOOD)}) == {(16, GOOD)}
    assert wanted_shinies({}, {(16, GOOD)}) == set()
    for bad in ([[16]], [[16, 1, 2, 3, 4, '5']], 'all', [[16, *GOOD]] * 252):
        with pytest.raises(ValueError):
            wanted_shinies({'shinies': bad}, frozenset())


@pytest.mark.parametrize('seed', range(30))
def test_shinies_settle_and_no_game_loses_its_best(seed):
    rng, pc = random.Random(seed), Pc()
    for _ in range(18):
        attack = rng.choice(list(SHINIES))
        pc.add(rng.choice((5, 20, 60, 100)), {15: 8, 11: 6, 7: 4, 3: 3}.get(attack, 2), SHINIES[attack], dex=rng.choice((16, 19)))
    games = [pc.rows[side::3] for side in range(3)]
    homes = {id(entry): {side} for side, rows in enumerate(games) for entry in rows}

    def best(rows):
        return {dex: max((climbed(entry.level), -pc.shares[entry.dvs]) for entry in rows if entry.dex == dex)
                for dex in {entry.dex for entry in rows}}

    def moves():
        for side, rows in enumerate(games):
            offered = extra_shinies(rate(rows, pc.inputs))
            for entry in rows:
                for other in {0, 1, 2} - {side}:
                    new = incoming(entry.dex, entry.name, entry.level, dvs=entry.dvs, stat_exp=entry.stat_exp)
                    after = rate([*games[other], new], pc.inputs)
                    if (entry.slot[0] + 1, entry.slot[1] + 1) in offered and worth_it(after):
                        yield side, other, entry

    while (move := next(moves(), None)):
        side, other, entry = move
        before = best(games[side])
        games[side] = [row for row in games[side] if row is not entry]
        games[other] = [*games[other], entry]
        assert best(games[side]) == before
        assert other not in homes[id(entry)]
        homes[id(entry)].add(other)


def worth_it(rows):
    from pokesim.trade.worth import takes_shiny
    return bool(POINTS['Shiny'] and takes_shiny(rows))
