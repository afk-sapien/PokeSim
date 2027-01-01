"""Copies of one Pokémon that share a key: one trainer, the same four DVs and one family.

Red, Blue and Yellow make wild DVs from correlated bytes, so such copies are common
(docs/design/achievement-credit.md section 9).
"""
import random
from dataclasses import replace

from pokesim.policies.progression import Goal
from pokesim.ram import PartyMon, StoredMon
from pokesim.runtime.achievement import BEST_KEY, GAP, Achievements, mon_key
from pokesim.runtime.ledger import pokemon_key
from test_box_capacity import collection_with_full_box
from test_events import snap
from test_strategy import mon
from test_supervision import Kv

PIDGEY = 0x24
SLOWBRO = 0x08


def party(level, nick='PIDGEY'):
    return PartyMon(PIDGEY, 50, 50, level, nick, experience=level * 1000, dvs=(1, 2, 3, 4), trainer_id=1)


def boxed(level, box=1, position=0, nick='PIDGEY'):
    """``box`` None is the Day Care."""
    return StoredMon(box, position, PIDGEY, level, nick, (33, 0, 0, 0), level * 1000, (1, 2, 3, 4), (0,) * 5, 1)


LEVELS, TRAINED = pokemon_key(party(1)), mon_key(party(1))


class Run:
    def __init__(self, store=None):
        self.kept, self.frame = Achievements(store), 0

    def look(self, members, boxes=(), day_care=None, step=GAP):
        self.frame += step
        reading = snap(frame=self.frame, party=tuple(members), stored_details=tuple(boxes), daycare=day_care)
        return self.kept.observe(reading, 1, 0)


def test_a_copy_below_its_twin_counts_its_own_levels():
    run = Run()
    run.look([party(50), party(30)])
    assert 'level' in run.look([party(50), party(31)])
    run.look([party(31)], [boxed(50)])                  # deposited: still held, so nothing moves
    assert 'level' in run.look([party(32)], [boxed(50)])
    run.look([party(32)])                               # released: the size waits GAP frames
    run.look([party(32)])
    assert run.kept.levels == {LEVELS: 32}
    assert 'level' in run.look([party(33)])


def test_a_copy_a_reload_brings_back_earns_nothing():
    run = Run()
    run.look([party(50), party(30)])
    run.look([party(30)])
    run.look([party(30)])
    for level in range(31, 36):
        assert 'level' in run.look([party(level)])
    run.kept.restored()                                 # a load from before the release and the training
    assert run.look([party(50), party(30)]) == []
    assert run.look([party(50), party(30)]) == []
    for level in range(31, 36):
        assert 'level' not in run.look([party(50), party(level)])
    assert 'level' in run.look([party(50), party(36)])


def test_a_copy_read_twice_or_not_at_all_for_a_moment_changes_nothing():
    """A Gen I PC move can show a copy twice, or not at all, for up to 47 frames."""
    run = Run()
    run.look([party(50), party(40)])
    for level in range(41, 46):
        run.look([party(50), party(level)])
    run.kept.restored()                                 # a load from before the last levels
    run.look([party(50), party(42)])
    run.look([party(50)], step=1)                       # the copy is gone for a moment
    run.look([party(50), party(42)], step=1)
    run.look([party(50), party(42)], [boxed(42)], step=1)   # and read twice for a moment
    run.look([party(50), party(42)], step=1)
    assert f'{LEVELS}#2' not in run.kept.levels
    for level in range(43, 46):
        assert 'level' not in run.look([party(50), party(level)], step=1)
    assert 'level' in run.look([party(50), party(46)], step=1)


def test_a_boxed_or_day_care_copy_holds_a_place_and_earns_nothing():
    """Day Care levels come from walking, so only a party copy earns credit."""
    run = Run()
    run.look([party(30)], [boxed(50)], boxed(40, box=None))
    for level in range(41, 46):
        assert run.look([party(30)], [boxed(50)], boxed(level, box=None)) == []
    assert {'trained', 'level'} <= set(run.look([party(31)], [boxed(50)], boxed(45, box=None)))
    assert run.kept.levels == {LEVELS: 50, f'{LEVELS}#1': 45, f'{LEVELS}#2': 31}

    # A Day Care copy that walks past a party copy, through the level they share, takes the higher place.
    run = Run()
    run.look([party(40)], (), boxed(38, box=None))
    for level in range(39, 43):
        assert run.look([party(40)], (), boxed(level, box=None)) == []
    assert 'level' in run.look([party(41)], (), boxed(42, box=None))


