"""A finished Gold, Silver or Crystal run that hatches, catches a better copy or catches for a linked
adventure is not stalled, in the live stall check and in the replay quiet judge."""
from types import SimpleNamespace

import pytest

PIKACHU, VAPOREON = 25, 134
COMMON, FAIR, RARE = (1, 1, 1, 1, 1), (2, 2, 2, 2, 2), (3, 3, 3, 3, 3)
RARITY = {COMMON: 0.5, FAIR: 0.4, RARE: 0.05}


def rarity(mon):
    return RARITY.get(tuple(mon.dvs), 1.0)


def mon(species, dvs, trainer=1, egg=False, stat_exp=(0,) * 5):
    # Gold, Silver and Crystal store the Pokédex number as the species.
    return SimpleNamespace(species=species, dex=species, trainer_id=trainer, dvs=dvs, egg=egg, experience=1000,
                           level=50, nick='MON', friendship=0 if egg else 70, shiny=False, stat_exp=stat_exp)


def look(party=(), stored=(), **fields):
    values = dict(valid=True, started=True, party=tuple(party), stored=tuple(stored))
    return SimpleNamespace(**{**values, **fields})


TEAM = mon(VAPOREON, COMMON, trainer=7)


def collected(previous, snapshot, demand=None):
    from pokesim.stalls import collected
    return collected(previous, snapshot, rarity, demand or {})


def test_a_hatch_is_the_supervisors_own():
    # Achievements credits each egg's hatch once (runtime.achievement), and walking an egg is its count too.
    egg = mon(PIKACHU, FAIR, egg=True)
    hatched = mon(PIKACHU, FAIR)
    assert not collected(look([TEAM, egg]), look([TEAM, hatched]))
    assert not collected(look([TEAM, egg]), look([TEAM, egg]))


def test_a_better_copy_counts():
    held = look([TEAM], [mon(PIKACHU, COMMON)])
    assert collected(held, look([TEAM, mon(PIKACHU, RARE, trainer=2)], held.stored))


def test_other_catches_are_churn():
    held = look([TEAM], [mon(PIKACHU, COMMON)])
    # Rarer than the held copy, but not RARITY_STEP times rarer.
    assert not collected(held, look([TEAM, mon(PIKACHU, FAIR, trainer=2)], held.stored))
    # As rare as the held copy.
    assert not collected(held, look([TEAM, mon(PIKACHU, COMMON, trainer=2)], held.stored))
    # A first copy beats no copy, and a new Pokédex entry is Supervisor.progressed's count.
    assert not collected(held, look([TEAM, mon(1, RARE)], held.stored))
    # A received egg is not a catch.
    assert not collected(held, look([TEAM, mon(PIKACHU, RARE, egg=True)], held.stored))


def test_a_catch_for_a_linked_adventure_counts_until_each_has_a_copy():
    demand = {PIKACHU: 1}
    one = look([TEAM], [mon(PIKACHU, COMMON)])
    two = look([TEAM], [mon(PIKACHU, COMMON), mon(PIKACHU, COMMON, trainer=2)])
    three = look([TEAM], [*two.stored, mon(PIKACHU, COMMON, trainer=3)])
    assert collected(one, two, demand)
    assert not collected(two, three, demand)
    assert not collected(one, two)


NIDORINA, NIDOQUEEN = 30, 31
VETERAN = (30000, 30000, 30000, 30000, 30000)


def test_an_evolution_counts_once_for_a_linked_adventure_that_no_copy_could_travel_to():
    demand = {NIDOQUEEN: 1}
    # The team's own Nidoqueen is a veteran, which automatic trading keeps.
    kept = [mon(NIDOQUEEN, RARE, trainer=7, stat_exp=VETERAN)]
    spare = mon(NIDOQUEEN, FAIR, trainer=2)
    assert collected(look([TEAM, mon(NIDORINA, FAIR, trainer=2)], kept), look([TEAM, spare], kept), demand)
    # An evolution no linked adventure wants is churn.
    assert not collected(look([TEAM, mon(NIDORINA, FAIR, trainer=2)], kept), look([TEAM, spare], kept))


