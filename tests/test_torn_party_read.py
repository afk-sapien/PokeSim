"""A Gen I party read never hands out a Pokémon the cartridge is still writing into a party slot.

A withdraw from the PC or the Day Care (pret's _MoveMon) raises the party count, lists the species and
copies the 33 bytes the box keeps into the new slot: species, trainer ID, experience, DVs and the rest.
It then works the level out of the experience one level at a time, about half a frame a level, and only
after that writes the party level byte and the stats. So for up to about 47 frames the slot holds the
new copy with the level of the Pokémon that sat there before. An observation in that window paired the
copy with its box self by trainer ID and DVs and wrote a level row at the old level, a false 100 when a
level 100 had left the slot. Every other reader saw the same torn party.

The read now checks each counted slot, its species against the species list and its level against
its experience, and a party that fails is not used: the last whole party stands in for it, if one was
read in the last 120 frames, and the machine counts the read in ``torn_party_reads``.
"""
import io
import os
from pathlib import Path

import pytest

from pokecore.formulas import experience_at, level_at
from pokesim import ram, yellow
from pokesim.policies.battle import needs_healing
from pokesim.strategy_data import SPECIES
from test_trade_save import ABRA, MACHOKE, Memory, populate

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_ROOT = Path(os.environ.get('POKESIM_SCENARIOS') or Path(os.environ.get('DATA_DIR', ROOT / 'data')) / 'scenarios')
# Standing at BILL's PC in Saffron with the withdraw list one A press away. Four A presses take the
# first Pokémon of the box into the sixth party slot, which a level 100 left earlier.
SAFFRON = SCENARIO_ROOT / 'red-saffron-release-20261012' / 'start.state'
RED_ROM = Path(os.environ.get('ROM_PATH', 'roms/pokered.gb'))


def put(memory, slot, species, level, *, experience=None):
    """Party slot ``slot`` (from 0): its species list entry and its 44-byte struct."""
    exp = experience_at(level, SPECIES[species]['growth']) if experience is None else experience
    struct = bytearray(ram.PARTY_STRUCT)
    struct[0] = species
    struct[1:3] = struct[0x22:0x24] = (50).to_bytes(2, 'big')
    struct[3] = struct[0x21] = level
    struct[0x0C:0x0E] = (slot + 1).to_bytes(2, 'big')
    struct[0x0E:0x11] = exp.to_bytes(3, 'big')
    struct[0x1B:0x1D] = bytes((0x12 + slot, 0x34))
    base = ram.W_PARTY_MONS + slot * ram.PARTY_STRUCT
    memory[base:base + ram.PARTY_STRUCT] = struct
    memory[ram.W_PARTY_SPECIES + slot] = species


def game(*members):
    """A game whose party is ``members``, each a (species, level) with that level's experience."""
    memory = populate(Memory(), contents=())
    memory[ram.W_PARTY_COUNT] = len(members)
    for slot, (species, level) in enumerate(members):
        put(memory, slot, species, level)
    memory[ram.W_PARTY_SPECIES + len(members)] = 0xFF
    return memory


def level_byte(slot):
    return ram.W_PARTY_MONS + slot * ram.PARTY_STRUCT + 0x21


def test_a_withdraw_reads_the_last_whole_party_until_the_level_is_written():
    memory = game((ABRA, 30))
    whole = ram.read_snapshot(memory, 10).party
    # The copy's box bytes are in the second slot, and the level byte is still the last occupant's.
    memory[ram.W_PARTY_COUNT] = 2
    put(memory, 1, MACHOKE, 41)
    memory[level_byte(1)] = 100
    assert ram.read_snapshot(memory, 40).party is whole
    assert memory.torn_party_reads == 1
    memory[level_byte(1)] = 41
    assert [mon.level for mon in ram.read_snapshot(memory, 70).party] == [30, 41]
    assert memory.torn_party_reads == 1


