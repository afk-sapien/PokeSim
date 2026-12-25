"""A pushed boulder or a Strength question is not a wall, and repeated reloads without progress are reported."""
from copy import copy
from types import SimpleNamespace

from pokesim.gen2.navigation import Navigator

ROOM = 1
OBJECTS = [dict(sprite='SPRITE_PERSON', event='EVENT_NONE', x=6, y=1),
           dict(sprite='SPRITE_BOULDER', event='EVENT_BOULDER', x=3, y=3)]


def data():
    permissions = [0] * 256
    maps = {ROOM: dict(constant='TEST_GYM', width=8, height=8, collision=[0] * 64, objects=OBJECTS,
                       connections=[], warps=[])}
    return SimpleNamespace(maps=maps, permissions=permissions, events={}, items={}, map_ids={'TEST_GYM': ROOM})


def look(x, y, frame, objects):
    return SimpleNamespace(map=ROOM, x=x, y=y, badges=0, party=[], objects=tuple(objects), frame=frame,
                           in_battle=False, event=lambda name: False)


def press_up_twice(boulder_after):
    """Walk up into the boulder twice, the way a Strength push looks from the outside."""
    nav = Navigator(data())
    nav.observe(look(3, 4, 0, [(2, 3, 3)]))
    nav.issued(look(3, 4, 0, [(2, 3, 3)]), 'up')
    nav.observe(look(3, 4, 40, [(2, 3, 3)]))
    nav.issued(look(3, 4, 40, [(2, 3, 3)]), 'up')
    nav.observe(look(3, 4, 80, boulder_after))
    nav.issued(look(3, 4, 80, boulder_after), 'up')
    nav.observe(look(3, 4, 120, boulder_after))
    return nav


def test_strength_question_does_not_block_the_boulder_tile():
    nav = Navigator(data())
    nav.observe(look(3, 4, 0, [(2, 3, 3)]))
    nav.issued(look(3, 4, 0, [(2, 3, 3)]), 'up')
    nav.observe(look(3, 4, 40, [(2, 3, 3)]))
    assert nav.blocked == {}


def test_a_push_leaves_the_stand_tile_walkable():
    # The player stays on (3, 4) and the boulder moves from (3, 3) to (3, 2), duplicated under index 255.
    nav = press_up_twice([(2, 3, 2), (255, 3, 2)])
    assert nav.blocked == {}
    assert nav.objects[ROOM] == {2: (3, 2)}
    path = nav.local(look(3, 4, 120, [(2, 3, 2)]), [(3, 3)])
    assert path == ['up']


def test_a_real_wall_is_still_remembered():
    nav = Navigator(data())
    nav.observe(look(1, 4, 0, [(2, 3, 3)]))
    nav.issued(look(1, 4, 0, [(2, 3, 3)]), 'left')
    nav.observe(look(1, 4, 40, [(2, 3, 3)]))
    assert (ROOM, 0, 4) in nav.blocked


def test_blocked_tile_is_cleared_when_its_boulder_moves():
    nav = Navigator(data())
    nav.observe(look(3, 5, 0, [(2, 3, 3)]))
    nav.blocked[(ROOM, 3, 3)] = 500
    nav.observe(look(3, 5, 10, [(2, 3, 2)]))
    assert (ROOM, 3, 3) not in nav.blocked


def emulator(streak, frame=1000):
    from pokesim.gen2.emulator import Emulator
    from test_supervision import ladder
    events = []
    emu = SimpleNamespace(supervisor=ladder(streak), play_clock=SimpleNamespace(frames=frame), history={'maps': []},
                          stall=SimpleNamespace(progress=lambda frame, now: None), previous=None, policy=None)
    emu._note_progress = lambda snapshot, now: Emulator._note_progress(emu, snapshot, now)
    return emu, events


def seen(badges=0, flags=b'\x00', owned=(), exp=0):
    return SimpleNamespace(badges=badges, event_flags=flags, owned=owned, party=[SimpleNamespace(experience=exp)])


