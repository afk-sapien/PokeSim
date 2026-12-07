"""Gold, Silver and Crystal never load one save over and over for the same trouble.

A second no-progress load of one save, with no durable progress between, stands the running search's kind
down, and a third gives up on the postgame rung, so play goes on with what the ladder offers next while the
status asks for help (docs/design/trained-out-adventure.md, item 2). Each test runs the real guards into the
real recovery, as test_gen2_park does.
"""
from pokesim.gen2 import marathon, postgame, standdown
from pokesim.gen2.emulator import Emulator
from pokesim.gen2.policy import Goal
from pokesim.runtime import supervision
from test_gen2_park import SAVE, STUCK_FRAMES, hunting

SEARCH = Goal('collection_postgame', 'Search for a shiny', 'Route 32', 5, 5, kind='hunt')


def shiny(place, **extra):
    return {'kind': 'shiny', 'row': {'map': place}, 'encounters': 3, **extra}


def searching(**extra):
    """A run whose shiny search on Route 32 made no progress past the guard's limit. Every reload loads the
    one save, which holds that search as it ran."""
    emu, loaded, events = hunting(stuck_frame=100000, progress_frame=100000 - 3 * STUCK_FRAMES - 1, progress_exempt=0)
    policy = emu.policy
    policy.collection = {'postgame': {'activity': shiny('Route 32', **extra), 'finished': 0, 'searches': {},
                                      'shiny_maps': []}}
    # Only the guard's reload ladder runs, with no park in front of it.
    policy.picked, policy.ladder_rung, policy.goal = None, 'postgame', SEARCH

    def load(path):
        loaded.append(path)
        policy.collection['postgame']['activity'] = shiny('Route 32', **extra)
    emu._load_state_file = load
    return emu, loaded, events


def quiet_again(emu, place, **extra):
    """The next pick runs a shiny search on ``place``, and the run makes no progress past the guard's limit.
    A search's battles earn experience, which starts the ladder again but is no durable progress."""
    emu.supervisor.reset()
    emu.policy.collection['postgame']['activity'] = shiny(place, **extra)
    emu.policy.goal = SEARCH
    emu.frame += 3 * STUCK_FRAMES + 2
    emu.stuck_frame = emu.frame


def test_a_second_load_of_one_save_stands_the_running_search_kind_down():
    emu, loaded, _ = searching()
    policy = emu.policy
    Emulator._check_guards(emu)
    assert loaded == [SAVE] and emu.supervisor.streak['loads'] == 1
    # One load stands down only the search that stalled, as a reload always has.
    assert standdown.standing_down(policy, 'shiny:Route 32')
    assert not standdown.standing_down(policy, standdown.kind_key('shiny'))
    quiet_again(emu, 'Route 33')
    Emulator._check_guards(emu)
    assert loaded == [SAVE, SAVE] and emu.supervisor.streak['loads'] == supervision.REPEAT_LOADS
    assert standdown.standing_down(policy, standdown.kind_key('shiny'))
    # The search of that kind the save restored ends too.
    assert policy.collection['postgame']['activity'] is None


def test_a_suspended_search_never_stands_its_kind_down():
    emu, loaded, _ = searching(suspended=True)
    Emulator._check_guards(emu)
    quiet_again(emu, 'Route 33', suspended=True)
    Emulator._check_guards(emu)
    assert loaded == [SAVE, SAVE]
    assert not standdown.standing_down(emu.policy, standdown.kind_key('shiny'))