def test_a_deposit_that_has_shifted_the_species_list_but_not_the_structs_is_not_read():
    memory = game((ABRA, 30), (MACHOKE, 41))
    whole = ram.read_snapshot(memory, 10).party
    # _RemovePokemon lowers the count and shifts the species list before it moves the structs up.
    memory[ram.W_PARTY_COUNT] = 1
    memory[ram.W_PARTY_SPECIES] = MACHOKE
    assert ram.read_snapshot(memory, 40).party is whole
    assert memory.torn_party_reads == 1


def test_a_pokemon_on_the_naming_screen_reads_as_it_is():
    memory = game((ABRA, 30))
    ram.read_snapshot(memory, 10)
    # AddPartyMon raises the count and lists the species before the nickname screen, and fills the
    # struct after it, so the slot reads as species 0 for as long as the screen is up (PartyMon.pending).
    memory[ram.W_PARTY_COUNT] = 2
    memory[ram.W_PARTY_SPECIES + 1] = MACHOKE
    base = ram.W_PARTY_MONS + ram.PARTY_STRUCT
    memory[base:base + ram.PARTY_STRUCT] = bytes(ram.PARTY_STRUCT)
    party = ram.read_snapshot(memory, 4000).party
    assert len(party) == 2 and party[1].pending
    assert getattr(memory, 'torn_party_reads', 0) == 0


def test_a_catch_into_a_slot_a_deposit_left_reads_the_party_from_before_the_catch():
    # _RemovePokemon never clears the struct it vacates, so the nickname screen shows the last
    # occupant's struct under the new species in the list, not species 0.
    memory = game((ABRA, 30), (MACHOKE, 41))
    memory[ram.W_PARTY_COUNT] = 1
    memory[ram.W_PARTY_SPECIES + 1] = 0xFF
    whole = ram.read_snapshot(memory, 10).party
    memory[ram.W_PARTY_COUNT] = 2
    memory[ram.W_PARTY_SPECIES + 1] = ABRA
    assert ram.read_snapshot(memory, 40).party is whole
    assert memory.torn_party_reads == 1


def naming(species, *members):
    """``members`` and one more slot on the nickname screen, listed as ``species``, that still holds the
    struct of a level 41 Machoke stored earlier."""
    memory = game(*members, (MACHOKE, 41))
    memory[ram.W_PARTY_SPECIES + len(members)] = species
    return memory


def test_a_gift_on_a_long_naming_screen_is_joining_and_not_the_last_occupant():
    memory = game((ABRA, 30), (MACHOKE, 41))
    memory[ram.W_PARTY_COUNT] = 1
    memory[ram.W_PARTY_SPECIES + 1] = 0xFF
    ram.read_snapshot(memory, 10)
    memory[ram.W_PARTY_COUNT] = 2
    memory[ram.W_PARTY_SPECIES + 1] = ABRA
    party = ram.read_snapshot(memory, 131).party
    assert party[0].species == ABRA and party[1].pending and party[1].name == 'Joining the team'
    # The screen closes and the struct is written.
    put(memory, 1, ABRA, 15)
    party = ram.read_snapshot(memory, 1900).party
    assert (party[1].species, party[1].level) == (ABRA, 15)


def test_a_load_on_the_naming_screen_reads_the_slot_as_joining():
    memory = naming(ABRA, (ABRA, 30))
    party = ram.read_snapshot(memory, 10).party
    assert party[0].species == ABRA and party[1].pending
    assert not needs_healing(party), 'a slot with no Pokémon in it yet has not fainted'
    put(memory, 1, ABRA, 15)
    assert ram.read_snapshot(memory, 40).party[1].level == 15


def test_a_mismatch_in_any_other_slot_reads_as_it_is():
    memory = game((ABRA, 30), (MACHOKE, 41))
    memory[ram.W_PARTY_SPECIES] = MACHOKE
    assert [mon.species for mon in ram.read_snapshot(memory, 10).party] == [ABRA, MACHOKE]
    memory[ram.W_PARTY_SPECIES + 1] = ABRA
    assert [mon.species for mon in ram.read_snapshot(memory, 40).party] == [ABRA, MACHOKE]