def test_progress_must_beat_the_best_seen_to_end_a_run_of_reloads():
    emu, _ = emulator(3)
    emu._note_progress(seen(flags=b'\x07', exp=50), 0.0)
    assert emu.supervisor.reloads == 3  # the first reading only sets the bests
    emu._note_progress(seen(flags=b'\x03', exp=50), 1.0)  # an older save has less than the best
    assert emu.supervisor.reloads == 3
    emu._note_progress(seen(flags=b'\x0f', exp=50), 2.0)
    assert emu.supervisor.reloads == 0


def test_reloading_stops_after_the_cap():
    from pokesim.gen2 import emulator as module
    from pokesim.runtime.supervision import MAX_RELOADS, STALL_RELOADS
    from test_supervision import ladder
    reloaded = []
    emu = SimpleNamespace(supervisor=ladder(MAX_RELOADS), snapshot=None, play_clock=SimpleNamespace(frames=0),
                          store=SimpleNamespace(autosaves=lambda: reloaded.append(1) or []),
                          _reset_watch=lambda: reloaded.append('reset'))
    module.Emulator._unstick(emu, 0.0, 'stuck')
    assert reloaded == ['reset']
    assert STALL_RELOADS <= MAX_RELOADS


def test_training_a_new_trainee_counts_as_progress_after_a_swap():
    emu, _ = emulator(3)
    veteran = SimpleNamespace(trainer_id=1, dvs=(15, 15), species=184, experience=1_000_000)
    trainee = SimpleNamespace(trainer_id=1, dvs=(9, 9), species=168, experience=100_000)
    # Each reading holds rows of its own, as the game's do.
    party = lambda *mons: SimpleNamespace(badges=0, event_flags=b'\x00', owned=(), party=[copy(mon) for mon in mons])
    emu._note_progress(party(veteran), 0.0)
    emu.supervisor.reloads = 3
    emu._note_progress(party(trainee), 1.0)  # the veteran went to the PC, the party total fell
    assert emu.supervisor.reloads == 3
    trainee.experience = 120_000
    emu._note_progress(party(trainee), 2.0)
    assert emu.supervisor.reloads == 0
    emu.supervisor.reloads = 3
    trainee.experience = 110_000  # a reload back to an older save is not progress
    emu._note_progress(party(trainee), 3.0)
    assert emu.supervisor.reloads == 3


def test_walking_an_egg_to_hatching_counts_as_progress():
    # A level 100 party walking a box of stored eggs earns no experience and registers nothing new,
    # so the stall alert fired every few eggs. Each lost cycle and each hatching is progress once.
    emu, _ = emulator(3)
    veteran = SimpleNamespace(trainer_id=1, dvs=(15, 15), species=184, experience=1_000_000)
    egg = SimpleNamespace(trainer_id=1, dvs=(6, 14), species=215, experience=135, egg=True, friendship=12)
    party = lambda *mons: SimpleNamespace(badges=0, event_flags=b'\x00', owned=(), party=[copy(mon) for mon in mons])
    emu._note_progress(party(veteran, egg), 0.0)
    emu.supervisor.reloads = 3
    egg.friendship = 12
    emu._note_progress(party(veteran, egg), 1.0)  # still on the same cycle
    assert emu.supervisor.reloads == 3
    egg.friendship = 11
    emu._note_progress(party(veteran, egg), 2.0)
    assert emu.supervisor.reloads == 0
    emu.supervisor.reloads = 3
    egg.friendship = 12  # a reload back to a fuller egg replays steps that already counted
    emu._note_progress(party(veteran, egg), 3.0)
    egg.friendship = 11
    emu._note_progress(party(veteran, egg), 4.0)
    assert emu.supervisor.reloads == 3
    egg.friendship, egg.egg = 70, False  # hatched: the friendship byte is a hatchling's again
    emu._note_progress(party(veteran, egg), 5.0)
    assert emu.supervisor.reloads == 0
    emu.supervisor.reloads = 3
    emu._note_progress(party(veteran, egg), 6.0)
    assert emu.supervisor.reloads == 3
