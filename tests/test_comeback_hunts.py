"""A Gen I species past its SEARCH_BUDGET searches for a better copy comes back as one bounded hunt, the
comeback, only in place of a League lap at the money cap: while a perfect wild copy would still be kept, while
its price per frame beats the lap's measured gain, and while its chance of a better copy inside its bound is
above PASS_FLOOR. Its bound runs from its start, and a dry one gives the next draw back to the lap. With nothing
at all on offer the hunts are judged on their own instead (Collection.last_resort), so a finished adventure hunts.
"""
import json
import math
import random
from dataclasses import replace
from unittest.mock import Mock

from pokesim.invariants import Repeats, last_progress_id
from pokesim.investment import SEARCH_BUDGET
from pokesim.planning import cost
from pokesim.planning.arbiter import Candidate, Tier
from pokesim.policies import marathon
from pokesim.policies.collection import (ALONE, BELOW_LAP, COOLING, NO_STEP, PASS_FLOOR, UNDER_FLOOR, UNLIKELY, UNRATED,
                                         Collection, candidate, comeback_bound, comeback_turn, hunt_bound,
                                         kind_frames, pass_chance)
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.stalls import FRAMES_PER_GAME_MINUTE, GATE_QUIET
from pokesim.strategy_data import EVENTS, ITEMS, MAPS, WORLD
from test_collection import sid, state
from test_strategy import flags, mon

PERFECT = (15, 15, 15, 15, 15)


def postgame(party):
    return state(map=MAPS['ROUTE_1'], money=100000, hall_of_fame_count=1, owned=frozenset(range(1, 152)),
                 items=tuple((ITEMS[item], 10) for item in ('POKE_BALL', 'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD')),
                 party=party)


def draw(party, searches, skipped=None):
    """The offers draw for a postgame ``party`` whose species were each searched ``searches`` times."""
    snapshot = postgame(party)
    c = Collection()
    c.quality_searches = {str(member.species): searches for member in party}
    c.observe(snapshot)
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    return c.offers(snapshot, nav, random.Random(0), skipped)


def hunts(party, searches, skipped=None):
    """The draw's better-copy hunts for the species in ``party``, each searched ``searches`` times."""
    species = {member.species for member in party}
    projects = draw(party, searches, skipped)[1]
    return [project for project in projects.values() if project.get('dv_hunt') and project['species'] in species]


def test_a_spent_species_comes_back_one_catch_at_a_time():
    common = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)
    fresh = hunts((common,), 0)
    assert fresh and all(not project.get('comeback') and project['catch_goal'] == 1 for project in fresh)
    spent = hunts((common,), SEARCH_BUDGET)
    assert spent and all(project['comeback'] and project['catch_goal'] == 1 for project in spent)


def test_a_comeback_runs_for_the_lap_price_or_the_quiet_window_less_the_walk_out():
    window = GATE_QUIET * FRAMES_PER_GAME_MINUTE
    assert comeback_bound(64000, 7000) == 64000
    assert comeback_bound(80000, 20000) == window - 20000


def test_the_pass_chance_counts_each_target_its_room_holds():
    assert pass_chance(0.25, 2000, 1000) == 1 - 0.75 ** 2
    assert pass_chance(0, 2000, 1000) == pass_chance(0.25, 0, 1000) == pass_chance(0.25, 2000, 0) == 0


def comeback(key, species):
    return {'key': key, 'method': 'grass', 'map': MAPS['ROUTE_1'], 'species': sid(species), 'dv_hunt': True,
            'repeat': True, 'initial_count': 1, 'catch_goal': 1, 'comeback': True}


def test_a_comeback_is_kept_only_above_the_lap_bar_and_the_floor():
    lap = {'key': 'lap', 'method': 'rematch', 'league_gain': 0.05}
    likely, unlikely = comeback('likely', 16), comeback('unlikely', 19)
    projects = {project['key']: project for project in (lap, likely, unlikely)}
    tails = {likely['species']: 50.0, unlikely['species']: 1.0}
    travel = {'lap': 0, 'likely': 0, 'unlikely': 0}
    priced = [candidate(project, travel[key], tails, False, frozenset()) for key, project in projects.items()]
    bound = comeback_bound(priced[0].expected_frames, 0)
    room = bound - cost.FRAMES_PER_CATCH
    each = kind_frames(likely) - cost.FRAMES_PER_CATCH
    assert pass_chance(0.25, room, each) > PASS_FLOOR >= pass_chance(0.005, room, each)
    c = Collection()
    refused = {}
    kept = c.passing_hunts(priced, projects, travel, tails, gain=0, refused=refused)
    assert [option.key for option in kept] == ['lap', 'likely'] and refused == {'unlikely': UNLIKELY}
    assert likely['comeback_budget'] == bound
    # A lap whose experience buys more per frame than the comeback's price keeps the draw.
    refused = {}
    assert [option.key for option in c.passing_hunts(priced, projects, travel, tails, gain=100,
                                                     refused=refused)] == ['lap']
    assert refused == {'likely': BELOW_LAP, 'unlikely': BELOW_LAP}


