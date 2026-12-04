"""One answer to "did the run achieve something" for every watch (docs/design/achievement-credit.md, step 1).

Live supervision, the gate, the scenarios, quiet_unclimbed and the progress ledger each kept a copy.
These are section 5's tests 1, 4 and 5.
"""
from contextlib import closing
from types import SimpleNamespace

from pokesim import progress_events
from pokesim.invariants import Quiet
from pokesim.replay import rung
from pokesim.runtime.supervision import Supervisor
from pokesim.scenarios import Gen2Watch
from pokesim.stalls import FRAMES_PER_GAME_MINUTE as MINUTE
from pokesim.store import Store


def reading(level=60, experience=1000, flags=b'\x01', badges=0x00FF, map=1, in_battle=0, fainted=False):
    """A Gen II reading with one Pokémon in the party."""
    mon = SimpleNamespace(trainer_id=1, dvs=(1, 2, 3, 4), species=134, dex=134, level=level, experience=experience,
                          egg=False, friendship=0, nick='VAPOREON')
    return SimpleNamespace(valid=True, started=True, map=map, map_name='Route 1', x=5, y=5, owned=frozenset({134}),
                           badges=badges, hall_of_fame_count=3, event_flags=flags, party=(mon,), stored=(),
                           in_battle=in_battle, enemy_species=130, enemy_level=50, all_fainted=fainted)


def replay(**policy):
    """A replay run as Gen2Watch and the gate read it. Map 9 is in the League."""
    data = SimpleNamespace(species={134: {'name': 'Vaporeon'}}, events={}, maps=None)
    policy = SimpleNamespace(collection={}, demand={}, goal=None, **policy)
    return SimpleNamespace(generation=2, frame=0, data=data, policy=policy, waiting=lambda snapshot: False,
                           history={'maps': [1, 9], 'owned': [134], 'badges': 0x00FF, 'league': 3})


def test_a_flag_set_while_another_clears_is_credit(tmp_path):
    """Test 1: the number of flags set holds, so live, the gate and quiet_unclimbed gave no credit."""
    swap = reading(flags=b'\x02')
    supervisor, quiet, watch = Supervisor(), Quiet(2), Gen2Watch(replay())
    supervisor.progressed(reading(), 1, 3)
    quiet.durable(reading())
    watch.observe(reading())
    assert supervisor.progressed(swap, 1, 3)
    assert quiet.durable(swap)
    assert watch.observe(swap)[1]
    # Live writes the flag's net row as it credits it, under the running goal, scored by the flags ever set.
    with closing(Store(tmp_path)) as store:
        store.clock = lambda: 42
        store.goal_watch = progress_events.GoalWatch()
        store.goal_watch.observe(store, 'funds_will', 'UPKEEP')
        live = Supervisor(store)
        for flags in (b'\x01', b'\x02', b'\x01'):
            live.progressed(reading(flags=flags), 1, 3)
        found = store.db.execute("SELECT goal, tier, score FROM progress_events WHERE kind = 'event'").fetchall()
        assert [tuple(row) for row in found] == [('funds_will', 'UPKEEP', 2)]


def test_a_lost_room_fight_earns_the_gate_nothing(tmp_path, monkeypatch):
    """Test 4: live gives back what a lost boss attempt earned (Supervisor.watch_boss), and the gate kept it.

    The clock is read after each step, so a gate that never credits the gain, or never gives it back,
    fails here (docs/design/achievement-credit.md section 9)."""
    monkeypatch.setattr(rung, '_bundle', lambda *args, **fields: {'kind': 'gate'})
    run = replay(in_league=lambda snapshot: snapshot.map == 9, constant=lambda snapshot: 'LANCES_ROOM')
    gate = rung.GateWatch(tmp_path, None, 20, 1000)

    def look(minute, **fields):
        run.frame = minute * MINUTE
        return gate(run, reading(**fields))

    def window():
        return gate.watch.clock.frame // MINUTE

    assert not look(0)
    assert not look(5, map=9)
    assert not look(10, map=9, in_battle=2, experience=1500)
    # The gain in the room counts while the attempt runs.
    assert window() == 10 and gate.watch.clock.held is not None
    assert not look(12, map=9, in_battle=2, experience=1500, fainted=True)
    # The loss gives it back and starts the window again at the loss, without credit.
    assert window() == 12 and gate.watch.clock.held is None and not gate.watch.clock.earned
    assert not look(13, experience=1500)
    assert not look(31, experience=1500)
    assert look(32, experience=1500)


def test_every_watch_credits_the_same_readings(tmp_path):
    """Test 5: one sequence through live, the gate, quiet_unclimbed and the progress ledger."""
    best = dict(badges=0x01FF, flags=b'\x02')
    sequence = [
        reading(),                                        # 1 the first reading only sets the bests
        reading(badges=0x01FF),                           # 2 a badge
        reading(**best),                                  # 3 a flag set as another clears
        reading(**best, experience=1500),                 # 4 experience, which is activity
        reading(),                                        # 5 a reload back to the first reading
        reading(**best, experience=1500),                 # 6 back to the bests, not past them
        reading(**best, experience=1600),                 # 7 past the best experience
        reading(**best, experience=1700, level=61),       # 8 past the best level
        reading(),                                        # 9 a reload back again
        reading(**best, experience=1700, level=61),       # 10 the level again, not past it
    ]
    with closing(Store(tmp_path)) as store:
        clock = SimpleNamespace(frame=0)
        store.clock = lambda: clock.frame
        live, quiet, watch = Supervisor(store), Quiet(2), Gen2Watch(replay())
        credited, earned, durable, stretches = [], [], [], []
        for step, snapshot in enumerate(sequence, 1):
            clock.frame = step * MINUTE
            if live.progressed(snapshot, 1, 3):
                credited.append(step)
            if watch.observe(snapshot)[1]:
                earned.append(step)
            if quiet.durable(snapshot):
                durable.append(step)
            if step > 1 and live.ledger.since == clock.frame:
                stretches.append(step)
    assert credited == earned == [2, 3, 4, 7, 8]
    assert durable == stretches == [2, 3, 8]
