"""A press into a wall, a person or the low side of a ledge counts as a miss at every start frame, on a real Red.

The bot plays a new game until it stands at one of each. Only runs with ROM_PATH set to the owner's cartridge.
"""
import io
import os
from pathlib import Path

import pytest

from pokecore.gen1 import W_CUR_MAP, W_WALK_BIKE_SURF_STATE, W_WALK_COUNTER, W_X, W_Y, movement_ignored
from pokesim.policies.navigation import DIRS, LEDGES, Navigator
from pokesim.runtime.game_loop import play
from pokesim.runtime.headless import HeadlessRun
from pokesim.strategy_data import MAPS, WORLD

ROM = Path(os.environ.get('ROM_PATH', 'roms/pokered.gb'))
OPPOSITE = {'up': 'down', 'down': 'up', 'left': 'right', 'right': 'left'}
LOW_SIDE = {(OPPOSITE[direction], ledge) for direction, _, ledge in LEDGES}
GAME_MINUTES = 60


def place(memory):
    return memory[W_CUR_MAP], memory[W_X], memory[W_Y]


def obstacles(snapshot, nav):
    """The direction of each thing in the player's way, by its kind."""
    world, found = WORLD[snapshot.map], {}
    for direction, (dx, dy) in DIRS.items():
        x, y = snapshot.x + dx, snapshot.y + dy
        if not (0 <= x < world['width'] and 0 <= y < world['height']):
            continue
        tile = nav.active_tile(world, x, y)
        if nav.live_map == snapshot.map and (x, y) in nav.live_positions:
            found['person'] = direction
        elif world['tileset'] == 'OVERWORLD' and (direction, tile) in LOW_SIDE:
            found['ledge'] = direction
        elif tile not in world['passable']:
            found['wall'] = direction
    return found


def misses(pb, state, direction, riding):
    """(presses that left the player standing, those that counted) over every start frame, two presses each."""
    hold, gap = (4, 8) if riding else (8, 12)
    stood = counted = 0
    for start in range(1, 21):
        pb.load_state(io.BytesIO(state))
        if riding:
            pb.memory[W_WALK_BIKE_SURF_STATE] = 1
        pb.tick(start, False)
        nav, here = Navigator(), place(pb.memory)
        for frame in (0, hold + gap):
            [action] = nav.press(here, direction, frame, pb.memory, hold, gap)
            play(pb, action, lambda frames: pb.tick(frames, False))
            if place(pb.memory) != here or pb.memory[W_WALK_COUNTER] or movement_ignored(pb.memory) is not None:
                break
            before = nav.failures.get((here, direction), 0)
            nav.observe(here, frame + hold + gap)
            stood += 1
            counted += (here, direction) in nav.blocked or nav.failures.get((here, direction), 0) > before
    return stood, counted


@pytest.mark.skipif(not ROM.exists(), reason='no ROM')
def test_nearly_every_press_into_something_solid_counts():
    run = HeadlessRun(ROM, seed=7)
    seen = {}
    try:
        while len(seen) < 3 and run.frame < GAME_MINUTES * 3600:
            snapshot = run.read()
            # The opening scenes, up to the starter's name in Oak's lab, read no pad, open ways included.
            if (snapshot.valid and snapshot.party and snapshot.map != MAPS['OAKS_LAB'] and not snapshot.in_battle and not snapshot.textbox
                    and movement_ignored(run.pb.memory) is None and not run.pb.memory[W_WALK_COUNTER]):
                for kind, direction in obstacles(snapshot, run.policy.nav).items():
                    if kind in seen:
                        continue
                    state = io.BytesIO()
                    run.pb.save_state(state)
                    presses = [misses(run.pb, state.getvalue(), direction, riding) for riding in (False, True)]
                    run.pb.load_state(io.BytesIO(state.getvalue()))
                    # A person can walk off before the press.
                    if min(stood for stood, _ in presses) >= 20:
                        seen[kind] = presses
            run.step(snapshot)
    finally:
        run.stop()
    assert set(seen) == {'wall', 'person', 'ledge'}
    for kind, presses in seen.items():
        for stood, counted in presses:
            assert counted >= 0.95 * stood, (kind, presses)
