"""Cached storage must follow live bytes across mutations, games, and restores."""
import random
from dataclasses import replace

import pytest
from pokecore import regions

from pokesim import ram
from pokesim.trade import boxes
from pokesim.yellow import YellowMemory
from test_trade_save import Memory, entry, populate


def test_unchanged_boxes_reuse_immutable_decoded_records():
    memory = populate(Memory(), contents=((1, 148, 30), (7, 41, 41)))
    first = ram.read_snapshot(memory, 10)
    memory[ram.W_X] = 9
    second = ram.read_snapshot(memory, 11)
    assert second.x == 9 and second.frame == 11
    assert first.stored_details == second.stored_details
    assert all(a is b for a, b in zip(first.stored_details, second.stored_details))


@pytest.mark.parametrize('box', [1, 7])
@pytest.mark.parametrize('offset, value, field', [
    (0, 41, 'species'), (3, 99, 'level'), (8, 33, 'moves'),
    (12, 1, 'trainer_id'), (14, 1, 'experience'), (17, 42, 'stat_exp'), (27, 255, 'dvs'),
])
def test_changed_individual_bytes_invalidate_only_the_changed_box(box, offset, value, field):
    memory = populate(Memory(), contents=((1, 148, 30), (7, 148, 30)))
    before = ram.read_stored_details(memory)
    slot = boxes.read_slot(memory, box, 1)
    raw = bytearray(slot.struct)
    raw[offset] = value
    boxes.write_slot(memory, box, 1, replace(slot, struct=bytes(raw)))
    after = ram.read_stored_details(memory)
    index = 0 if box == 1 else 1
    assert getattr(after[index], field) != getattr(before[index], field)
    assert after[1 - index] is before[1 - index]
    boxes.write_slot(memory, box, 1, slot)
    assert ram.read_stored_details(memory) == before


def test_renames_counts_invalid_slots_and_other_games_do_not_reuse_stale_data():
    memory = populate(Memory(), contents=((1, 148, 30),))
    original = ram.read_stored_details(memory)
    boxes.write_slot(memory, 1, 1, entry(148, 30, nick='NEW'))
    assert ram.read_stored_details(memory)[0].nick == 'NEW'
    boxes.write_slot(memory, 1, 2, entry(41, 50))
    assert len(ram.read_stored_details(memory)) == 2
    memory[ram.W_BOX_COUNT + 22] = 255
    assert [mon.position for mon in ram.read_stored_details(memory)] == [1]
    memory[ram.W_BOX_COUNT] = 0
    assert ram.read_stored_details(memory) == ()
    other = populate(Memory(), contents=((1, 148, 30),))
    assert ram.read_stored_details(other) == original


def test_switching_active_box_uses_wram_instead_of_stale_bank_copy():
    memory = populate(Memory(), contents=((1, 148, 30), (7, 41, 41)))
    before = ram.read_stored_details(memory)
    memory[ram.W_CURRENT_BOX] = 0x80 | 6
    boxes.write_slot(memory, 7, 1, entry(148, 99))
    after = ram.read_stored_details(memory)
    assert after[0] == before[0]
    assert (after[1].species, after[1].level) == (148, 99)


def test_flat_memory_with_initialized_boxes_still_reads_active_box():
    memory = bytearray(65536)
    memory[ram.W_CURRENT_BOX] = 0x80
    memory[ram.W_BOX_COUNT] = 1
    memory[ram.W_BOX_COUNT + 22:ram.W_BOX_COUNT + 55] = entry(148, 30).struct
    assert [(mon.box, mon.species) for mon in ram.read_stored_details(memory)] == [(0, 148)]


def test_box_cache_is_bounded_during_long_running_training():
    regions.clear_region_cache()
    memory = populate(Memory(), contents=((1, 148, 30),))
    for experience in range(200):
        memory[ram.W_BOX_COUNT + 22 + 16] = experience
        ram.read_stored_details(memory)
    assert [name for name in regions._regions if name.startswith('gen1 box')] == ['gen1 box0']