def test_an_evolution_learning_a_move_reads_as_it_is():
    # The struct is a Machoke and the list still says Machop for as long as the move texts are up.
    machop = next(sid for sid in SPECIES if MACHOKE in ram._evolutions(sid))
    party = ram.read_snapshot(naming(machop, (ABRA, 30)), 10).party
    assert [mon.species for mon in party] == [ABRA, MACHOKE]


def test_a_level_up_in_battle_reads_as_it_is():
    # GainExperience adds the experience, prints "gained N EXP. Points!" and only then works out
    # and writes the new level. Until it does, the level byte is the level the game has.
    memory = game((ABRA, 30))
    memory[ram.W_IS_IN_BATTLE] = 1
    ram.read_snapshot(memory, 10)
    memory[ram.W_PARTY_MONS + 0x0E:ram.W_PARTY_MONS + 0x11] = experience_at(31, SPECIES[ABRA]['growth']).to_bytes(3, 'big')
    party = ram.read_snapshot(memory, 40).party
    assert party[0].level == 30 and party[0].experience == experience_at(31, SPECIES[ABRA]['growth'])
    assert getattr(memory, 'torn_party_reads', 0) == 0


def test_a_party_with_no_whole_read_in_the_last_120_frames_reads_as_it_is():
    memory = game((ABRA, 30))
    ram.read_snapshot(memory, 10)
    memory[ram.W_PARTY_COUNT] = 2
    put(memory, 1, MACHOKE, 41)
    memory[level_byte(1)] = 100
    assert [mon.level for mon in ram.read_snapshot(memory, 131).party] == [30, 100]
    # A load goes back in frames, and the last whole party then belongs to another game.
    memory = game((ABRA, 30))
    ram.read_snapshot(memory, 500)
    memory[ram.W_PARTY_COUNT] = 2
    put(memory, 1, MACHOKE, 41)
    memory[level_byte(1)] = 100
    assert len(ram.read_snapshot(memory, 100).party) == 2
    assert memory.torn_party_reads == 1


needs_saffron = pytest.mark.skipif(not RED_ROM.exists() or not SAFFRON.exists(), reason='no ROM or no Saffron scenario')


def saffron_withdraw():
    """The Saffron withdraw frame by frame as (frame, memory), the first before any press."""
    from pokesim.checkpoints import open_state
    pb = yellow.open_emulator(str(RED_ROM), yellow=False, snapshot=True, window='null', sound_emulated=False,
                              ram_file=io.BytesIO(bytes(32768)))
    try:
        with open_state(SAFFRON) as stream:
            pb.load_state(stream)
        frame = 0
        yield frame, pb.memory
        for _ in range(4):
            pb.press('a')
            for wait in range(61):
                if wait == 1:
                    pb.release('a')
                pb.tick(1)
                frame += 1
                yield frame, pb.memory
    finally:
        pb.stop(save=False)


@needs_saffron
def test_a_withdraw_on_the_cartridge_never_reads_a_slot_mid_write():
    frames = saffron_withdraw()
    _, memory = next(frames)
    before = len(ram.read_snapshot(memory, 0).party)
    for frame, memory in frames:
        party = ram.read_snapshot(memory, frame).party
        assert all(mon.level == level_at(mon.experience, SPECIES[mon.species]['growth'])
                   for mon in party), f'frame {frame}'
        torn = memory.torn_party_reads if hasattr(memory, 'torn_party_reads') else 0
    # The window was really there: about 14 frames for this copy, each one kept back.
    assert torn >= 10
    assert len(party) == before + 1