def test_a_stall_while_an_errand_runs_never_stands_the_search_down():
    """The search's goal builds each decision, so the search is not suspended while an errand the pick put
    first runs, such as a restock. A stall then is the errand's, so neither the search nor its kind stands
    down, however often the save loads."""
    emu, loaded, _ = searching()
    policy = emu.policy
    errand = Goal('shop', 'Restock at the Poke Mart', 'Cherrygrove City', 1, 1)
    policy.goal, policy.picked = errand, ('supplies', errand.key)
    Emulator._check_guards(emu)
    quiet_again(emu, 'Route 33')
    policy.goal, policy.picked = errand, ('supplies', errand.key)
    Emulator._check_guards(emu)
    assert loaded == [SAVE, SAVE] and emu.supervisor.streak['loads'] == supervision.REPEAT_LOADS
    assert not standdown.standing_down(policy, 'shiny:Route 32')
    assert not standdown.standing_down(policy, 'shiny:Route 33')
    assert not standdown.standing_down(policy, standdown.kind_key('shiny'))


def test_after_a_give_up_the_next_stall_loads_the_save_again():
    """A give-up stands down what the loads of the save replayed, so the count starts again at 0. The next
    stall, of another goal, loads the save once more rather than giving up at once with no reload tried.
    The stand-down's end stays with the count, so the status asks for help until it runs out."""
    emu, loaded, events = searching()
    policy = emu.policy
    for place in ('Route 33', 'Route 34'):
        Emulator._check_guards(emu)
        quiet_again(emu, place)
    Emulator._check_guards(emu)
    assert loaded == [SAVE, SAVE] and events[-1].title.startswith('Gave up')
    until = emu.supervisor.streak['until']
    # The next pick walks the Day Care eggs on another rung, and it makes no progress either.
    policy.ladder_rung = 'hatching'
    policy.goal = Goal('collection_hatch', 'Walk to hatch the eggs', 'Route 34', 1, 1)
    emu.frame += 3 * STUCK_FRAMES + 2
    emu.stuck_frame = emu.frame
    Emulator._check_guards(emu)
    assert loaded == [SAVE, SAVE, SAVE] and emu.supervisor.streak['loads'] == 1
    assert emu.supervisor.streak['until'] == until


def test_a_stood_down_kind_is_not_offered_until_its_stand_down_runs_out(monkeypatch):
    emu, _, _ = searching()
    policy = emu.policy
    monkeypatch.setattr(postgame, 'hunting', lambda policy, snapshot: True)
    monkeypatch.setattr(postgame, 'quality', lambda *args: {'kind': 'quality'})
    monkeypatch.setattr(postgame, 'trainee', lambda *args: None)
    monkeypatch.setattr(postgame, 'shiny', lambda *args: shiny('Route 33'))
    monkeypatch.setattr(marathon, 'eligible', lambda *args: False)
    assert set(postgame.offers(policy, emu.snapshot, 0)) == {'quality', 'shiny'}
    until = standdown.stand_down(policy, standdown.kind_key('shiny'))
    policy.clock = until - 1
    assert set(postgame.offers(policy, emu.snapshot, 0)) == {'quality'}
    policy.clock = until
    assert set(postgame.offers(policy, emu.snapshot, 0)) == {'quality', 'shiny'}


def test_a_third_load_of_one_save_gives_up_on_the_postgame_rung_and_asks_for_help_until_it_comes_back():
    emu, loaded, events = searching()
    policy = emu.policy
    for place in ('Route 33', 'Route 34'):
        Emulator._check_guards(emu)
        quiet_again(emu, place)
    Emulator._check_guards(emu)
    # The third reload never loads the save again.
    assert loaded == [SAVE, SAVE]
    assert events[-1].title == 'Gave up on “Search for a shiny” for now'
    rung = standdown.rung_key('postgame')
    until = standdown.monitor(policy).until(rung)
    assert standdown.standing_down(policy, rung) and emu.supervisor.streak['until'] == until
    # Play goes on with what the ladder offers next, and the status asks for help until the rung comes back.
    assert policy.goal is None and policy.ladder_rung is None and not emu.supervisor.stalled
    assert emu.supervisor.stuck(None, until - 1)
    assert emu.supervisor.help_request(None, until - 1)['reason'] == supervision.STOPPED
    assert emu.supervisor.help_request(None, until) is None
