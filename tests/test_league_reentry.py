from dataclasses import replace

from pokesim.runtime.policy import PolicyContext
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import journey, milestones, story_goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.policies.team import next_opponent
from pokesim.strategy_data import ITEMS, MAPS
from test_events import snap
from test_strategy import flags, mon


WINS = ('EVENT_BEAT_LORELEIS_ROOM_TRAINER_0', 'EVENT_BEAT_BRUNOS_ROOM_TRAINER_0',
        'EVENT_BEAT_AGATHAS_ROOM_TRAINER_0', 'EVENT_BEAT_LANCE')


def returning_trainer(**changes):
    base = dict(map=MAPS['ROUTE_22_GATE'], x=8, y=6, badges=255,
                party=(mon(level=80, moves=(15, 57, 70, 22)),),
                event_flags=flags('EVENT_GOT_POKEDEX', *WINS))
    base.update(changes)
    return snap(**base)


def test_old_league_wins_route_to_reachable_lobby_before_champion():
    s = returning_trainer()
    goal = story_goal(s)
    assert goal.key == 'league_entrance'
    assert goal.targets == ((MAPS['INDIGO_PLATEAU_LOBBY'], 8, 10),)
    nav = Navigator()
    nav.update_story(s)
    assert nav.route((s.map, s.x, s.y), goal.targets, 0) is not None
    assert next_opponent(s) == 256


def test_lobby_starts_with_lorelei_even_before_old_flags_reset():
    s = returning_trainer(map=MAPS['INDIGO_PLATEAU_LOBBY'])
    assert story_goal(s).key == 'league_lorelei'
    assert story_goal(replace(s, event_flags=flags('EVENT_GOT_POKEDEX'))).key == 'league_lorelei'


def test_inside_a_room_challenge_its_trainer_without_backtracking():
    s = returning_trainer(map=MAPS['AGATHAS_ROOM'], event_flags=flags('EVENT_GOT_POKEDEX'))
    assert story_goal(s).key == 'league_agatha'
    assert next_opponent(s) == 258


def test_after_winning_advance_to_the_immediate_next_room():
    s = returning_trainer(map=MAPS['LORELEIS_ROOM'])
    assert story_goal(s).key == 'league_bruno'
    assert next_opponent(s) == 257
    s = replace(s, map=MAPS['LANCES_ROOM'])
    assert story_goal(s).key == 'league_rival'
    assert next_opponent(s) == 260


def test_actual_champion_victory_still_completes_campaign():
    s = returning_trainer(event_flags=flags('EVENT_GOT_POKEDEX', *WINS, 'EVENT_BEAT_CHAMPION_RIVAL'))
    assert story_goal(s).key == 'champion'


def test_saved_championship_remains_visible_after_league_flags_reset():
    s = returning_trainer(hall_of_fame_count=6, event_flags=flags('EVENT_GOT_POKEDEX'))
    assert milestones(s)['champion']
    assert journey(s, 'collect_train')[-1]['done']
    assert not milestones(replace(s, hall_of_fame_count=0))['champion']


def postgame_policy(**changes):
    s = returning_trainer(map=MAPS['INDIGO_PLATEAU_LOBBY'], x=8, y=10,
                          hall_of_fame_count=6, frame=100,
                          items=((ITEMS['BICYCLE'], 1), (ITEMS['POKE_BALL'], 10), (ITEMS['SUPER_POTION'], 10),
                                 (ITEMS['REVIVE'], 5), (ITEMS['FULL_HEAL'], 3)), **changes)
    p = StrategicPolicy(7)
    p.observed_map = s.map
    # A plan with nothing to do, as when every project stands down.
    p.collection.pick = lambda *args: None
    return p, s


def test_an_empty_postgame_plan_does_not_start_an_accidental_league_attempt():
    p, s = postgame_policy()
    for frame in range(100, 1100, 12):
        p.step(PolicyContext(replace(s, frame=frame), frame, bytearray(65536)))
        # It wanders the lobby between expeditions and never heads for Lorelei.
        assert p.goal.key == 'collect_plan' and p.mode == 'exploring between expeditions'
    assert p.recoveries == 0


