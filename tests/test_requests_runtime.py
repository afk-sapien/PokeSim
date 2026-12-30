"""The live request queue: what it charges, how a request ends, and what a restart, a reload and a replay keep."""
from types import SimpleNamespace

import pytest

from pokesim.planning import queue as record
from pokesim.runtime import trace
from pokesim.runtime.requests import GAP, Requests, releases
from pokesim.state import domains
from pokesim.store import Store


def hunt(ident='a', species=25, **fields):
    return {'id': ident, 'kind': 'hunt', 'label': f'Hunt {species}', 'hours': 1,
            'target': {'species': species, 'success': 'shiny', 'rating': None, 'place': None, 'method': 'wild'}, **fields}


def add(requests, *rows):
    for row in rows:
        requests.edit({'op': 'add', 'request': row})
    return requests


def run(requests, start, end, step=60, busy=False):
    for clock in range(start, end + 1, step):
        requests.tick(clock, busy)


@pytest.fixture
def store(tmp_path):
    kept = Store(tmp_path)
    yield kept
    kept.close()


def test_a_queue_and_what_it_spent_outlive_the_worker(store):
    requests = add(Requests(store), hunt(), hunt('b', 7))
    requests.run('a')
    run(requests, 1000, 1600)
    requests.saw()
    requests.flush()
    again = Requests(store)
    assert [(row.id, row.spent, row.seen) for row in again] == [('a', 600, 1), ('b', 0, 0)]
    assert again.running is None


def test_only_the_running_request_is_charged_and_no_gap_someone_else_used():
    requests = add(Requests(), hunt())
    run(requests, 0, 600)
    assert requests.queue.requests[0].spent == 0
    requests.run('a')
    run(requests, 660, 1260)
    requests.tick(1260 + GAP + 1)
    assert requests.active.spent == 660


def test_a_shiny_hunt_at_its_limit_goes_behind_the_others_and_keeps_its_count():
    requests = add(Requests(), hunt(encounters=2), hunt('b', 7), hunt('c', 1))
    requests.run('a')
    run(requests, 0, 600)
    for _ in range(2):
        requests.saw()
    requests.tick(660)
    assert requests.running is None and [row.id for row in requests] == ['b', 'c', 'a']
    behind = requests.queue.requests[-1]
    assert (behind.spent, behind.seen, behind.out) == (660, 2, False) and behind.rests == 660 + record.REST
    assert requests.queue.ended == () and requests.take_events() == [] and requests.queue.version == 3
    # Another request takes the turn, so the hunt may run after it.
    requests.run('b')
    assert not requests.resting
    requests.run('a')
    requests.saw()
    requests.tick(720)
    assert requests.running == 'a' and requests.active.seen == 3


def test_a_shiny_hunt_alone_waits_for_one_job_of_the_bot(store):
    def turn():
        requests.run('a')
        requests.saw()
        requests.tick(100)
        assert requests.resting

    requests, first, second = add(Requests(store), hunt(encounters=1)), object(), object()
    turn()
    for job, pick in ((None, None), ('train', first), (None, first), ('train', first)):
        requests.own(job, pick, 200)
        assert requests.resting
    assert Requests(store).resting
    requests.own('catch', first, 300)
    assert not requests.resting
    turn()
    requests.own('train', first, 200)
    # The same job again is a second one.
    requests.own('train', second, 300)
    assert not requests.resting
    turn()
    requests.own('train', first, 100 + record.REST)
    assert requests.resting
    requests.own('train', first, 101 + record.REST)
    assert not requests.resting
    turn()
    requests.edit({'op': 'move', 'id': 'a', 'place': 0})
    assert not requests.resting
    turn()
    requests.new_game()
    assert not requests.resting and [row.id for row in requests] == ['a']