def test_unchanged_party_and_rows_hand_back_the_same_objects():
    memory = populate(Memory(), contents=((1, 148, 30), (7, 41, 41)))
    memory[ram.W_PARTY_COUNT] = 1
    memory[ram.W_PARTY_MONS] = memory[ram.W_PARTY_SPECIES] = 148
    memory[ram.W_PARTY_MONS + 33] = 30
    first = ram.read_snapshot(memory, 10)
    memory[ram.W_X] = 9
    second = ram.read_snapshot(memory, 11)
    assert second.party is first.party and second.party[0].level == 30
    assert all(a is b for a, b in zip(first.stored_pokemon, second.stored_pokemon))
    assert second.owned is first.owned and second.seen is first.seen
    memory[ram.W_PARTY_MONS + 33] = 31
    third = ram.read_snapshot(memory, 12)
    assert third.party[0].level == 31
    assert all(a is b for a, b in zip(first.stored_details, third.stored_details))


PARTS = ('party', 'items', 'owned', 'seen', 'stored_details', 'stored_pokemon', 'unlisted', 'box_counts',
         'boxed_pokemon', 'daycare', 'player_name', 'rival_name', 'hidden_objects', 'event_flags')


@pytest.mark.parametrize('address, value, changed', [
    (ram.W_X, 9, set()),
    (ram.W_EVENT_FLAGS + 9, 1, {'event_flags'}),
    (ram.W_TOGGLE_OBJECT_FLAGS + 3, 1, {'hidden_objects'}),
    (ram.W_NUM_BAG_ITEMS + 2, 7, {'items'}),
    ((3, boxes.S_BOXES + 22 + 3), 42, {'stored_details', 'stored_pokemon'}),
])
def test_each_part_is_the_same_object_until_its_own_bytes_change(address, value, changed):
    memory = populate(Memory(), contents=((1, 148, 30), (7, 41, 41)))
    memory[ram.W_PARTY_COUNT] = 1
    memory[ram.W_PARTY_MONS] = memory[ram.W_PARTY_SPECIES] = 148
    memory[ram.W_PARTY_MONS + 33] = 30
    memory[ram.W_NUM_BAG_ITEMS:ram.W_NUM_BAG_ITEMS + 3] = bytes([1, 4, 5])
    memory[ram.W_DAY_CARE_IN_USE] = 1
    memory[ram.W_DAY_CARE_MON:ram.W_DAY_CARE_MON + 33] = entry(148, 30).struct
    first = ram.read_snapshot(memory, 10)
    assert first.daycare and first.items == ((4, 5),)
    memory[address] = value
    second = ram.read_snapshot(memory, 11)
    assert {name for name in PARTS if getattr(second, name) is not getattr(first, name)} == changed
    assert {name for name in PARTS if getattr(second, name) != getattr(first, name)} == changed


def test_a_decode_with_unchanged_boxes_reads_work_ram_and_each_box_bank_once():
    memory = populate(Memory(), contents=((1, 148, 30), (7, 41, 41)))
    ram.read_snapshot(memory, 10)
    memory[ram.W_X] = 9
    reads = []

    class Counted(Memory):
        def __getitem__(self, key):
            reads.append(key)
            return super().__getitem__(key)

    counted = Counted()
    counted.flat, counted.banks = memory.flat, memory.banks
    assert ram.read_snapshot(counted, 10) == ram.read_snapshot(memory, 10)
    assert len(reads) == 3, reads


@pytest.mark.parametrize('box', [1, 7])
def test_boxes_written_during_a_decode_are_not_kept_for_the_bytes_before_the_write(box):
    class Torn(Memory):
        """Another writer changes a box right after the decode has read both box banks."""
        bank_reads = None

        def __getitem__(self, key):
            value = super().__getitem__(key)
            if isinstance(key, tuple) and self.bank_reads is not None:
                self.bank_reads += 1
                if self.bank_reads == 2:
                    self.bank_reads = None
                    boxes.write_slot(self, box, 1, entry(41, 50))
            return value

    memory = populate(Torn(), contents=((3, 148, 30),))
    flat, banks = bytes(memory.flat), {bank: bytes(raw) for bank, raw in memory.banks.items()}
    regions.clear_region_cache()
    memory.bank_reads = 0
    ram.read_snapshot(memory, 1)
    assert memory.bank_reads is None, 'the write never happened'
    memory.flat[:] = flat
    for bank, raw in banks.items():
        memory.banks[bank][:] = raw
    assert [(mon.box, mon.species) for mon in ram.read_snapshot(memory, 2).stored_details] == [(2, 148)]


def fresh(memory, frame):
    """The snapshot decoded with nothing kept. What was kept before it stays kept after it."""
    kept = dict(regions._regions)
    regions.clear_region_cache()
    snapshot = ram.read_snapshot(memory, frame)
    regions.clear_region_cache()
    regions._regions.update(kept)
    return snapshot