def test_a_repeat_evolution_or_a_veterans_gives_a_linked_adventure_nothing():
    demand = {NIDOQUEEN: 1}
    kept = [mon(NIDOQUEEN, RARE, trainer=7, stat_exp=VETERAN)]
    spare = mon(NIDOQUEEN, FAIR, trainer=2)
    # A second copy of a species that one copy could already travel as.
    for held in ([*kept, spare], kept):
        party = [TEAM] if spare in held else [TEAM, spare]
        assert not collected(look([*party, mon(NIDORINA, COMMON, trainer=3)], held),
                             look([*party, mon(NIDOQUEEN, COMMON, trainer=3)], held), demand)
    # A trained copy keeps its stat experience when it evolves, so it still stays.
    assert not collected(look([TEAM, mon(NIDORINA, FAIR, trainer=2, stat_exp=VETERAN)], kept),
                         look([TEAM, mon(NIDOQUEEN, FAIR, trainer=2, stat_exp=VETERAN)], kept), demand)


def test_a_pokemon_of_another_family_with_the_trainer_and_dvs_in_the_same_slot_did_not_evolve():
    from pokesim.stalls import evolved_for_peer
    demand = {NIDOQUEEN: 1}
    kept = [mon(NIDOQUEEN, RARE, trainer=7, stat_exp=VETERAN)]
    # One trainer's Pokémon of two families can share DVs (runtime.ledger.pokemon_key).
    before = look([TEAM, mon(PIKACHU, FAIR, trainer=2)], kept)
    assert not evolved_for_peer(before, look([TEAM, mon(NIDOQUEEN, FAIR, trainer=2)], kept), demand)
    assert evolved_for_peer(look([TEAM, mon(NIDORINA, FAIR, trainer=2)], kept),
                            look([TEAM, mon(NIDOQUEEN, FAIR, trainer=2)], kept), demand)


def test_a_box_read_twice_or_a_moved_pokemon_adds_nothing():
    rare = mon(PIKACHU, RARE)
    held = look([TEAM, rare], [mon(PIKACHU, COMMON)])
    assert not collected(held, look([TEAM, rare], [*held.stored, rare]))
    assert not collected(held, look([TEAM], [rare, *held.stored]))


def test_a_reload_or_an_unread_look_counts_nothing():
    egg, hatched = mon(PIKACHU, FAIR, egg=True), mon(PIKACHU, FAIR)
    assert not collected(None, look([TEAM, hatched]))
    assert not collected(look([TEAM, egg]), look([TEAM, hatched], valid=False))
    assert not collected(look([TEAM, egg], started=False), look([TEAM, hatched]))


def gen2_look(party, stored=()):
    return look(party, stored, badges=0xFFFF, event_flags=b'\x01', owned=frozenset({PIKACHU, VAPOREON}),
                map=1, map_name='Route 35', hall_of_fame_count=3)


def emulator(demand):
    from test_supervision import ladder
    restarts = []
    emu = SimpleNamespace(supervisor=ladder(3), play_clock=SimpleNamespace(frames=1000), history={'maps': [1]},
                          stall=SimpleNamespace(progress=lambda frame, now: restarts.append(now)), previous=None,
                          data=None, policy=SimpleNamespace(demand=demand))
    return emu, restarts


@pytest.mark.parametrize('caught, demand', [(mon(PIKACHU, RARE, trainer=2), {}),
                                            (mon(PIKACHU, COMMON, trainer=2), {PIKACHU: 1})])