def test_a_limit_ends_it_after_the_battle_and_is_journaled():
    asked = hunt(encounters=1)
    asked['target']['success'] = 'any'
    requests = add(Requests(), asked, hunt('b', 7))
    requests.run('a')
    requests.tick(100)
    requests.saw()
    requests.tick(160, busy=True)
    assert requests.running == 'a'
    requests.tick(220)
    assert requests.running is None and [row.id for row in requests] == ['b']
    assert requests.queue.ended[0].how == record.SPENT
    assert [row['title'] for row in requests.take_events()] == ['Hunt 25: stopped at its limit']
    assert requests.take_events() == []


def test_only_a_hunt_is_journaled_as_done(tmp_path):
    """The level, the evolution and the race each have their own entry. A catch has none once the species is owned."""
    marathon = {'id': 'm', 'kind': 'marathon', 'target': {}, 'label': 'Run the marathon', 'hours': None,
                'encounters': None}
    requests = add(Requests(), marathon, hunt('b', 7))
    requests.finish('m')
    assert requests.take_events() == []
    requests.finish('b')
    assert [row['title'] for row in requests.take_events()] == ['Hunt 7: done']
    from pokesim.events import Event
    from pokesim.store import Store
    from test_events import snap
    store = Store(tmp_path)
    for title in ('Run the marathon: done', 'Train Rattata to level 100: done', 'Hunt a Rattata: done',
                  'Train Rattata to level 100: stopped at its limit'):
        store.add_event(Event('plan', title), snap(), None, None)
    assert [row['title'] for row in store.events(on_page=True)] == [
        'Train Rattata to level 100: stopped at its limit', 'Hunt a Rattata: done']


def test_a_finished_hunt_locks_what_it_caught(store):
    requests = add(Requests(store), hunt())
    requests.finish('a', '0001-aaaa-25')
    assert store.trade_preferences()['0001-aaaa-25']['state'] == 'locked'
    assert requests.queue.ended[0].how == record.DONE


def test_a_request_that_waits_says_why_until_it_runs():
    requests = add(Requests(), hunt())
    requests.run('a')
    requests.wait('a', 'Needs a Super Rod')
    assert requests.running is None
    assert (requests.view()['requests'][0]['state'], requests.view()['requests'][0]['why']) == ('waiting', 'Needs a Super Rod')
    requests.run('a')
    assert (requests.view()['requests'][0]['state'], requests.view()['requests'][0]['why']) == ('running', None)


def test_a_request_behind_the_running_one_waits_its_turn():
    requests = add(Requests(), *(hunt(ident, species) for species, ident in enumerate('abcd', 1)))
    for ident in 'abcd':
        requests.wait(ident, 'The League run finishes first')
    requests.wait('a', 'Needs a Super Rod')
    requests.run('b')
    assert [(row['state'], row['why']) for row in requests.view()['requests']] == [
        ('waiting', 'Needs a Super Rod'), ('running', None), ('ready', None), ('ready', None)]


def test_a_reload_stops_the_run_and_brings_back_what_it_undid():
    requests = add(Requests(), hunt(), hunt('b', 7))
    requests.run('a')
    run(requests, 1000, 2000)
    requests.finish('a')
    requests.run('b')
    requests.loaded(1500)
    assert [row.id for row in requests] == ['a', 'b'] and requests.running is None
    requests.loaded(None)
    assert len(requests) == 2


def test_a_worker_that_died_before_the_next_save_brings_a_finished_request_back(store):
    requests = add(Requests(store), hunt())
    requests.loaded(1000)
    requests.run('a')
    run(requests, 1000, 2000)
    requests.finish('a')
    again = Requests(store)
    again.loaded(1000)
    assert [row.id for row in again] == ['a'] and not again.queue.ended


def test_a_request_finished_right_after_a_load_is_brought_back_too(store):
    requests = add(Requests(store), hunt())
    requests.loaded(1000)
    requests.finish('a')
    assert requests.queue.ended[0].at == 1000


