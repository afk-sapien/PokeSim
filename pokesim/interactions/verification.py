"""Independent read-only validation of authentic cartridge trade results."""
from __future__ import annotations

import io

from pokecore.gen1 import individual_data
from pokecore.identity import GEN1_DEX, family_key as trade_key
from pokecore.trade import boxed_inventory, gen1_party as party, verify_gen1_received, walking_party_preserved
from .cable import checked
from pokecore.centers import CENTERS, safe_center


def individual_key(row):
    """Stable individual identity, independent of evolution and party placement."""
    mon = individual_data(row['struct'])
    return trade_key(mon['trainer_id'], mon['dvs'], GEN1_DEX.get(row['struct'][0]))


def verify_exchange(side, before, incoming, selected_slot, boxes):
    from pokesim.ram import decode_text, read_snapshot
    from pokesim.strategy_data import SPECIES
    after = party(side.pb.memory, side.sym)
    checked(len(after) == len(before), 'Trade changed party size')
    checked(after[:-1] == before[:selected_slot] + before[selected_slot + 1:],
            'Untraded party members changed')
    received = after[-1]
    evidence = verify_gen1_received(incoming, received, decode=decode_text,
                                    names={species: entry['name'] for species, entry in SPECIES.items()})
    checked(boxed_inventory(side.pb.memory, side.sym) == boxes, 'Boxed inventory changed')
    snapshot = read_snapshot(side.pb.memory, side.frame)
    checked({SPECIES[evidence[species]]['dex'] for species in ('incoming_species', 'received_species')} <= snapshot.owned,
            'Cartridge did not update received species in Pokedex')
    checked(side.counts['TradeCenter_Trade'] == 1, 'Expected exactly one cartridge trade')
    checked(side.counts['TradeCenter_Trade.tradeCompleted'] == 1, 'Trade animation did not complete')
    checked(side.counts['SavePartyAndDexData'] == 2, 'Expected pre-connection and post-trade saves')
    checked(side.counts['ReturnToCableClubRoom'] == 1, 'Trade menu was not cancelled normally')
    source_center = getattr(side, 'source_center_map', None)
    checked(safe_center(snapshot, source_center, side.pb.memory),
            'Trade did not return to its original supported Center')
    checked(side.get('wLinkState') == 0 and not side.attached, 'Live cable state remained after return')
    return after, {**evidence, 'received_key': individual_key(received),
                   'party_conserved': True, 'boxes_unchanged': True, 'pokedex_updated': True,
                   'source_center_map': source_center, 'safe_return_map': snapshot.map, 'safe_return_x': snapshot.x,
                   'safe_return_y': snapshot.y, 'transport': dict(side.counts)}


def verify_control(pb, source_center, expected, symbols):
    from pokesim.ram import read_snapshot
    from pokesim.policies.navigation import Navigator
    before = read_snapshot(pb.memory, 0)
    position = (before.map, before.x, before.y)
    checked(position == CENTERS[source_center]['rendezvous'], 'Restart missed the Cable Club return position')
    def step(button, target):
        origin = read_snapshot(pb.memory, 0)
        origin_position = (origin.map, origin.x, origin.y)
        for attempt in range(3):
            pb.button_press(button)
            pb.tick(8)
            pb.button_release(button)
            pb.tick(60)
            after = read_snapshot(pb.memory, 0)
            actual = (after.map, after.x, after.y)
            checked(safe_center(after, source_center, pb.memory) and actual in (origin_position, target),
                    'Restart did not accept normal overworld movement')
            if actual == target:
                return True
        return False

    nav = Navigator()
    choices = [('down', 'up', (position[0], position[1], position[2] + 1)),
               ('left', 'right', (position[0], position[1] - 1, position[2])),
               ('right', 'left', (position[0], position[1] + 1, position[2]))]
    moved = False
    for outward, back, target in choices:
        nav.update_live(read_snapshot(pb.memory, 0), pb.memory)
        if dict(nav.neighbors(position, 0)).get(outward) != target:
            continue
        # A wandering NPC can occupy the chosen tile after the check.
        if step(outward, target):
            checked(step(back, position), 'Restart did not accept normal overworld movement')
            moved = True
            break
    checked(moved, 'Restart did not accept normal overworld movement')
    after = read_snapshot(pb.memory, 0)
    checked(walking_party_preserved(expected, party(pb.memory, symbols)) and after.owned == before.owned,
            'Restart movement changed party or Pokedex')


def verify_restarts(side, state, save, expected):
    from ..yellow import open_emulator
    from pokesim.ram import read_snapshot
    from pokesim.screen import Screen
    source_center = getattr(side, 'source_center_map', None)
    checked(type(source_center) is int and source_center in CENTERS, 'Missing validated source Center')
    def emulator():
        pb = open_emulator(io.BytesIO(side.rom_bytes), ram_file=io.BytesIO(save), window='null',
                   sound_emulated=False, log_level='ERROR')
        pb.set_emulation_speed(0)
        return pb
    pb = emulator()
    try:
        pb.load_state(io.BytesIO(state))
        pb.tick(120)
        checked(party(pb.memory, side.sym) == expected, 'Checkpoint restart changed resulting party')
        snapshot = read_snapshot(pb.memory, 120)
        checked(safe_center(snapshot, source_center, pb.memory) and pb.memory[side.sym['wLinkState'][1]] == 0,
                'Checkpoint restart did not resume in its original safe Center')
        verify_control(pb, source_center, expected, side.sym)
    finally:
        pb.stop(save=False)
    pb = emulator()
    try:
        pb.tick(180)
        continued = False
        for step in range(180):
            screen = Screen(pb.memory)
            if 'CONTINUE' in screen.text:
                continued = True
                button = 'up' if screen.menu_index > 0 else 'a'
            elif 'NEW GAME' in screen.text:
                checked(False, 'Cartridge save has no Continue option')
            elif continued:
                button = None
            else:
                button = 'start' if step % 3 == 0 else 'a'
            snap = read_snapshot(pb.memory, 0)
            if continued and safe_center(snap, source_center, pb.memory) and pb.memory[side.sym['wLinkState'][1]] == 0:
                checked(party(pb.memory, side.sym) == expected, 'Cartridge restart changed resulting party')
                verify_control(pb, source_center, expected, side.sym)
                return {'checkpoint_reload_passed': True, 'cartridge_restart_passed': True,
                        'checkpoint_movement_passed': True, 'cartridge_movement_passed': True,
                        'checkpoint_return_map': source_center, 'cartridge_return_map': source_center}
            if button:
                pb.button_press(button)
            pb.tick(8)
            if button:
                pb.button_release(button)
            pb.tick(60)
        checked(False, 'Cartridge restart did not reach its original safe Center')
    finally:
        pb.stop(save=False)