def test_a_comeback_whose_species_has_no_dv_tail_is_left_out():
    # With no tail for the species, as when the rating tables cannot be read or no held copy has DVs to
    # rate, a met copy's chance has no price, so the lap keeps the draw.
    lap = {'key': 'lap', 'method': 'rematch', 'league_gain': 0.05}
    unrated = comeback('unrated', 16)
    projects = {project['key']: project for project in (lap, unrated)}
    travel = {'lap': 0, 'unrated': 0}
    priced = [candidate(project, travel[key], {}, False, frozenset()) for key, project in projects.items()]
    refused = {}
    assert [option.key for option in Collection().passing_hunts(priced, projects, travel, {}, gain=0,
                                                                refused=refused)] == ['lap']
    assert 'comeback_budget' not in unrated and refused == {'unrated': UNRATED}


def test_a_comeback_takes_only_the_lap_turn_and_never_right_after_a_dry_one():
    lap = Candidate('lap', Tier.FILLER, 0.05, 57000)
    first, second = Candidate('first', Tier.FILLER, 0.01, 60000), Candidate('second', Tier.FILLER, 0.02, 60000)
    projects = {'lap': {'method': 'rematch'}, 'first': {'method': 'grass', 'comeback': True},
                'second': {'method': 'grass', 'comeback': True}, 'step': {'method': 'train'}}
    options = [lap, first, second]
    assert comeback_turn(options, projects, {}, 0, False) == [first, second]
    assert comeback_turn(options, projects, {}, 0, True) == [lap]
    # A pick the lap would not have been keeps the draw without them.
    step = Candidate('step', Tier.UPGRADE, 0.5, 9000)
    assert comeback_turn(options + [step], projects, {}, 0, False) == [lap, step]
    # A comeback whose last run was dry sits out a marathon INTERVAL, as cooled filler does.
    assert comeback_turn(options, projects, {'first': 100}, 200, False) == [second]
    assert comeback_turn(options, projects, {'first': 100}, 100 + marathon.INTERVAL, False) == [first, second]


def test_a_comeback_ends_at_its_bound_outside_a_battle_and_the_next_draw_is_the_lap():
    c = Collection()
    c.project = dict(comeback('back', 132), comeback_start=1000, comeback_budget=6000)
    c.clock = 6999
    c.observe(state(frame=120, map=MAPS['ROUTE_1']))
    assert c.project is not None
    # A battle under way at the bound runs to its end, since its catch is the comeback's point.
    c.clock = 7000
    c.observe(state(frame=240, map=MAPS['ROUTE_1'], in_battle=1))
    assert c.project is not None and not c.dry_comeback
    c.observe(state(frame=360, map=MAPS['ROUTE_1']))
    assert c.project is None and c.dry_comeback
    restored = Collection()
    restored.load(json.loads(json.dumps(c.state_dict())))
    assert restored.dry_comeback


def test_a_comeback_whose_budget_runs_out_in_a_battle_ends_after_it():
    c = Collection()
    c.project = dict(comeback('back', 132), comeback_start=1000, comeback_budget=6000)
    c.clock, c.remaining = 7000, 0
    c.observe(state(frame=120, map=MAPS['ROUTE_1'], in_battle=1))
    assert c.project is not None and not c.dry_comeback
    c.observe(state(frame=240, map=MAPS['ROUTE_1']))
    assert c.project is None and c.dry_comeback


def test_a_dry_comeback_that_ends_right_after_a_restart_sits_out_its_cooldown():
    # A restarted worker's repeat count has noted no running pick.
    c = Collection()
    c.repeats = Repeats()
    c.project = dict(comeback('back', 132), comeback_start=1000, comeback_budget=6000)
    c.clock = 7000
    c.observe(state(frame=120, map=MAPS['ROUTE_1']))
    assert c.project is None and c.repeats.dry == {'back': 7000}