def test_the_boxes_are_read_again_when_only_the_open_box_number_changes():
    memory = populate(Memory(), contents=((2, 148, 30),))
    assert [mon.box for mon in ram.read_snapshot(memory, 1).stored_details] == [1]
    memory[ram.W_CURRENT_BOX] = 0x81        # box 2 is now the empty work RAM copy
    assert ram.read_snapshot(memory, 1).stored_details == () == fresh(memory, 1).stored_details


def test_the_boxes_are_read_again_when_only_the_open_box_changes():
    memory = populate(Memory(), contents=((1, 148, 30),))
    assert ram.read_snapshot(memory, 1).stored_details[0].level == 30
    memory[ram.W_BOX_COUNT + 22 + 3] = 42
    assert ram.read_snapshot(memory, 1).stored_details[0].level == 42


def test_yellow_never_gets_the_boxes_kept_for_red_with_the_same_bytes():
    red, yellow = Memory(), YellowMemory(Memory())
    for memory in (red, yellow):
        populate(memory, contents=((3, 148, 30),))
        command = entry(41, 50)
        boxes.write_slot(memory, 3, 2, replace(command, nickname=b'\x49' + command.nickname[1:]))
    assert ram.read_snapshot(red, 1).unlisted == ((2, 1),)
    assert ram.read_snapshot(yellow, 1).unlisted == ((2, 0), (2, 1))
    assert ram.read_snapshot(red, 1).unlisted == ((2, 1),)


def test_a_long_random_run_reads_the_same_as_a_fresh_decode():
    """Red and Yellow in turn, with bytes that change, change back and stay."""
    rng, machines = random.Random(78), []
    for wrap in (Memory, lambda: YellowMemory(Memory())):
        view = wrap()
        raw = getattr(view, 'raw', view)
        raw.flat[0xC000:0xE000] = rng.randbytes(0x2000)
        populate(view, active=rng.randrange(1, 13), contents=((1, 148, 30), (3, 41, 41), (9, 38, 7)))
        machines.append((raw, view))
    spots = [(ram.W_PARTY_COUNT, 404), (ram.W_NUM_BAG_ITEMS, 42), (ram.W_BOX_COUNT, 1122), (ram.W_CURRENT_BOX, 1),
             (ram.W_EVENT_FLAGS, 320), (ram.W_TOGGLE_OBJECT_FLAGS, 32), (ram.W_DAY_CARE_IN_USE, 70),
             (ram.W_PLAYER_NAME, 11), (ram.W_RIVAL_NAME, 11), (ram.W_DEX_OWNED, 38), (ram.W_TILEMAP, 360)]
    undo, seen = [], set()
    regions.clear_region_cache()
    for step in range(1500):
        raw, view = rng.choice(machines)
        if undo and rng.random() < .3:
            buffer, address, value = undo.pop()
            buffer[address] = value
        for _ in range(rng.choice((0, 1, 1, 3))):
            if rng.random() < .3:
                buffer = raw.banks[rng.choice((2, 3))]
                address = rng.randrange(6) * 1122 + rng.choice((0, 1, 22, 25, rng.randrange(1000)))
            else:
                start, size = rng.choice(spots)
                buffer, address = raw.flat, start + rng.choice((0, rng.randrange(size)))
            undo.append((buffer, address, buffer[address]))
            buffer[address] = rng.choice((0, 1, 2, 6, 20, 148, 0x80, 0x86, 255, rng.randrange(256)))
        kept, expected = ram.read_snapshot(view, step), fresh(view, step)
        assert {name for name in vars(expected) if getattr(kept, name) != getattr(expected, name)} == set(), step
        seen.add((len(expected.stored_details), expected.unlisted, expected.box_counts))
    assert len(seen) > 100, 'the run changed too little'


def test_storage_rows_are_independent_and_match_dataclass_serialization():
    from dataclasses import asdict
    memory = populate(Memory(), contents=((1, 148, 30),))
    snapshot = ram.read_snapshot(memory, 0)
    rows = snapshot.storage_entries()
    assert rows == [asdict(mon) for mon in snapshot.stored_details]
    rows[0]['level'] = 100
    rows.clear()
    assert snapshot.storage_entries()[0]['level'] == 30
    assert snapshot.stored_details[0].level == 30