def test_the_live_check_restarts_the_stall_clock_and_leaves_the_ladder(monkeypatch, caught, demand):
    from pokesim.gen2.emulator import Emulator
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, mon: rarity(mon))
    emu, restarts = emulator(demand)
    held = [mon(PIKACHU, COMMON)]
    # The catch goes to the PC, so the party's experience stays as it was.
    looks = [gen2_look([TEAM], held), gen2_look([TEAM], held), gen2_look([TEAM], [*held, caught]),
             gen2_look([TEAM], [*held, caught])]
    for now, snapshot in enumerate(looks):
        emu.supervisor.reloads = 3
        Emulator._note_progress(emu, snapshot, float(now))
        emu.previous = snapshot
        # The first look only sets the bests, and the catch leaves the ladder where it was.
        assert emu.supervisor.reloads == 3
    assert restarts == [2.0]


def test_a_copy_kept_for_any_improve_reason_restarts_the_stall_clock_once(tmp_path, monkeypatch):
    """The worth oracle also keeps a family member or a needed copy (pcvalue.IMPROVES), whose catch writes an
    improve row (progress_events.improved) that stalls.collected does not credit. The stall clock counts the row,
    as the old watchdog did, and leaves the ladder alone."""
    from pokesim import progress_events
    from pokesim.gen2.emulator import Emulator
    from pokesim.pcvalue import FAMILY, Worth
    from pokesim.store import Store
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, mon: rarity(mon))
    emu, restarts = emulator({})
    store = Store(tmp_path / 'store')
    store.clock = lambda: 600
    emu.goal_watch = store.goal_watch = progress_events.GoalWatch()
    held = [mon(PIKACHU, COMMON)]
    # As common as the held copy and asked for by no linked adventure, so only the improve row counts it.
    caught = mon(PIKACHU, COMMON, trainer=2)
    emu.goal_watch.expect(PIKACHU, caught.dvs, Worth(True, FAMILY))
    looks = [gen2_look([TEAM], held), gen2_look([TEAM], [*held, caught]), gen2_look([TEAM], [*held, caught])]
    try:
        for now, snapshot in enumerate(looks):
            if now == 1:
                with store.transaction() as db:
                    progress_events.improved(store, db, PIKACHU, caught.dvs)
            emu.supervisor.reloads = 3
            Emulator._note_progress(emu, snapshot, float(now))
            emu.previous = snapshot
            assert emu.supervisor.reloads == 3
    finally:
        store.close()
    assert restarts == [1.0]


def test_a_reload_before_the_first_reading_stands_until_the_first_achievement(monkeypatch):
    """A glitched reading of a new adventure climbs the ladder (gen2/emulator.py:922-923 calls _unstick, which
    climbs at 808-810) before any reading set the bests. The first valid reading is no achievement, so the rung
    stands, and the first new area starts the ladder again (docs/design/achievement-credit.md section 10)."""
    from test_supervision import never

    from pokesim.gen2.emulator import Emulator
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, mon: rarity(mon))
    emu, restarts = emulator({})
    emu.supervisor.reloads = 0
    emu.supervisor.climb('game state glitched', never)
    assert emu.supervisor.reloads == 1
    Emulator._note_progress(emu, gen2_look([TEAM]), 0.0)
    assert emu.supervisor.reloads == 1
    emu.history['maps'].append(2)
    Emulator._note_progress(emu, gen2_look([TEAM]), 1.0)
    assert emu.supervisor.reloads == 0
    assert restarts == [1.0]