def test_a_comeback_saved_on_a_later_clock_is_bound_from_its_first_read():
    # A replay runs on the save's frames, which can be behind the play clock the live comeback started on.
    c = Collection()
    c.project = dict(comeback('back', 132), comeback_start=10000, comeback_budget=6000)
    c.clock = 5000
    c.observe(state(frame=120, map=MAPS['ROUTE_1']))
    assert c.project is not None and c.project['comeback_start'] == 5000
    c.clock = 11000
    c.observe(state(frame=240, map=MAPS['ROUTE_1']))
    assert c.project is None and c.dry_comeback


COMMON = mon(species=sid(113), level=100, trainer_id=1, dvs=(15, 1, 3, 5, 7), hp=100, max_hp=100)


def finished_run(party=(COMMON,)):
    """A finished adventure's collection, its snapshot and its navigator: the purse at the cap, every event done,
    the marathon run and every species searched, so its draw holds nothing but comebacks and no lap."""
    done = flags(*(event for event in EVENTS if event != 'EVENT_GAVE_FOSSIL_TO_LAB'))
    snapshot = replace(postgame(party), money=999999, event_flags=done)
    c = Collection()
    c.next_marathon = math.inf
    c.quality_searches = {str(species): SEARCH_BUDGET for species in range(256)}
    c.milestones = {'level_100': list(range(1, 152))}
    c.observe(snapshot)
    c.completed_champion = True
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    return c, snapshot, nav


def finished_draw(c, snapshot, nav):
    """The draw's options, its projects by key and why it left each other project out."""
    skipped = {}
    options, projects, _, _ = c.offers(snapshot, nav, random.Random(0), skipped)
    return options, projects, {key: why for key, (_, why, _) in skipped.items()}


def test_a_finished_adventure_with_no_lap_on_offer_hunts():
    # A finished Red idled 1,280,112 of 2,000,007 frames: every hunt waited for a League lap, and no lap was offered
    # with nobody left to train.
    c, snapshot, nav = finished_run()
    options, projects, skipped = finished_draw(c, snapshot, nav)
    assert c.finished
    assert options and all(projects[option.key].get('comeback') for option in options)
    assert BELOW_LAP not in skipped.values()
    for option in options:
        project = projects[option.key]
        assert project['hunt_F'] > PASS_FLOOR and project['comeback_budget'] == hunt_bound(project, 10, c.wild)
    picked = c.pick(snapshot, nav, random.Random(0), Goal('collect_plan', 'Plan', 'Plan'))
    assert picked is not None and picked[1].score == max(option.score for option in options)


def test_a_hunt_without_a_rating_runs_alone_only_when_no_copy_is_held_and_ratings_can_be_read(monkeypatch):
    projects = {'hunt': comeback('hunt', 16)}
    pidgey, day_care = replace(COMMON, species=sid(16)), Mock(species=sid(16))
    for snapshot in (postgame((pidgey,)), replace(postgame((COMMON,)), daycare=day_care)):
        assert alone(projects, {}, snapshot=snapshot) == ([], {'hunt': UNRATED})
    options, _ = alone(projects, {}, snapshot=postgame((COMMON,)))
    assert [option.key for option in options] == ['hunt'] and projects['hunt']['hunt_chance'] == 1
    monkeypatch.setattr('pokesim.policies.collection.rating_problem', lambda: 'no cartridge')
    assert alone(projects, {}, snapshot=postgame((COMMON,))) == ([], {'hunt': UNRATED})


def alone(projects, tails, dry=None, clock=0, snapshot=None):
    """The last resort's options from ``projects``, ten tiles away, and why it left each other project out."""
    c = Collection()
    c.clock = clock
    travel = dict.fromkeys(projects, 10)
    snapshot = snapshot or postgame((COMMON,))
    priced = [candidate(project, 10, tails, False, frozenset()) for project in projects.values()]
    refused = {}
    c.passing_hunts(priced, projects, travel, tails, gain=0, refused=refused)
    return c.last_resort(snapshot, priced, list(projects.values()), projects, travel, tails, None, dry,
                         refused), refused


