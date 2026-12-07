"""A Gen I species past its SEARCH_BUDGET searches for a better copy comes back as one bounded hunt, the
comeback, only in place of a League lap at the money cap: while a perfect wild copy would still be kept, while
its price per frame beats the lap's measured gain, and while its chance of a better copy inside its bound is
above PASS_FLOOR. Its bound runs from its start, and a dry one gives the next draw back to the lap.
"""
import json
import random
from dataclasses import replace
from unittest.mock import Mock

from pokesim.investment import SEARCH_BUDGET
from pokesim.planning import cost
from pokesim.planning.arbiter import Candidate, Tier
from pokesim.policies import marathon
from pokesim.policies.collection import (BELOW_LAP, PASS_FLOOR, UNLIKELY, UNRATED, Collection, candidate,
                                         comeback_bound, comeback_turn, kind_frames, pass_chance)
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.stalls import FRAMES_PER_GAME_MINUTE, GATE_QUIET
from pokesim.strategy_data import ITEMS, MAPS, WORLD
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
    assert fresh and all(project['catch_goal'] == 3 and not project.get('comeback') for project in fresh)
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