def test_a_copy_left_below_its_best_counts_once_when_its_twin_goes():
    """The list keeps the released twin's best, so the copy's replay counts once and a second load counts nothing."""
    run = Run()
    run.look([party(50)], [boxed(45)])
    run.kept.restored()
    run.look([party(45)], [boxed(45)])
    run.look([party(45)])                               # the boxed twin is released
    run.look([party(45)])
    assert all('level' in run.look([party(level)]) for level in range(46, 51))
    run.kept.restored()
    run.look([party(45)])
    assert not any('level' in run.look([party(level)]) for level in range(46, 51))


def test_a_deploy_seeds_the_places_below_the_one_best_kept():
    """An older store keeps one best per key. The other places seed in silence."""
    store = Kv({BEST_KEY: {'bests': {'badges': 0, 'owned': 1, 'areas': 1, 'experience': 39000, 'wins': 0},
                           'trained': {TRAINED: 40000}, 'eggs': {}, 'levels': {LEVELS: 40}, 'held': None,
                           'copies': []}})
    run = Run(store)
    boxes = [boxed(40, position=0), boxed(38, position=1)]
    assert run.look([party(39)], boxes) == []
    assert run.look([party(39)], boxes) == []
    assert run.kept.levels == {LEVELS: 40, f'{LEVELS}#1': 39, f'{LEVELS}#2': 38}
    assert {'trained', 'level'} <= set(run.look([party(40)], boxes))
    assert store.saved[BEST_KEY]['levels'] == {LEVELS: 40, f'{LEVELS}#1': 40, f'{LEVELS}#2': 38}


def offered(party_copies, stored, level=48):
    """The (box, nickname) of each Slowbro copy the plan offers to train. ``level`` is for the boxed copies."""
    p, s = collection_with_full_box(party_size=2)
    lead = mon(level=100, hp=100, max_hp=100, defense=100, trainer_id=1, dvs=(9,) * 5)
    members = [mon(species=SLOWBRO, level=48, nick=nick, experience=experience, trainer_id=1, dvs=(5,) * 5,
                   hp=100, max_hp=100) for nick, experience in party_copies]
    details = tuple(StoredMon(box, position, SLOWBRO, level, nick, (33, 0, 0, 0), experience, (5,) * 5, (0,) * 5, 1)
                    for box, position, nick, experience in stored)
    counts = [20] + [0] * 11
    for copy in details:
        counts[copy.box] += 1
    s = replace(s, party=(lead, *members), box_counts=tuple(counts), stored_details=details,
                stored_pokemon=tuple((copy.box, SLOWBRO, level, copy.nick) for copy in details))
    found = []
    goal = p.collection.goal

    def spy(snapshot, project=None, appearances=None):
        if project and project.get('method') == 'train':
            found.append((project['box'], project['trainee_nick']))
        return goal(snapshot, project, appearances)
    p.collection.goal = spy
    p.collection.project = None
    p.collection.last_choice = -100000
    p.collection.choose(s, p.nav, random.Random(1), Goal('idle', 'Idle', 'Idle'))
    return set(found)


def test_only_the_leading_copy_of_one_pokemon_trains():
    """The order is by experience, then the party before the boxes, then the box and its slot."""
    assert offered([('SLOWA', 110000)], [(1, 0, 'SLOWB', 112000)]) == {(1, 'SLOWB')}
    assert offered([('SLOWA', 110000)], [(1, 0, 'SLOWB', 110000)]) == {(None, 'SLOWA')}
    # Two alike in the party share one key and one value, so either name will do.
    assert offered([('SLOWA', 110000), ('SLOWB', 110000)], []) in ({(None, 'SLOWA')}, {(None, 'SLOWB')})
    assert offered([], [(1, 0, 'SLOWB', 110000), (2, 0, 'SLOWA', 110000)]) == {(1, 'SLOWB')}
    assert offered([], [(1, 0, 'SLOWB', 110000), (1, 1, 'SLOWA', 110000)]) == {(1, 'SLOWB')}


def test_a_twin_of_a_copy_trains_no_more_once_the_other_is_at_level_100():
    assert offered([('SLOWA', 110000)], [(1, 0, 'SLOWB', 970299)], level=99) == {(1, 'SLOWB')}
    assert offered([('SLOWA', 110000)], [(1, 0, 'SLOWB', 1000000)], level=100) == set()