def test_two_sources_under_one_key_are_each_judged_by_their_own_odds(monkeypatch):
    # Two rods on one map share a key, and the draw's projects hold only the last one.
    each = {'SUPER_ROD': 1000, 'GOOD_ROD': 20000}
    monkeypatch.setattr(cost, 'catch_frames', lambda *args, rod=None, **kw: cost.FRAMES_PER_CATCH + each[rod])
    c, tails, walk = Collection(), {sid(16): 2.0}, {'pond': 10}
    good, bad = (dict(comeback('pond', 16), rod=rod) for rod in ('SUPER_ROD', 'GOOD_ROD'))
    for candidates in ((good, bad), (bad, good)):
        candidates = [dict(project) for project in candidates]
        projects = {'pond': candidates[-1]}
        priced = [candidate(project, 10, tails, False, frozenset()) for project in candidates]
        options = c.last_resort(postgame((COMMON,)), priced, candidates, projects, walk, tails, None, None, {})
        assert [option.key for option in options] == ['pond'] and projects['pond']['rod'] == 'SUPER_ROD'
        assert projects['pond']['hunt_F'] == max(project['hunt_F'] for project in candidates)
        assert len({project['hunt_F'] for project in candidates}) == 2


def test_a_hunt_under_the_floor_runs_only_when_nothing_else_is_left_best_chance_first():
    projects = {name: comeback(name, species) for name, species in (('likely', 16), ('rare', 19), ('rarer', 21))}
    tails = {sid(16): 50.0, sid(19): 1.0, sid(21): 0.5}
    options, refused = alone(projects, tails)
    assert [option.key for option in options] == ['likely'] and refused == {'rare': UNLIKELY, 'rarer': UNLIKELY}
    assert projects['likely']['last_resort'] == ALONE
    # The likely one is dry, so the best chance under the floor runs, then the next, then none until a cooldown ends.
    options, refused = alone(projects, tails, {'likely': 0}, 1)
    assert [option.key for option in options] == ['rare'] and refused == {'likely': COOLING, 'rarer': UNLIKELY}
    assert projects['rare']['last_resort'] == UNDER_FLOOR and projects['rare']['comeback_budget'] > 0
    options, _ = alone(projects, tails, {'likely': 0, 'rare': 1}, 2)
    assert [option.key for option in options] == ['rarer']
    options, refused = alone(projects, tails, {'likely': 0, 'rare': 1, 'rarer': 2}, 3)
    assert not options and set(refused.values()) == {COOLING}
    options, _ = alone(projects, tails, {'likely': 0, 'rare': 1, 'rarer': 2}, marathon.INTERVAL)
    assert [option.key for option in options] == ['likely']


def test_an_ordinary_hunt_under_the_floor_is_the_last_resort_too():
    hunt = {**comeback('spent', 19), 'comeback': None}
    options, _ = alone({'spent': hunt}, {sid(19): 1.0})
    assert [option.key for option in options] == ['spent']
    assert hunt['last_resort'] == UNDER_FLOOR and 'comeback_budget' not in hunt


def test_an_empty_draw_is_asked_again_when_the_first_cooldown_ends():
    c, snapshot, nav = finished_run()
    _, projects, _ = finished_draw(c, snapshot, nav)
    c.clock = 5000
    c.repeats = Repeats()
    c.repeats.dry = {key: 4000 for key in projects} | {next(iter(projects)): 3000}
    plan = Goal('collect_plan', 'Plan', 'Plan')
    snapshot = replace(snapshot, frame=700)
    assert c.pick(snapshot, nav, random.Random(0), plan) is None
    wait = 3000 + marathon.INTERVAL - 5000
    assert c.idle_until == 700 + wait
    c.clock += wait
    assert c.pick(replace(snapshot, frame=700 + wait), nav, random.Random(0), plan) is not None


def test_a_cooldown_hidden_by_another_refusal_under_its_key_still_wakes_the_draw():
    # A pond's hunt with the held rod cools under the same key as one refused for a missing rod.
    c, snapshot, nav = finished_run()
    _, projects, _ = finished_draw(c, snapshot, nav)
    c.clock = 5000
    c.repeats = Repeats()
    c.repeats.dry = dict.fromkeys(projects, 4000)
    offers = c.offers

    def refused_first(s, nav, rng, skipped):
        skipped.update({key: (project, NO_STEP, None) for key, project in projects.items()})
        return offers(s, nav, rng, skipped)
    c.offers = refused_first
    assert c.pick(replace(snapshot, frame=700), nav, random.Random(0), Goal('collect_plan', 'Plan', 'Plan')) is None
    assert c.idle_until == 700 + 4000 + marathon.INTERVAL - 5000