def test_the_walk_between_expeditions_names_the_return_and_the_steps_left():
    """The key stays the plan's, since seeds and goal time follow it, and the count is no part of play."""
    p, s = postgame_policy()
    unnamed = [p.step(PolicyContext(replace(s, frame=frame), frame, bytearray(65536))) for frame in (100, 120, 140)]
    assert p.goal.title == 'Plan the next adventure project' and p.goal.steps is None
    p, s = postgame_policy()
    named = []
    for frame, steps in ((100, 1200), (120, 1199), (140, 1)):
        p.collection.wait_for({'name': 'Eevee gift', 'at': 6200, 'steps': steps})
        named.append(p.step(PolicyContext(replace(s, frame=frame), frame, bytearray(65536))))
        count = {1200: '1,200 steps', 1199: '1,199 steps', 1: '1 step'}[steps]
        assert p.goal.title == f'Walk until the next Eevee gift, {count} to go'
        assert p.goal.key == 'collect_plan' and p.details()['objective']['steps'] == steps
    assert named == unnamed


def test_postgame_planning_still_selects_the_next_expedition():
    p, s = postgame_policy()
    del p.collection.pick
    p.step(PolicyContext(s, 0, bytearray(65536)))
    assert p.collection.project is not None
    assert p.goal.key != 'collect_plan'


def test_explicit_postgame_rematch_can_still_enter_the_league():
    p, s = postgame_policy()
    p.collection.project = {'method': 'rematch', 'hof_count': 6, 'key': 'rematch'}
    p.collection.remaining = 300000
    p.step(PolicyContext(s, 0, bytearray(65536)))
    assert p.goal.key == 'league_lorelei'


def test_postgame_policy_finishes_a_league_attempt_already_in_progress():
    p, s = postgame_policy()
    s = replace(s, map=MAPS['AGATHAS_ROOM'], event_flags=flags('EVENT_GOT_POKEDEX'))
    p.observed_map = s.map
    p.step(PolicyContext(s, 0, bytearray(65536)))
    assert p.goal.key == 'league_agatha'


def test_empty_plateau_planner_returns_through_victory_road():
    p, s = postgame_policy()
    s = replace(s, map=MAPS['INDIGO_PLATEAU'], x=9, y=7)
    p.observed_map = s.map
    p.step(PolicyContext(s, 0, bytearray(65536)))
    assert p.goal.key == 'collect_passage'
    assert p.goal.targets == ((MAPS['ROUTE_23'], 8, 138),)
    assert p.mode != 'planning the next expedition'


def test_empty_planner_leaves_the_isolated_east_patch_of_route_23():
    p, s = postgame_policy()
    s = replace(s, map=MAPS['ROUTE_23'], x=19, y=32)
    p.observed_map = s.map
    p.step(PolicyContext(s, 0, bytearray(65536)))
    assert p.goal.key == 'collect_passage'


def test_a_run_without_the_bicycle_takes_the_passage_south_before_fetching_it():
    """The Fan Club is south of Victory Road, so north of it the passage leads and the errand waits. The lobby
    has one door, onto the plateau, so the errand starts there and never heads for Lorelei."""
    for (m, x, y), expected in (((MAPS['INDIGO_PLATEAU'], 9, 7), 'collect_passage'),
                                ((MAPS['ROUTE_23'], 19, 32), 'collect_passage'),
                                ((MAPS['INDIGO_PLATEAU_LOBBY'], 8, 10), 'bike_voucher')):
        p, s = postgame_policy()
        s = replace(s, map=m, x=x, y=y, items=tuple(entry for entry in s.items if entry[0] != ITEMS['BICYCLE']))
        p.observed_map = s.map
        p.step(PolicyContext(s, 0, bytearray(65536)))
        assert p.goal.key == expected