def test_a_new_game_keeps_the_queue_and_never_brings_back_what_the_old_one_finished(store):
    requests = add(Requests(store), hunt(), hunt('b', 7))
    requests.run('a')
    run(requests, 1000, 2000)
    requests.finish('a')
    requests.run('b')
    requests.new_game()
    assert requests.running is None and [row.id for row in requests] == ['b']
    again = Requests(store)
    again.loaded(0)
    assert [row.id for row in again] == ['b'] and [row.request.id for row in again.queue.ended] == ['a']


def test_a_restart_finished_at_the_next_boot_never_brings_back_what_the_old_game_finished(store, tmp_path):
    requests = add(Requests(store), hunt(), hunt('b', 7))
    requests.loaded(5000)
    requests.finish('a')
    requests.flush()
    store.restart(1, {})
    # The worker died before it could tell its own queue about the new game.
    store.set(domains.RESTART_PENDING, True)
    store.set(record.KEY, requests.queue.to_dict())
    store.close()
    again = Store(tmp_path)
    try:
        booted = Requests(again)
        booted.loaded(100)
        assert [row.id for row in booted] == ['b'] and [row.request.id for row in booted.queue.ended] == ['a']
    finally:
        again.close()


def test_a_replay_never_brings_back_what_ended_before_its_segment():
    live = add(Requests(), hunt(), hunt('b', 7))
    live.loaded(5000)
    live.finish('a')
    replayed = Requests()
    replayed.restore(live.queue.to_dict())
    replayed.loaded(100)
    assert [row.id for row in replayed] == ['b'] and [row.request.id for row in replayed.queue.ended] == ['a']


def test_a_release_asked_for_before_the_request_does_not_go_on():
    requests = add(Requests(), {'id': 't', 'kind': 'train', 'label': 'T', 'hours': 72,
                                'target': {'key': '0001-aaaa-25', 'level': 50, 'evolve': True}})
    policy = SimpleNamespace(requests=requests, release_requests=lambda: {'0001-aaaa-25': 'release', '0002-bbbb-7': 'release'})
    assert releases(policy) == {'0002-bbbb-7': 'release'}
    assert releases(SimpleNamespace()) == {}


def test_a_training_keeps_the_level_it_reached(store):
    requests = add(Requests(store), {'id': 't', 'kind': 'train', 'label': 'T', 'hours': 72, 'level': 46,
                                     'target': {'key': '0001-aaaa-25', 'level': 50, 'evolve': True}})
    requests.reached('t', 47)
    requests.flush()
    assert Requests(store).view()['requests'][0]['level'] == 47


def test_a_queue_replays_from_its_script(tmp_path):
    """The header's queue comes first, then each edit at its step, and one refused when logged is refused again."""
    started = add(Requests(), hunt()).queue.to_dict()
    log = [{'kind': 'decide'}, {'kind': 'input', 'source': 'queue', 'payload': {'op': 'add', 'request': hunt('b', 7)}},
           {'kind': 'input', 'source': 'queue', 'payload': {'op': 'cancel', 'id': 'nobody'}}, {'kind': 'decide'},
           {'kind': 'input', 'source': 'queue_outcome', 'payload': {'running': 'a'}},
           {'kind': 'input', 'source': 'queue', 'payload': {'op': 'move', 'id': 'b', 'place': 0}}]
    script = trace.queue_script(SimpleNamespace(header={'queue': started}, records=log))
    assert [step for step, _ in script] == [0, 1, 1, 2]

    class Run(trace.QueueHost):
        policy = SimpleNamespace(requests=Requests())
        play_clock = SimpleNamespace(frames=0)

    host, seen = Run(), []
    host.take_queue(script)
    for _ in range(3):
        host.feed_queue()
        seen.append([row.id for row in host.policy.requests])
    assert seen == [['a'], ['a', 'b'], ['b', 'a']]


def test_an_empty_queue_leaves_the_trace_as_it_was():
    assert trace.queue_state(SimpleNamespace(requests=Requests())) is None
    assert trace.queue_state(SimpleNamespace()) is None