def test_the_replay_judge_counts_a_hatch_a_better_copy_and_a_catch_for_a_linked_adventure(monkeypatch):
    from pokesim.scenarios import Gen2Watch
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, mon: rarity(mon))
    data = SimpleNamespace(species={PIKACHU: {'name': 'Pikachu'}, VAPOREON: {'name': 'Vaporeon'}})
    policy = SimpleNamespace(collection={}, demand={})
    run = SimpleNamespace(data=data, history={'maps': [1], 'owned': [PIKACHU, VAPOREON], 'badges': 0xFFFF,
                                              'league': 3}, policy=policy)
    watch = Gen2Watch(run)
    egg, hatched = mon(PIKACHU, FAIR, egg=True), mon(PIKACHU, FAIR)
    held = [mon(PIKACHU, COMMON)]
    assert watch.observe(gen2_look([TEAM, egg], held)) == ([], False)
    assert watch.observe(gen2_look([TEAM, hatched], held)) == ([], True)
    assert watch.observe(gen2_look([TEAM, hatched], held)) == ([], False)
    rare = mon(PIKACHU, RARE, trainer=2)
    assert watch.observe(gen2_look([TEAM, hatched, rare], held)) == ([], True)
    # A common copy no one asked for goes to the PC and counts nothing. In the party its experience would
    # be a new party high, which restarts the clock live too.
    churn = mon(PIKACHU, COMMON, trainer=3)
    assert watch.observe(gen2_look([TEAM, hatched, rare], [*held, churn])) == ([], False)
    policy.demand = {PIKACHU: 4}
    wanted = mon(PIKACHU, COMMON, trainer=4)
    assert watch.observe(gen2_look([TEAM, hatched, rare], [*held, churn, wanted])) == ([], True)


def test_the_replay_judge_names_a_level_up_by_the_pokemon_that_grew(monkeypatch):
    # One trainer's Pokémon of two families can share DVs (runtime.ledger.pokemon_key), as this
    # Vaporeon and Pikachu.
    from pokesim.scenarios import Gen2Watch
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, mon: rarity(mon))
    data = SimpleNamespace(species={PIKACHU: {'name': 'Pikachu'}, VAPOREON: {'name': 'Vaporeon'}})
    run = SimpleNamespace(data=data, history={'maps': [1], 'owned': [PIKACHU, VAPOREON], 'badges': 0xFFFF,
                                              'league': 3}, policy=SimpleNamespace(collection={}, demand={}))
    watch = Gen2Watch(run)

    def at(species, level, nick):
        return SimpleNamespace(**{**vars(mon(species, FAIR)), 'level': level, 'nick': nick,
                                  'experience': level ** 3})

    assert watch.observe(gen2_look([TEAM, at(VAPOREON, 60, 'VAPOR'), at(PIKACHU, 40, 'PIKA')])) == ([], False)
    # Nothing grew, so no level line.
    assert watch.observe(gen2_look([TEAM, at(VAPOREON, 60, 'VAPOR'), at(PIKACHU, 40, 'PIKA')])) == ([], False)
    gained, earned = watch.observe(gen2_look([TEAM, at(VAPOREON, 60, 'VAPOR'), at(PIKACHU, 41, 'PIKA')]))
    assert gained == [('level', 'PIKA grew to level 41')] and earned


def test_the_replay_judge_counts_each_egg_cycle_once(monkeypatch):
    from pokesim.scenarios import Gen2Watch
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, mon: rarity(mon))
    data = SimpleNamespace(species={PIKACHU: {'name': 'Pikachu'}, VAPOREON: {'name': 'Vaporeon'}})
    run = SimpleNamespace(data=data, history={'maps': [1], 'owned': [PIKACHU, VAPOREON], 'badges': 0xFFFF,
                                              'league': 3}, policy=SimpleNamespace(collection={}, demand={}))
    watch = Gen2Watch(run)
    held = [mon(PIKACHU, COMMON)]

    def walked(cycles):
        return gen2_look([TEAM, SimpleNamespace(**{**vars(mon(PIKACHU, FAIR, egg=True)), 'friendship': cycles})],
                         held)

    assert watch.observe(walked(20)) == ([], False)
    assert watch.observe(walked(20)) == ([], False)
    assert watch.observe(walked(19)) == ([], True)
    # A reload back to a fuller egg replays a cycle that already counted.
    watch.reset()
    assert watch.observe(walked(20)) == ([], False)
    assert watch.observe(walked(19)) == ([], False)
    assert watch.observe(walked(18)) == ([], True)


def live(demand, looks):
    """The times the live check restarted its stall clock, a None look being a load, which clears the look
    before (gen2/emulator.py)."""
    from pokesim.gen2.emulator import Emulator
    emu, restarts = emulator(demand)
    for now, snapshot in enumerate(looks):
        if snapshot is None:
            emu.previous = None
            continue
        Emulator._note_progress(emu, snapshot, float(now))
        emu.previous = snapshot
    return restarts


