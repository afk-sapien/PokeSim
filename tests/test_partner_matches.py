"""Which held copies answer to a project's trainee (Collection.partner_matches)."""
import random
from dataclasses import asdict, replace

import pytest

from pokecore.identity import legacy, same
from pokesim.policies.collection import Collection
from pokesim.ram import PartyMon, Snapshot, StoredMon
from pokesim.strategy_data import SPECIES
from pokesim.trade.preferences import identity
from test_collection import state

SIDS = sorted(SPECIES)[:6]


def stored(box, position, species, trainer_id, nick='KEPT', level=20):
    return StoredMon(box=box, position=position, species=species, level=level, nick=nick, moves=(33, 0, 0, 0),
                     experience=8000, dvs=(1, 2, 3, 4, 5), stat_exp=(0,) * 5, trainer_id=trainer_id)


def member(species, trainer_id, nick='KEPT', hp=30):
    return PartyMon(species=species, hp=hp, max_hp=30, level=20, nick=nick, dvs=(1, 2, 3, 4, 5), trainer_id=trainer_id)


def held(party, boxes):
    """A read of the game holding ``party`` and ``boxes``."""
    return state(party=tuple(party), stored_details=tuple(boxes),
                 stored_pokemon=tuple((mon.box, mon.species, mon.level, mon.nick) for mon in boxes))


def wanted(mon, **more):
    return {'trainee_key': identity(asdict(mon)), 'family': [mon.species], 'trainee_nick': mon.nick, **more}


@pytest.fixture
def pc_reads(monkeypatch):
    """The storage list of each time the whole PC was read."""
    reads, entries = [], Snapshot.storage_entries

    def storage_entries(self):
        reads.append(self.stored_pokemon)
        return entries(self)
    monkeypatch.setattr(Snapshot, 'storage_entries', storage_entries)
    return reads


def test_the_pc_is_read_once_for_every_trainee_until_it_changes(pc_reads):
    # A Day Care errand asks about its copy and its lent seat in turn on every step, and a battle moves the
    # party's HP on every read.
    copy, seat = stored(0, 0, SIDS[0], 4100), member(SIDS[1], 4101)
    boxes = [copy, stored(0, 1, SIDS[2], 4102)]
    for hp in (30, 29, 28):
        s = held([replace(seat, hp=hp)], boxes)
        assert [row['position'] for row in Collection.partner_matches(s, wanted(copy))] == [0]
        assert [row['party_index'] for row in Collection.partner_matches(s, wanted(seat, scoped_partner=True))] == [0]
        assert Collection.partner_matches(s, wanted(seat))[0]['hp'] == hp
    assert len(pc_reads) == 1
    moved = held([seat], [replace(copy, position=1)])
    assert [row['position'] for row in Collection.partner_matches(moved, wanted(copy))] == [1]
    assert len(pc_reads) == 2


def test_a_caller_that_edits_its_rows_changes_no_later_answer():
    copy = stored(0, 0, SIDS[0], 4200)
    s = held([], [copy])
    Collection.partner_matches(s, wanted(copy))[0]['level'] = 99
    assert Collection.partner_matches(s, wanted(copy))[0]['level'] == copy.level


def test_answers_are_the_ones_a_search_of_everything_held_gives():
    def search(s, project):
        rows = [dict(asdict(mon), party_index=i) for i, mon in enumerate(s.party)] + s.storage_entries()
        rows = [row for row in rows if same(identity(row), project['trainee_key'])]
        if project.get('scoped_partner'):
            rows = [row for row in rows if row['species'] in project['family']]
            nick = project['trainee_nick']
            if nick and nick.upper() not in {SPECIES[sid]['name'].upper() for sid in project['family']}:
                rows = [row for row in rows if row['nick'] == nick]
        return rows

    dice, sizes = random.Random(5), set()
    for _ in range(300):
        pick = lambda: (dice.choice(SIDS), dice.choice((None, 7, 8)), dice.choice(('KEPT', 'OTHER')))
        party = [member(*pick()) for _ in range(dice.randrange(4))]
        boxes = [stored(0, place, *pick()) for place in range(dice.randrange(8))]
        s = held(party, boxes)
        for mon in dice.sample(party + boxes, min(3, len(party + boxes))):
            project = wanted(mon, scoped_partner=dice.random() < 0.5)
            if dice.random() < 0.3:
                # An older key names the trainer and the DVs alone, and answers to every family.
                project['trainee_key'] = legacy(project['trainee_key'])
            found = Collection.partner_matches(s, project)
            assert found == search(s, project)
            sizes.add(len(found))
    assert {0, 1, 2, 3} <= sizes