def test_the_marathon_comes_early_only_when_no_hunt_is_left():
    c, snapshot, nav = finished_run()
    options, projects, _ = finished_draw(c, snapshot, nav)
    c.director.completed.update({str(n): 1 for n in range(4)})
    nav.can_cut, snapshot = True, replace(snapshot, saffron_open=True)
    assert not any(projects[option.key]['method'] == 'marathon' for option in finished_draw(c, snapshot, nav)[0])
    c.repeats = Repeats()
    c.repeats.dry = dict.fromkeys(projects, 0)
    options, projects, _ = finished_draw(c, snapshot, nav)
    assert [projects[option.key]['method'] for option in options] == ['marathon']
    nav.can_cut = False
    assert not finished_draw(c, snapshot, nav)[0]


def test_an_early_marathon_that_gained_nothing_sits_out_like_the_hunts():
    # A finished race stands nothing down, so only the cooldown keeps it from running again at once.
    c, snapshot, nav = finished_run()
    _, projects, _ = finished_draw(c, snapshot, nav)
    c.director.completed.update({str(n): 1 for n in range(4)})
    nav.can_cut, snapshot = True, replace(snapshot, saffron_open=True)
    c.repeats = Repeats()
    c.repeats.dry = dict.fromkeys(projects, 1000)
    # The store holds no progress row after the race's start.
    c.repeats.reading = lambda read: 0 if read is last_progress_id else False
    plan = Goal('collect_plan', 'Plan', 'Plan')
    started(c.pick(snapshot, nav, random.Random(0), plan))
    assert c.project['method'] == 'marathon'
    c.director.finish(c.project, c.clock, True, 'Target reached')
    c.project, c.clock = None, 900
    assert c.pick(snapshot, nav, random.Random(0), plan) is None
    assert c.idle_until == snapshot.frame + marathon.INTERVAL
    c.clock += marathon.INTERVAL
    assert c.pick(replace(snapshot, frame=c.idle_until), nav, random.Random(0), plan) is not None


def test_a_last_resort_pick_logs_why_and_the_floor_counts_nothing_against_it(caplog):
    # The held copy is so good that a better one is unlikely, and every other hunt is dry.
    c, snapshot, nav = finished_run((replace(COMMON, dvs=(15, 14, 15, 14, 15)),))
    options, projects, skipped = finished_draw(c, snapshot, nav)
    assert UNLIKELY in skipped.values()
    c.repeats = Repeats()
    c.repeats.dry = {option.key: 0 for option in options}
    counted = []
    c.floor_refused = counted.append
    caplog.set_level('INFO')
    started(c.pick(snapshot, nav, random.Random(0), Goal('collect_plan', 'Plan', 'Plan')))
    assert c.project['last_resort'] == UNDER_FLOOR and c.project['hunt_F'] <= PASS_FLOOR
    assert UNDER_FLOOR in caplog.text and not counted


def started(picked):
    """Start the pick's project, as the policy does once the goal the pick gave takes the turn."""
    goal, inner, start = picked
    if start is not None:
        start()


def drawn(c, project):
    """``c``'s pick from a draw that offers only ``project``, ten tiles away."""
    projects = {project['key']: project}
    priced = [candidate(project, 10, {}, False, frozenset())]
    c.offers = lambda *args, **kw: (priced, projects, {project['key']: 10}, {})
    c.plan_token = lambda s: 'drawn'
    snapshot = replace(postgame((mon(species=sid(113), level=100, hp=100, max_hp=100),)),
                       event_flags=flags('EVENT_GOT_POKEDEX'))
    c.completed_champion = True
    return c.pick(snapshot, Navigator(), random.Random(4), Goal('collect_plan', 'Plan', 'Plan'))


def test_a_comeback_is_bound_from_its_start_and_a_dry_one_ends_when_another_project_starts():
    c = Collection()
    c.dry_comeback = True
    c.clock = 5000
    back = comeback('back', 113)
    started(drawn(c, back))
    # The walk in counts against the bound, so it starts with the project.
    assert c.project['comeback_start'] == 5000 and c.dry_comeback
    c.project = None
    other = {'key': 'other', 'method': 'grass', 'map': MAPS['ROUTE_1'], 'species': sid(16)}
    picked = drawn(c, other)
    assert picked is not None and picked[2] is not None
    # Another goal may take the turn from the pick, so the lap keeps its turn until the other project starts.
    assert c.dry_comeback
    started(picked)
    assert 'comeback_start' not in c.project and not c.dry_comeback
