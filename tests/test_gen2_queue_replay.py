"""The Gen II request queue on a real cartridge: a run a person's edits changed plays the same again from its trace,
and a training that asks for no evolution gets none."""
import os

import pytest

from test_goal_catalogue import post_game
from tests.test_gen2_requests import hunt, key_of, train

# These saves lack Flash and a Bicycle, which the bot fetches before it starts a request, about 30,000 and 60,000
# frames in. Enough for both requests of the script, and for a training of two levels from a level under 20.
REPLAY_FRAMES = 45000
TRAINING_FRAMES = 120000

# The policy steps at which a person asks for each change. The first request runs from about step 945.
EDITS = {
    40: {'op': 'add', 'request': hunt('a', 129)},
    1000: {'op': 'add', 'request': hunt('b', 16, 'dvs', rating=2)},
    1050: {'op': 'move', 'id': 'b', 'place': 0},
    1200: {'op': 'cancel', 'id': 'a'},
}


def play(rom, checkpoint, folder, script=None):
    """Play into a trace in ``folder``. With no ``script`` a person makes ``EDITS``. Returns (what the run came to,
    the segment read back)."""
    from pokecore import trace as core

    from pokesim.runtime import trace
    from pokesim.runtime.headless import HeadlessRun
    run = HeadlessRun(rom, checkpoint, seed=7, trace=folder, data_root=os.environ['GEN2_DATA_DIR'], queue=script)
    try:
        end, steps = run.frame + REPLAY_FRAMES, 0
        while run.frame < end:
            now = run.read()
            if script is None and steps in EDITS:
                run.edit_requests(EDITS[steps])
            run.step(now)
            steps += 1
        came = run.tracer.recorder.head, run.frame, run.policy.state_dict(), run.policy.requests.queue
        name = run.tracer.name
    finally:
        run.stop()
    return came, core.Trace.read(folder / name / trace.SEGMENT)


def logged(segment):
    return [(record['kind'], record['frame'], record.get('digest'), record.get('source'), record.get('payload'))
            for record in segment.records]


def test_a_run_with_a_queue_replays_from_its_script(tmp_path):
    from pokesim.runtime import trace
    rom, checkpoint = post_game(2)
    came, segment = play(rom, checkpoint, tmp_path / 'first')
    script = trace.queue_script(segment)
    assert script == list(EDITS.items())
    outcomes = [record['payload'] for record in segment.records if record.get('source') == 'queue_outcome']
    assert {row['running'] for row in outcomes} >= {'a', 'b'}
    again, copy = play(rom, checkpoint, tmp_path / 'again', script)
    assert logged(copy) == logged(segment)
    assert again == came


def one_level_short(data, snapshot):
    """A low Pokémon that evolves at its next level, or None."""
    return next((mon for mon in (*snapshot.party, *snapshot.stored) if not mon.egg and mon.level < 20
                 and mon.held_item != data.items['EVERSTONE'] and any(
                     evo['method'] == 'level' and int(evo['requirements'][0]) == mon.level + 1
                     for evo in data.species[mon.species]['evolutions'])), None)


def test_a_training_that_asks_for_no_evolution_stops_it_on_the_cartridge():
    from pokesim.runtime.headless import HeadlessRun
    crystal, checkpoint = post_game(2)
    for game in ('silver', 'gold', 'crystal'):
        rom, saved = crystal.with_name(f'{game}.gbc'), checkpoint.parents[2] / game / 'post_game' / 'start.state'
        if not rom.exists() or not saved.exists():
            continue
        run = HeadlessRun(rom, saved, seed=7, data_root=os.environ['GEN2_DATA_DIR'])
        try:
            now = run.read()
            mon = one_level_short(run.policy.data, now)
            if mon is None:
                continue
            key, level = key_of(now, mon), mon.level + 2
            run.edit_requests({'op': 'add', 'request': train(key, level=level, evolve=False)})
            end, stopped = run.frame + TRAINING_FRAMES, set()
            while run.policy.requests and run.frame < end:
                now = run.read()
                run.step(now)
                if run.policy.mode == 'Stop an evolution':
                    stopped.add(next(row.level for row in now.party if row.species == mon.species and row.dvs == mon.dvs))
            assert run.policy.requests.queue.ended[0].how == 'done'
            # It tried to evolve after each of the two levels.
            assert stopped == {level - 1, level}
            assert any(row.species == mon.species and row.dvs == mon.dvs and row.level == level for row in now.party)
        finally:
            run.stop()
        return
    pytest.skip('No post-game save holds a Pokémon one level short of its evolution')