def judged(looks, demand=None, collection=None):
    """Whether the replay judge counted each look, a None look being a reload."""
    from pokesim.scenarios import Gen2Watch
    data = SimpleNamespace(species={PIKACHU: {'name': 'Pikachu'}, VAPOREON: {'name': 'Vaporeon'}})
    run = SimpleNamespace(data=data, history={'maps': [1], 'owned': [PIKACHU, VAPOREON], 'badges': 0xFFFF,
                                              'league': 3},
                          policy=SimpleNamespace(collection=collection or {}, demand=demand or {}))
    watch, found = Gen2Watch(run), []
    for snapshot in looks:
        if snapshot is None:
            watch.reset()
            continue
        found.append(watch.observe(snapshot)[1])
    return found


def test_a_hatch_replayed_after_a_load_counts_nothing(monkeypatch):
    """A load back to the egg and the same hatch again is no progress. Achievements credits each egg's hatch
    once (runtime.achievement), and the live check and the replay judge each counted it again."""
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, mon: rarity(mon))
    egg, hatched = gen2_look([TEAM, mon(PIKACHU, FAIR, egg=True)]), gen2_look([TEAM, mon(PIKACHU, FAIR)])
    assert live({}, [egg, hatched, None, egg, hatched]) == [1.0]
    assert judged([egg, hatched, None, egg, hatched]) == [False, True, False, False]


def test_a_catch_or_an_evolution_replayed_after_a_load_counts_nothing(monkeypatch):
    """Emulation is deterministic, so a load from before a better copy was caught can catch the very same
    Pokémon again. It counts once, as a badge won back after a load does. Another copy caught after the load
    is another Pokémon, so it counts, as a copy caught after one left for a linked adventure does."""
    monkeypatch.setattr('pokesim.gen2.postgame.tail', lambda data, mon: rarity(mon))
    held = [mon(PIKACHU, COMMON)]
    before = gen2_look([TEAM], held)
    caught = gen2_look([TEAM], [*held, mon(PIKACHU, RARE, trainer=2)])
    other = gen2_look([TEAM], [*held, mon(PIKACHU, RARE, trainer=3)])
    looks = [before, caught, None, before, caught, None, before, other]
    assert live({}, looks) == [1.0, 7.0]
    assert judged(looks) == [False, True, False, False, False, True]
    kept = [mon(NIDOQUEEN, RARE, trainer=7, stat_exp=VETERAN)]
    young = gen2_look([TEAM, mon(NIDORINA, FAIR, trainer=2)], kept)
    grown = gen2_look([TEAM, mon(NIDOQUEEN, FAIR, trainer=2)], kept)
    assert judged([young, grown, None, young, grown], {NIDOQUEEN: 1}) == [False, True, False, False]


def test_a_johto_marathon_checkpoint_replayed_after_a_reload_counts_nothing():
    # A reload restores the race the save held, so the run passes checkpoints it already passed, which the
    # progress ledger counts once (ledger._read_rows).
    from pokesim.scenarios import Gen2Watch
    race = {'kind': 'marathon', 'checkpoint': 1}
    data = SimpleNamespace(species={PIKACHU: {'name': 'Pikachu'}, VAPOREON: {'name': 'Vaporeon'}})
    run = SimpleNamespace(data=data, history={'maps': [1], 'owned': [PIKACHU, VAPOREON], 'badges': 0xFFFF, 'league': 3},
                          policy=SimpleNamespace(collection={'postgame': {'activity': race}}, demand={}))
    watch, earned = Gen2Watch(run), []
    for point in (1, 2, 3, None, 1, 2, 3, 4):
        if point is None:
            watch.reset()
            continue
        race['checkpoint'] = point
        earned.append(watch.observe(gen2_look([TEAM]))[1])
    assert earned == [False, True, True, False, False, False, True]
