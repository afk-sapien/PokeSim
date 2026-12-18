"""Copies of one Pokémon that share a key: one trainer, the same four DVs and one family.

Red, Blue and Yellow make wild DVs from correlated bytes, so such copies are common: the hosted Gen I runs held
16 same-key groups in December 2026. The credit tables kept one best per key, so a copy below its stronger twin
trained for nothing and the stall alert fired. The trainee pick offered every tied copy, so two copies of one
Pokémon took turns training (docs/design/achievement-credit.md section 9).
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
    """Trainer 1's Pidgey with DVs 1/2/3/4 in the party, with 1,000 experience a level."""
    return PartyMon(PIDGEY, 50, 50, level, nick, experience=level * 1000, dvs=(1, 2, 3, 4), trainer_id=1)


def boxed(level, box=1, position=0, nick='PIDGEY'):
    """The same Pidgey in a box, or at the Day Care with ``box`` None."""
    return StoredMon(box, position, PIDGEY, level, nick, (33, 0, 0, 0), level * 1000, (1, 2, 3, 4), (0,) * 5, 1)


LEVELS, TRAINED = pokemon_key(party(1)), mon_key(party(1))


class Run:
    """One run's bests, read every ``step`` frames."""

    def __init__(self, store=None):
        self.kept, self.frame = Achievements(store), 0

    def look(self, members, boxes=(), day_care=None, step=GAP):
        self.frame += step
        reading = snap(frame=self.frame, party=tuple(members), stored_details=tuple(boxes), daycare=day_care)
        return self.kept.observe(reading, 1, 0)


def test_a_copy_below_its_twin_counts_its_own_levels():
    """Either copy past its own place counts, and the copy that stays counts once its stronger twin leaves."""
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
    """A reload to before a release seeds the returned copy at its level, and the copy that stayed keeps its best,
    so training it again up to that best counts nothing."""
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
    """A Gen I PC move can show a copy twice, or not at all, for up to 47 frames (torn party read). Taken at once,
    either would set the copy below its own best again, and a replay would count."""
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
    """Day Care levels come from walking, so only a party copy earns credit. A copy elsewhere still takes its place
    among the bests, so a party copy below it counts its own levels."""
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
    """The weak case: a load leaves the party copy below its best, and then its equal twin is released. The list
    keeps the twin's best, so the copy's replay counts once. A second load counts nothing."""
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
    """The hosted Yellow group: one copy in the party at level 39, two in the boxes at 40 and 38. The store kept one
    best, 40, from when the boxed copy trained in the party. The other places seed in silence, and the party copy
    reaching 40 counts."""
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
    """The (box, nickname) of each Slowbro copy the plan offers to train. Each copy is trainer 1's Slowbro with DVs
    of 5, so every copy has one key. Party copies are at level 48, boxed ones at ``level``."""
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
    """Copies of one Pokémon tie on potential, so each passed the best-copy gate and they took turns training. Only
    the first trains, by experience, then the party before the boxes, then the slot or the box and its slot."""
    assert offered([('SLOWA', 110000)], [(1, 0, 'SLOWB', 112000)]) == {(1, 'SLOWB')}
    assert offered([('SLOWA', 110000)], [(1, 0, 'SLOWB', 110000)]) == {(None, 'SLOWA')}
    assert offered([('SLOWA', 110000), ('SLOWB', 110000)], []) == {(None, 'SLOWA')}
    assert offered([], [(2, 0, 'SLOWA', 110000), (1, 0, 'SLOWB', 110000)]) == {(1, 'SLOWB')}
    assert offered([], [(1, 1, 'SLOWA', 110000), (1, 0, 'SLOWB', 110000)]) == {(1, 'SLOWB')}


def test_a_twin_of_a_level_100_copy_does_not_train():
    """The copy with the most experience leads its key even at level 100, where it trains no further, so its twins do
    not train either: the level 100 credit is already earned."""
    assert offered([('SLOWA', 110000)], [(1, 0, 'SLOWB', 970299)], level=99) == {(1, 'SLOWB')}
    assert offered([('SLOWA', 110000)], [(1, 0, 'SLOWB', 1000000)], level=100) == set()