@needs_saffron
def test_the_withdraw_confirm_never_sees_the_party_that_stands_in():
    # Core's WithdrawPokemon confirms on the raw party and box counts, and pret's RemovePokemon takes the
    # copy out of the box only after _MoveMon has written its level. So on every frame the confirm holds,
    # the party read is whole and holds the copy. The Day Care take confirms by identity through Core's
    # own party read, which has no stand-in. The policy decides again only after the shortcut settles,
    # so it never reads the party that stands in as a withdraw that did not happen.
    from types import SimpleNamespace
    from pokecore.shortcuts.actions import WithdrawPokemon
    confirm = WithdrawPokemon(0, version='red')
    frames = saffron_withdraw()
    _, memory = next(frames)
    confirm.before = (memory[ram.W_PARTY_COUNT], memory[ram.W_BOX_COUNT])
    confirmed = 0
    for frame, memory in frames:
        party = ram.read_snapshot(memory, frame).party
        if confirm.effect(SimpleNamespace(memory=memory)):
            confirmed += 1
            assert len(party) == confirm.before[0] + 1, f'frame {frame}'
        torn = memory.torn_party_reads if hasattr(memory, 'torn_party_reads') else 0
    assert confirmed and torn >= 10


def repeat_of(species, held, catch_goal=1):
    """A Collection running a repeat catch of ``species`` that started with ``held`` copies."""
    from pokesim.policies.collection import Collection
    collection = Collection()
    collection.project = {'method': 'grass', 'species': species, 'key': 'repeat', 'repeat': True,
                          'initial_count': held, 'catch_goal': catch_goal}
    collection.remaining = 36000
    return collection


@needs_saffron
def test_no_project_is_judged_while_a_shortcut_moves_a_pokemon():
    # pret's _MoveMon copies the withdrawn Pokémon into the party before RemovePokemon takes it out of
    # the box, so for a frame the game holds it twice, and that read is whole. A repeat of its species
    # counted the second copy as a catch there and finished. The policy tells observe that a shortcut
    # runs, and no project is judged until it settles.
    from pokesim.policies.collection import held_count
    frames = saffron_withdraw()
    _, memory = next(frames)
    s = ram.read_snapshot(memory, 0)
    species = s.boxed_pokemon[0][0]
    held = held_count(s, species)
    collection = repeat_of(species, held)
    # The catch count in gains keeps the most catches ever seen, and progress reads it. With two
    # catches to go the latch shows without the repeat finishing: judged mid-move, it keeps a catch.
    latched, settled = repeat_of(species, held, catch_goal=2), repeat_of(species, held, catch_goal=2)
    twice = 0
    for frame, memory in frames:
        s = ram.read_snapshot(memory, frame)
        twice += held_count(s, species) > held
        collection.observe(s, settling=True)
        settled.observe(s, settling=True)
        latched.observe(s)
        assert collection.project is not None, f'frame {frame}'
    collection.observe(s)
    settled.observe(s)
    assert twice
    assert collection.project is not None and not collection.project.get('gains', {}).get('catches')
    assert latched.project['gains']['catches'] == 1
    assert settled.project is not None and not settled.project.get('gains', {}).get('catches')


def test_a_shortcut_that_never_settles_ends_at_its_own_budget_and_projects_are_judged_again():
    from pokecore.shortcuts.machine import Shortcut, StopReason
    from pokesim.policies.collection import held_count
    from pokesim.shortcuts import ShortcutRunner

    class Stuck(Shortcut):
        def flow(self):
            while True:
                yield None

    memory = game((ABRA, 30))
    s = ram.read_snapshot(memory, 0)
    # The repeat holds one copy more than it started with, so it is finished once it is judged.
    collection = repeat_of(ABRA, held_count(s, ABRA) - 1)
    runner = ShortcutRunner()
    runner.start(Stuck(version='red', max_steps=5), 'stuck', 0, memory)
    steps = 1
    while runner.active:
        collection.observe(s, settling=runner.active)
        assert collection.project is not None
        runner.step(memory, None, steps)
        steps += 1
    assert runner.last.reason is StopReason.BUDGET and steps <= 7
    collection.observe(s, settling=runner.active)
    assert collection.project is None and collection.history[-1].startswith('Completed')
