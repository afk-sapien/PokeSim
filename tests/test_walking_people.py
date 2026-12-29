"""A goal at a person who walks about goes to where they stand now. The Cinnabar fossil scientist walks left and
right, and in Yellow the partner Pokémon then takes the A press meant for them."""
from types import SimpleNamespace

from pokesim.policies.progression import followed, object_goal
from pokesim.strategy_data import MAPS, WORLD

LAB = MAPS['CINNABAR_LAB_FOSSIL_ROOM']


def goal(fragment='SCIENTIST1'):
    return object_goal('collect_fossil', 'Collect it', 'Visit a source', 'CINNABAR_LAB_FOSSIL_ROOM', fragment)


def there(tile, live_map=LAB):
    return SimpleNamespace(live_map=live_map, live_positions=[tile, tuple(WORLD[LAB]['objects'][1][:2])])


def test_the_goal_follows_a_person_who_walked_off():
    home = goal()
    moved = followed(home, there((1, 2)))
    assert (LAB, 1, 3, 'up') in moved.approaches and (LAB, 2, 2, 'left') in moved.approaches
    assert moved.targets == tuple(row[:3] for row in moved.approaches) and moved.facing_at((LAB, 2, 2)) == 'left'
    assert (moved.key, moved.title) == (home.key, home.title)


def test_the_goal_stays_for_a_person_at_home_on_another_map_or_who_stands_still():
    home, still = goal(), goal('SCIENTIST2')
    assert followed(home, there((5, 2))) is home
    assert followed(home, there((1, 2), live_map=MAPS['CINNABAR_ISLAND'])) is home
    assert followed(still, there((1, 2))) is still
