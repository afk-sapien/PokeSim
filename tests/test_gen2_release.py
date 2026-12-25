"""Full Gen II storage frees a slot by releasing the lowest-value Pokémon, and waiting on the clock is not a stall."""
from types import SimpleNamespace

import pytest

from pokesim.gen2.release import BOX_CAPACITY, headroom, plan_partners, spares, target
from tests.game_data import gen2_game


def mon(species, *, box=0, position=0, dvs=(8, 8, 8, 8, 8), trainer_id=4321, **extra):
    fields = dict(species=species, egg=False, box=box, position=position, trainer_id=trainer_id, dvs=dvs, level=20,
                  held_item=0, experience=8000, stat_exp=(0,) * 5)
    fields.update(extra)
    return SimpleNamespace(**fields)


def even(value):
    """DVs whose HP, derived from the other four, is 0, so a higher ``value`` is always rarer."""
    return (0,) + (value,) * 4


def strong(species, position=0, **extra):
    """A perfect, trained Lv 100 copy that outscores any spare, so it is the best copy."""
    return mon(species, position=position, dvs=(15,) * 5, level=100, stat_exp=(30000,) * 5, **extra)


def snapshot(stored, party=(), *, active_box=0, boxes=None):
    return SimpleNamespace(party=tuple(party), stored=tuple(stored), active_box=active_box,
                           box_counts=boxes if boxes is not None else (BOX_CAPACITY,) * 14, event=lambda flag: False)


def test_headroom_counts_free_slots_in_every_box():
    assert headroom(snapshot((), boxes=(20, 18, 15))) == 7


def test_the_best_copy_stays_and_the_lowest_value_goes_first():
    best = mon(16, position=0, dvs=(15, 14, 14, 14, 14))
    weak = mon(16, position=1, dvs=(2, 2, 2, 2, 2))
    middle = mon(16, position=2, dvs=(9, 9, 9, 9, 9))
    pair = [mon(19, position=3, dvs=(9, 9, 9, 9, 9)), mon(19, position=4, dvs=(3, 3, 3, 3, 3))]
    single = mon(21, position=5)
    assert spares(snapshot([best, weak, middle, *pair, single])) == [weak, pair[1], middle]


def test_a_party_member_stays_and_a_boxed_upgrade_is_the_best_copy():
    boxed = mon(16, dvs=(0, 2, 2, 2, 2))
    assert spares(snapshot([boxed], party=[mon(16, box=None, position=None)])) == [boxed]
    assert spares(snapshot([boxed])) == []
    upgrade = mon(16, dvs=(0, 10, 10, 10, 8))
    party = mon(16, box=None, position=None, dvs=(0, 8, 8, 8, 8))
    spare = mon(16, position=1, dvs=(0, 2, 2, 2, 2))
    assert spares(snapshot([upgrade, spare], party=[party])) == [spare]


def test_copies_a_plan_needs_go_after_every_spare():
    copies = [mon(16, position=index, dvs=even(2 * index + 2)) for index in range(3)]
    other = [mon(19, position=3, dvs=even(4)), mon(19, position=4, dvs=even(8))]
    # Two linked adventures miss the species, so it keeps two copies and its spare is wanted in trade.
    assert spares(snapshot([*copies, *other]), demand={16: 2}) == [other[0], copies[0], copies[1]]


def test_breeding_stock_holds_a_role_for_two_copies_only():
    copies = [mon(16, position=index, dvs=even(2 * index + 2)) for index in range(6)]
    # The two best hold the role and stay, the best of them as the best copy, and the rest are spares.
    assert spares(snapshot(copies), keep={16}) == [copies[0], copies[1], copies[2], copies[3]]


def test_valuable_copies_go_last_and_eggs_keep_and_partners_stay():
    from pokesim.trade.preferences import identity
    best = strong(16)
    shiny = mon(16, position=1, dvs=(1, 10, 10, 10, 10))
    trained = mon(16, position=2, dvs=even(2), stat_exp=(30000,) * 5)
    egg = mon(16, position=3, egg=True)
    partner = mon(16, position=4, trainer_id=777, dvs=(5, 5, 5, 5, 5))
    locked = mon(16, position=5, trainer_id=888, dvs=(6, 6, 6, 6, 6))
    plain = mon(16, position=6, dvs=(4, 4, 4, 4, 4))
    collection = {'breeding': {'parents': [[777, [5, 5, 5, 5, 5]]]}}
    preferences = {identity({'trainer_id': 888, 'dvs': (6, 6, 6, 6, 6), 'dex': 16}): {'state': 'locked'}}
    order = spares(snapshot([best, shiny, trained, egg, partner, locked, plain]), preferences=preferences,
                   partners=plan_partners(collection))
    # The shiny is the best copy and the perfect one the rarest. The trained copy is no more trained
    # than the perfect one, so it goes, but its training puts it after the plain spare despite its DVs.
    assert order == [plain, trained]


def test_a_lookalike_of_a_partner_from_another_family_is_a_spare():
    # Trainer ID and DVs alone are not unique, so a partner the plan recorded with its species holds only
    # copies of that species' family. One recorded without it holds any, as older saves did.
    ditto, eevee = 132, 133
    twin = mon(eevee, position=1, trainer_id=777, dvs=(5, 5, 5, 5, 5))
    stored = snapshot([strong(eevee), twin])
    recorded = {'breeding': {'parents': [[777, [5, 5, 5, 5, 5]], [1, [1, 1, 1, 1, 1]]], 'species': [ditto, eevee]}}
    assert spares(stored, partners=plan_partners(recorded)) == [twin]
    older = {'breeding': {'parents': recorded['breeding']['parents']}}
    assert spares(stored, partners=plan_partners(older)) == []


def test_perfect_and_rare_dv_copies_go_after_plain_ones():
    perfect = [mon(16, position=index, dvs=(15, 15, 15, 15, 15)) for index in range(2)]
    rare = mon(16, position=2, dvs=(13, 15, 15, 14, 15))
    plain = mon(16, position=3, dvs=(4, 4, 4, 4, 4))
    assert spares(snapshot([*perfect, rare, plain])) == [plain, rare, perfect[1]]


def test_the_exp_share_holder_is_not_protected_because_its_item_comes_off_first():
    from pokesim.gen2.release import EXP_SHARE
    best = mon(16, position=0, dvs=(14, 14, 14, 14, 14))
    holder = mon(16, position=1, held_item=EXP_SHARE)
    assert spares(snapshot([best, holder])) == [holder]


def test_the_last_copy_and_party_members_are_never_offered():
    lone = mon(16, position=0)
    party = mon(19, box=None, position=None)
    assert spares(snapshot([lone], party=[party])) == []


@pytest.mark.parametrize('species', [144, 249])
def test_a_trained_lv_100_copy_stays_and_a_duplicate_legendary_still_goes(species):
    copies = [mon(species, position=index, dvs=even(2 * index + 2), level=50) for index in range(2)]
    # The most trained Pidgey, so its training keeps it beside the trained best copy.
    veteran = [strong(16, position=2), mon(16, position=3, level=100, stat_exp=(40000,) * 5)]
    assert spares(snapshot([*copies, *veteran])) == [copies[0]]


@pytest.mark.parametrize('landmark', [0x7E, 0x7F])
def test_a_crystal_gift_or_event_copy_goes_after_a_caught_one(landmark):
    best = strong(16)
    # The high byte holds the catch time and level, the low byte the OT gender bit and the landmark.
    marked = mon(16, position=1, caught=0x4A00 | 0x80 | landmark)
    caught = mon(16, position=2, caught=0x4A00 | 0x80 | 0x12)
    assert spares(snapshot([best, marked, caught])) == [caught, marked]


def test_a_crystal_gift_traded_to_gold_is_held_there_as_a_gift():
    # trade.worth.arrives_as_gift rates a Crystal gift offered to any Gen II PC as a gift. Gold and Silver
    # never write the caught word (bytes 29 and 30), so that holds only if the trade keeps the word and a
    # Gold box read hands it to release.gift.
    from pokecore.gen1_cable import CableError
    from pokecore.gen2.ram import _box
    from pokecore.timecapsule import TRADE_FRIENDSHIP
    from pokecore.trade import verify_gen2_received

    from pokesim.gen2.release import entries, gift
    from pokesim.pcvalue import held_origin
    from pokesim.trade.worth import arrives_as_gift
    sent = bytearray(48)
    sent[0], sent[6:8], sent[27], sent[31] = 16, (4321).to_bytes(2, 'big'), 120, 20
    sent[29:31] = (0x4A, 0x80 | 0x7E)
    names = {'nickname': b'\x80\x50' + bytes(9), 'trainer': b'\x81\x50' + bytes(9)}
    received = bytearray(sent)
    received[27] = TRADE_FRIENDSHIP
    verify_gen2_received({**names, 'struct': bytes(sent)}, {**names, 'struct': bytes(received)})
    cleared = bytearray(received)
    cleared[29:31] = (0, 0)
    with pytest.raises(CableError, match='caught data'):
        verify_gen2_received({**names, 'struct': bytes(sent)}, {**names, 'struct': bytes(cleared)})
    # Gold's PC box: the count, the species list, then 32-byte structs from byte 22.
    box = bytearray(1102)
    box[0], box[1], box[2] = 1, 16, 0xFF
    box[22:54] = received[:32]
    gold = SimpleNamespace(game='gold', text=lambda raw: '', moves={},
                           species={16: {'stats': (40, 45, 40, 56, 35, 35)}})
    _, (held,) = _box(bytes(box), 0, gold)
    assert gift(held)
    [row] = entries(SimpleNamespace(party=(), stored=(held,)), {16: 'Pidgey'})
    assert row.origin == held_origin(16, gift=True)
    assert arrives_as_gift({'dex': 16, 'caught': {'location': 'Gift'}}, {'version': 'gold'})


@pytest.mark.parametrize('game', ['gold', 'crystal'])
def test_a_wild_copy_is_rated_as_the_catch_it_becomes(monkeypatch, game):
    # Crystal's caught data marks a gift (release.gift), while a catch or a hatch carries its map. The battle
    # rated each wild Crystal copy as a gift, 80 points up, so it ranked above the best held copy and had to
    # be twice as rare as it. Once caught it ranks by its DVs and replaces the commoner copy for trade, so
    # the battle ran from a copy the PC would keep. Gold and Silver keep no caught data.
    from pokesim.gen2.release import keeps_another, release_rated
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = SimpleNamespace(data=SimpleNamespace(species={147: {'name': 'Dratini'}}, game=game),
                             demand={147: 1}, collection={}, trade_preferences=lambda: {})
    # The best held copy is rarer than the wild one, by less than a gift's points, and the copy for trade commoner.
    best, trade, wild = mon(147, dvs=(8, 9, 8, 8, 8)), mon(147, position=1, dvs=even(2)), (3, 8, 8, 9, 9)

    def view(*stored):
        held = snapshot(stored, boxes=(10,) * 14)
        return SimpleNamespace(**vars(held), owned=frozenset({147}), hall_of_fame_count=1)

    assert keeps_another(policy, view(best, trade), 147, dvs=wild)
    # Caught, with the landmark its catch writes, it is kept for trade and the commoner copy may go.
    caught = mon(147, position=2, dvs=wild, caught=0x4A00 | 0x12)
    assert [row.status for row in release_rated(policy, view(best, trade, caught))] == ['floor', 'spare', 'kept']


def test_a_pokemon_from_an_unlinked_trainer_goes_after_the_players_own():
    from pokesim.trade.partners import owners
    best = strong(16)
    own = mon(16, position=1, dvs=even(6), trainer_id=4321)
    partner = mon(16, position=2, dvs=even(8), trainer_id=13132)
    foreign = mon(16, position=3, dvs=even(4), trainer_id=20897)
    view = snapshot([best, own, partner, foreign])
    assert spares(view, owners=owners(4321, frozenset({13132}))) == [own, partner, foreign]
    assert spares(view, owners=owners(4321, frozenset())) == [own, foreign, partner]
    # Without a known player id nothing is judged by its trainer.
    assert owners(None, frozenset({13132})) is None
    assert spares(view, owners=None) == [foreign, own, partner]


def test_a_league_reward_scores_as_a_catch_not_a_trade():
    from pokesim.rewards import mark
    from pokesim.trade.partners import owners
    best = strong(155)
    reward = mon(155, position=1, dvs=(3, 3, 3, 3, 3), trainer_id=999)
    traded = mon(155, position=2, dvs=(2, 2, 2, 2, 2), trainer_id=998)
    marks = frozenset({mark(999, reward.dvs)})
    assert spares(snapshot([best, reward, traded]), owners=owners(4321, frozenset()), rewards=marks) == [reward, traded]


def test_an_owner_request_goes_first_but_never_takes_a_last_copy_unless_named():
    from pokesim.pcvalue import LAST_COPY
    from pokesim.trade.preferences import identity
    best = mon(16, position=0, dvs=(14, 14, 14, 14, 14))
    weak = mon(16, position=1, dvs=(2, 2, 2, 2, 2))
    lone = mon(19, position=2)
    key = lambda row: identity({'trainer_id': row.trainer_id, 'dvs': row.dvs, 'dex': row.species})  # noqa: E731
    view = snapshot([best, weak, lone])
    assert spares(view, requested={key(best): 'release'}) == [best, weak]
    assert spares(view, requested={key(lone): 'release'}) == [weak]
    assert spares(view, requested={key(lone): LAST_COPY}) == [lone, weak]


def test_each_unown_letter_keeps_its_own_copy():
    # Letters come from the attack, defense, speed and special DVs.
    a = mon(201, position=0, dvs=(5, 0, 0, 0, 0))
    a_again = mon(201, position=1, dvs=(0, 0, 0, 0, 0))
    other = mon(201, position=2, dvs=(5, 15, 15, 15, 15))
    assert spares(snapshot([a, a_again, other])) == [a_again]


def test_target_skips_refused_slots():
    copies = [mon(16, position=index, dvs=(index + 1,) * 5) for index in range(3)]
    assert target(snapshot(copies), allowed=lambda found: found.position != 0) is copies[1]


def test_release_task_ends_when_someone_else_sits_in_the_slot():
    from pokesim.gen2.menus import Release
    spare = mon(16, box=2, position=4, dvs=(3, 3, 3, 3, 3))
    task = Release(2, 4, [16, 4321, [3, 3, 3, 3, 3]])
    assert not task.finished(snapshot([spare], active_box=2))
    assert task.finished(snapshot([spare], active_box=1))
    assert task.finished(snapshot([mon(19, box=2, position=4)], active_box=2))


def test_held_counts_follow_a_new_snapshot():
    from pokesim.gen2.collection import held_counts
    policy = SimpleNamespace()
    first = snapshot([mon(16), mon(16), mon(19, egg=True)])
    assert held_counts(policy, first)[16] == 2 and held_counts(policy, first)[19] == 0
    second = snapshot([mon(16)])
    assert held_counts(policy, second)[16] == 1


def guard_emulator(idle):
    from pokesim.gen2.emulator import Emulator
    reloads, recoveries = [], []
    policy = SimpleNamespace(recoveries=0, take_failure=lambda: None, idle=lambda snapshot: idle,
                             waiting=lambda snapshot: idle, recover=lambda level: recoveries.append(level))
    emu = SimpleNamespace(paused=False, manual_mode=False, preparation=None, store=SimpleNamespace(read=lambda key: None),
                          snapshot=SimpleNamespace(valid=True, started=True), frame=10 ** 6, last_reload_frame=0,
                          policy=policy, failure_streak=0, invalid_frame=None, battle_frame=None, stuck_frame=0,
                          screen_frame=0, progress_frame=0, stall=SimpleNamespace(frame=5), waiting=False,
                          play_clock=SimpleNamespace(exempt=0), progress_exempt=0)
    emu._unstick = lambda since, why: reloads.append((since, why))
    emu._check_stall = lambda: None
    Emulator._check_guards(emu)
    return emu, reloads, recoveries


def test_waiting_for_the_cartridge_clock_is_not_stuck():
    emu, reloads, recoveries = guard_emulator(idle=True)
    assert not reloads and not recoveries and emu.waiting
    assert emu.stuck_frame == emu.progress_frame == emu.screen_frame == emu.frame and emu.stall.frame is None


def test_a_stuck_reload_counts_from_the_game_frame_it_began():
    emu, reloads, _ = guard_emulator(idle=False)
    assert reloads == [(0, 'stuck')] and not emu.waiting


def test_reload_target_uses_the_saved_game_frame_not_file_times(tmp_path):
    from pokesim.gen2.emulator import SCREEN_FRAMES, reload_target
    saves = [tmp_path / f'auto-{index}.state' for index in range(3)]
    manifests = list(zip(saves, [{'frame': 1000}, {'frame': 50000}, {'frame': 90000}]))
    assert reload_target(manifests, 90000 + SCREEN_FRAMES) is saves[1]
    assert reload_target(manifests, 50000) is saves[0]
    assert reload_target(manifests, 10) is saves[0]
    assert reload_target([], 10) is None


def test_exhausted_reloads_are_reported_once(caplog):
    from pokesim.gen2.emulator import Emulator
    from pokesim.runtime.supervision import MAX_RELOADS
    from test_supervision import ladder
    emu = SimpleNamespace(supervisor=ladder(MAX_RELOADS), snapshot=None, _reset_watch=lambda: None,
                          play_clock=SimpleNamespace(frames=0))
    with caplog.at_level('ERROR', logger='pokesim.gen2'):
        for _ in range(3):
            Emulator._unstick(emu, 0, 'stuck')
    assert sum('reloads did not help' in record.getMessage() for record in caplog.records) == 1


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_policy_is_idle_only_on_the_waiting_tile(version):
    from pokesim.gen2.policy import Goal, Policy
    data = gen2_game(version)
    policy = Policy(data, seed=1, starter='cyndaquil')
    here = SimpleNamespace(map=data.map_ids['ROUTE_29'], x=12, y=8, in_battle=0)
    policy.goal = Goal('collection_idle', 'Waiting for Tuesday', 'ROUTE_29', 12, 8)
    assert policy.idle(here)
    assert not policy.idle(SimpleNamespace(map=here.map, x=11, y=8, in_battle=0))
    assert not policy.idle(SimpleNamespace(map=here.map, x=12, y=8, in_battle=1))
    policy.goal = Goal('collection_hunt', 'Hunting', 'ROUTE_29', 12, 8)
    assert not policy.idle(here)


def test_a_return_the_pc_would_release_is_not_kept(monkeypatch):
    from pokesim.gen2.release import keeps_another
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = SimpleNamespace(data=SimpleNamespace(species={185: {'name': 'Sudowoodo'}}, game='gold'), demand={},
                             collection={}, trade_preferences=lambda: {})
    # Gold received the returning Sudowoodo while it held one, and released it 11 seconds later.
    assert not keeps_another(policy, snapshot([mon(185, dvs=(3,) * 5)]), 185)
    assert keeps_another(policy, snapshot([mon(16)]), 185)
    # A plan that needs two copies keeps the second while the boxes have room. With them full, the
    # visit it brings would release a copy again, since nothing else may go.
    policy.demand = {185: 2}
    assert keeps_another(policy, snapshot([mon(185, dvs=(3,) * 5)], boxes=(10,) * 14), 185)
    assert not keeps_another(policy, snapshot([mon(185, dvs=(3,) * 5)]), 185)


def test_a_copy_for_trade_is_hunted_only_while_no_rated_copy_would_go_for_it(monkeypatch):
    from pokesim.gen2.collection import hunt_wanted, wanted
    from pokesim.gen2.release import keeps_another, keeps_worst_copy
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    names = {16: 'Pidgey', 19: 'Rattata', 79: 'Slowpoke'}
    policy = SimpleNamespace(data=SimpleNamespace(species={dex: {'name': name} for dex, name in names.items()},
                                                  game='crystal'),
                             demand={16: 1, 79: 1}, collection={}, trade_preferences=lambda: {})
    pidgeys = [mon(16, position=0), mon(16, position=1)]
    rattatas = [mon(19, position=2 + index) for index in range(12)]

    def view(stored, boxes=None, hall_of_fame_count=1):
        held = snapshot([mon(79, position=19), *stored], boxes=boxes)
        return SimpleNamespace(**vars(held), owned=frozenset(names), hall_of_fame_count=hall_of_fame_count)

    # A linked adventure misses Pidgey and Slowpoke, so the second Pidgey is kept for trade. With the
    # boxes full, the visit a catch brings frees eleven slots, and with one spare it takes that Pidgey
    # too, whose own hunt would open next. So the second Slowpoke is not hunted, though still wanted.
    full = view([*pidgeys, *rattatas[:2]])
    assert not keeps_worst_copy(policy, full, 79)
    hunted = hunt_wanted(policy, full)
    assert wanted(policy, full, 79) and not hunted(79)
    # A missing entry is hunted all the same.
    assert hunted(80)
    # With eleven rated spares to go first, the battle would run from a Slowpoke commoner than them,
    # since the visit would release a copy rarer than it (pcvalue.pushes_out). So the hunt waits too.
    spares_first = view([*pidgeys, *rattatas])
    assert not keeps_another(policy, spares_first, 79, dvs=(0,) * 5)
    assert not keeps_worst_copy(policy, spares_first, 79) and not hunt_wanted(policy, spares_first)(79)
    # Spares with no DVs to rate never push out a rarer copy, and room left in the boxes needs no visit.
    unrated = view([*pidgeys, *(mon(19, position=2 + index, dvs=()) for index in range(12))])
    assert keeps_worst_copy(policy, unrated, 79) and hunt_wanted(policy, unrated)(79)
    roomy = view([*pidgeys, *rattatas[:2]], boxes=(10,) * 14)
    assert keeps_worst_copy(policy, roomy, 79) and hunt_wanted(policy, roomy)(79)
    # Before the Hall of Fame the battle takes a copy for trade only when it is rarer than the held one
    # (pcvalue.STORY_FIRST), so the hunt waits.
    story = view([*pidgeys, *rattatas[:2]], boxes=(10,) * 14, hall_of_fame_count=0)
    assert not keeps_another(policy, story, 79, dvs=(8,) * 5)
    assert not keeps_worst_copy(policy, story, 79) and not hunt_wanted(policy, story)(79)


def test_a_hunt_scan_works_out_the_pc_once_for_every_species_it_asks(monkeypatch):
    from pokesim.gen2 import collection, release
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    names = {16: 'Pidgey', 19: 'Rattata', 21: 'Spearow', 79: 'Slowpoke'}
    policy = SimpleNamespace(data=SimpleNamespace(species={dex: {'name': name} for dex, name in names.items()},
                                                  game='crystal'),
                             demand={16: 1, 79: 1}, collection={'prerequisites': [21]}, trade_preferences=lambda: {})
    stored = snapshot([mon(79, position=19), mon(16, position=0), mon(19, position=1), mon(19, position=2)])
    view = SimpleNamespace(**vars(stored), owned=frozenset(names), hall_of_fame_count=1)
    built, hunt_pc, asked, catch_worth = [], release._hunt_pc, [], release.catch_worth
    monkeypatch.setattr(release, '_hunt_pc', lambda *args: built.append(args) or hunt_pc(*args))
    monkeypatch.setattr(release, 'catch_worth', lambda *args, **kwargs: asked.append(args[2]) or catch_worth(*args, **kwargs))
    # The peer's Pidgey and Slowpoke ask the worst copy and the prerequisite Spearow the floor's share,
    # all on the PC inputs worked out at the first ask.
    hunted = collection.hunt_wanted(policy, view)
    answers = [hunted(species) for species in (16, 79, 21, 19)]
    assert sorted(asked) == [16, 21, 79] and len(built) == 1
    # A lone caller works them out for its own ask, and gets the same answers.
    alone = [release.keeps_worst_copy(policy, view, 16), release.keeps_worst_copy(policy, view, 79),
             not collection.hunt_refused(policy, view, 21), False]
    assert answers == alone and len(built) == 4


def test_a_hunt_scan_adds_each_copy_to_the_rating_it_holds(monkeypatch):
    from pokesim.gen2 import release
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    names = {16: 'Pidgey', 19: 'Rattata', 79: 'Slowpoke'}
    policy = SimpleNamespace(data=SimpleNamespace(species={dex: {'name': name} for dex, name in names.items()},
                                                  game='crystal'),
                             demand={16: 1, 79: 1}, collection={}, trade_preferences=lambda: {})
    stored = snapshot([mon(79, position=19), mon(16, position=0), mon(19, position=1), mon(19, position=2)])
    view = SimpleNamespace(**vars(stored), owned=frozenset(names), hall_of_fame_count=1)
    asked = []
    policy.pc_rated = lambda snapshot, extra=(): asked.append(extra) or release.release_rated(policy, snapshot, extra=extra)
    keeps = release.hunt_keeps(policy, view)
    answers = [keeps(species) for species in names]
    # Asking for each copy's rating built the whole rating key again.
    assert asked and not any(asked)
    assert answers == [release.catch_worth(policy, view, species, dvs=(0,) * 5).keep for species in names]


def test_a_peer_hunt_opens_only_while_its_battle_keeps_the_worst_copy_it_may_meet(monkeypatch):
    # With six in the party and one free box slot, the visit reserve needs no PC visit, so a room test
    # opened the hunt. The battle's catch rule keeps only an upgrade in the last slot (pcvalue.reserve_allows),
    # so it ran from every copy no rarer than the held one. The hunt asks the battle's own rule instead,
    # with the worst copy it may meet.
    from pokesim.gen2.collection import hunt_wanted
    from pokesim.gen2.release import keeps_another
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    names = {19: 'Rattata', 79: 'Slowpoke'}
    policy = SimpleNamespace(data=SimpleNamespace(species={dex: {'name': name} for dex, name in names.items()},
                                                  items={'EXP_SHARE': 57}, game='gold'),
                             demand={79: 1}, collection={}, trade_preferences=lambda: {})
    party = tuple(mon(19, box=None, position=index, moves=(33,)) for index in range(6))

    def view(boxes):
        held = snapshot([mon(79, position=19)], party, boxes=boxes)
        return SimpleNamespace(**vars(held), owned=frozenset(names), hall_of_fame_count=1)

    last_slot = view((20,) * 13 + (19,))
    assert not keeps_another(policy, last_slot, 79, dvs=(0,) * 5)
    assert not hunt_wanted(policy, last_slot)(79)
    roomy = view((10,) * 14)
    assert keeps_another(policy, roomy, 79, dvs=(0,) * 5) and hunt_wanted(policy, roomy)(79)


def test_a_battle_keeps_every_copy_its_hunt_opened_for(monkeypatch):
    # A Crystal hunt fished the Dark Cave for a second Dratini, which a linked adventure lacked, and its
    # battle ran from each Dratini that ranked above the one held without being twice as rare: ranked
    # first, it had to beat the held copy ("Not rare enough"). The Super Rod was cast 65 times in an hour.
    # While the PC holds fewer copies than it needs, a copy is kept whatever its rank, so the hunt opens
    # (collection.peer_wanted) only while its battle keeps what it meets (release.keeps_another).
    from pokesim.gen2.collection import hunt_wanted
    from pokesim.gen2.release import keeps_another
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = SimpleNamespace(data=SimpleNamespace(species={147: {'name': 'Dratini'}}, game='gold'),
                             demand={147: 1}, collection={}, trade_preferences=lambda: {})
    # Rarer than the held copy of 8s, but not twice as rare, and commoner than it.
    better, worse = (3, 8, 8, 9, 9), even(2)

    def view(*stored):
        held = snapshot(stored, boxes=(10,) * 14)
        return SimpleNamespace(**vars(held), owned=frozenset({147}), hall_of_fame_count=1)

    one = view(mon(147))
    assert hunt_wanted(policy, one)(147)
    assert keeps_another(policy, one, 147, dvs=better) and keeps_another(policy, one, 147, dvs=worse)
    # With the copy for trade held, the hunt closes, and a copy must be twice as rare as the best held.
    two = view(mon(147), mon(147, position=1, dvs=worse))
    assert not hunt_wanted(policy, two)(147)
    assert not keeps_another(policy, two, 147, dvs=better)
    # A Dratini for each later stage the Pokédex lacks is kept too (pcvalue.family_need), and the hunt
    # counts them with the same function (pcvalue.copies_needed), so it stays open with two held.
    names = {147: ('Dratini', 148), 148: ('Dragonair', 149), 149: ('Dragonite', None)}
    family = SimpleNamespace(data=SimpleNamespace(game='gold', species={
        dex: {'name': name, 'evolutions': [{'species': later}] if later else []} for dex, (name, later) in names.items()}),
        demand={147: 1}, collection={}, trade_preferences=lambda: {})
    assert hunt_wanted(family, two)(147)
    assert keeps_another(family, two, 147, dvs=better) and keeps_another(family, two, 147, dvs=worse)


SPREAD = [even(3), even(6), even(9), even(11), even(13)]
# A Pidgey the adventure's own plan needs, with no copy held, and the PC each case leaves it. Every box
# is full but the roomy one's, and the battle keeps a wild Pidgey only as rare as the case allows. Counted
# over all 65,536 rolls, the rare spares leave 132 kept (0.2%, as a PC like the Crystal hunt's does), the
# last slot none, the plain spares 59,109 (90%) and the roomy boxes every one.
PREREQUISITE_CASES = {
    'rare spares': (False, lambda: snapshot([mon(19, position=i, dvs=SPREAD[i % 5]) for i in range(12)])),
    'last slot': (False, lambda: snapshot([mon(19)], [mon(19, box=None, position=i, moves=(33,)) for i in range(6)],
                                          boxes=(20,) * 13 + (19,))),
    'plain spares': (True, lambda: snapshot([mon(19, position=i, dvs=even(6)) for i in range(12)])),
    'roomy': (True, lambda: snapshot([mon(19, position=i, dvs=SPREAD[i % 5]) for i in range(12)], boxes=(10,) * 14)),
}


def prerequisite_hunt(case):
    """A Pokédex hunt policy whose plan needs Pidgey and holds none, with the PC the case leaves."""
    names = {16: 'Pidgey', 19: 'Rattata'}
    rows = [{'species': 16, 'time': 'any', 'map': 1, 'method': 'grass', 'chance': 30}]
    policy = SimpleNamespace(data=SimpleNamespace(species={dex: {'name': name} for dex, name in names.items()},
                                                  game='crystal', encounters=rows),
                             demand={}, collection={'prerequisites': [16]}, trade_preferences=lambda: {},
                             monitor_tables={}, clock=500_000, decisions=0, no_room=lambda snapshot: False)
    hunted, held = PREREQUISITE_CASES[case]
    view = SimpleNamespace(**vars(held()), owned=frozenset(names), hall_of_fame_count=1, items=(),
                           pockets={'balls': ((5, 10),)})
    return policy, view, hunted


@pytest.mark.parametrize('case', list(PREREQUISITE_CASES))
def test_a_prerequisite_hunt_is_refused_while_its_battle_keeps_under_one_copy_in_a_hundred(monkeypatch, case):
    # A Crystal hunt for a copy its plan needed went back each decision to a battle that refused every copy
    # it met, since a catch would push out a rarer copy. The hunt never asked the battle's rule. Whether a
    # hunt is opened, its price, its block and its drop now read one test, the battle's own rule asked
    # for the commonest of the rarest 1% of copies.
    from pokesim.gen2 import collection
    from pokesim.gen2.release import keeps_another
    from pokesim.planning import decide, values
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    monkeypatch.setattr('pokesim.gen2.ledger.no_ball', lambda policy, snapshot, species: False)
    monkeypatch.setattr('pokesim.gen2.ledger.spare_throw', lambda data, snapshot, species: True)
    policy, view, hunted = prerequisite_hunt(case)
    # The last slot refuses whatever the roll, and the other cases keep a perfect copy.
    assert keeps_another(policy, view, 16, dvs=(15,) * 5) is (case != 'last slot')
    assert collection.hunt_refused(policy, view, 16) is not hunted
    assert collection.hunt_wanted(policy, view)(16) is hunted
    policy.collection['target'] = {'species': 16, 'time': 'any', 'map': 1, 'method': 'grass', 'chance': 30}
    # A refused hunt is priced at the largest share on the ladder its battle keeps (hunt_share). Neither
    # refusing PC keeps one copy in 200, so the hunt is worth nothing.
    assert collection.hunt_price(policy, view)[1] == (values.NEW_ENTRY if hunted else 0.0)
    blocked = collection.hunt_blocked(policy, view)
    assert blocked is None if hunted else blocked.kind == decide.NOT_NOW
    # A missing entry is kept by its own rule whatever the PC holds.
    assert not collection.hunt_refused(policy, SimpleNamespace(**{**vars(view), 'owned': frozenset({19})}), 16)


@pytest.mark.parametrize('kept_up_to', [0.1, 0.02, 0.005, 0])
def test_a_repeat_hunt_is_priced_at_the_largest_share_of_copies_its_battle_keeps(monkeypatch, kept_up_to):
    # The battle keeps every copy at least as rare as one bar, so the largest share on the ladder it keeps
    # is a lower bound on the chance a met copy is kept. A Pidgey turns up once in 250 decisions and the
    # hunt stands down after three times that, so it meets three, and none is held, so the best tail is 1.
    from pokesim.gen2 import collection
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    monkeypatch.setattr('pokesim.gen2.ledger.no_ball', lambda policy, snapshot, species: False)
    monkeypatch.setattr('pokesim.gen2.ledger.spare_throw', lambda data, snapshot, species: True)
    monkeypatch.setattr('pokesim.gen2.release.keeps_share',
                        lambda policy, snapshot, dex, share=0.01: share <= kept_up_to)
    policy, view, _ = prerequisite_hunt('roomy')
    policy.collection['prerequisites'] = []
    policy.collection['target'] = {'species': 16, 'time': 'any', 'map': 1, 'method': 'grass', 'chance': 30}
    chance = kept_up_to
    assert collection.hunt_price(policy, view)[1] == pytest.approx(0.5 * (1 - chance / 2) * (1 - (1 - chance) ** 3))
    assert policy.collection['target']['hunt_chance'] == chance
    # Under release.REFUSED_BELOW the floor still blocks the hunt.
    assert (collection.hunt_blocked(policy, view) is None) is (chance >= 0.01)


@pytest.mark.parametrize('case', list(PREREQUISITE_CASES))
def test_a_refused_hunt_target_is_dropped_and_stood_down(monkeypatch, case):
    from pokesim.gen2 import collection
    from pokesim.gen2.standdown import hunt_key, standing_down
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    monkeypatch.setattr(collection, 'hunt', lambda policy, snapshot, Goal: 'walk')
    policy, view, hunted = prerequisite_hunt(case)
    target = {'species': 16, 'time': 'any', 'map': 1, 'method': 'grass', 'chance': 30, 'started': 0}
    policy.collection['target'] = dict(target)
    assert collection.pokedex_hunt(policy, view, None, 'day') == ('walk' if hunted else None)
    assert policy.collection['target'] == (target if hunted else None)
    assert standing_down(policy, hunt_key(16)) is not hunted
    # The next decision does not open it again.
    assert collection.pokedex_hunt(policy, view, None, 'day') == ('walk' if hunted else None)
    assert policy.collection['target'] == (target if hunted else None)


def test_a_refused_hunt_starts_once_for_each_pc_change_that_lets_its_catch_pass(monkeypatch):
    # The refusal is a function of the PC inputs the battle's rule reads, so its stand-down is forgotten
    # once they change. Inputs that keep changing must not start and drop the hunt at every decision: it
    # starts once for each change that lets its catch pass, never for a change that leaves it refused,
    # and a change between two passing PCs does not drop the hunt it runs.
    from pokesim.gen2 import collection
    from pokesim.gen2.standdown import hunt_key, standing_down
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    monkeypatch.setattr(collection, 'hunt', lambda policy, snapshot, Goal: 'walk')
    monkeypatch.setattr(collection, 'usable', lambda policy, snapshot, row, items: True)
    monkeypatch.setattr(collection, 'deferred', lambda policy, snapshot, species: False)
    monkeypatch.setattr(collection, 'encounter_points', lambda policy, snapshot, mid, method, rare=False: [(5, 5, 0)])
    policy = prerequisite_hunt('rare spares')[0]
    policy.nav = SimpleNamespace(walk=lambda snapshot, mid: [], regions=SimpleNamespace(route=lambda *args, **kwargs: []))
    views = {case: prerequisite_hunt(case)[1:] for case in PREREQUISITE_CASES}
    policy.collection['target'] = {'species': 16, 'time': 'any', 'map': 1, 'method': 'grass', 'chance': 30, 'started': 0}
    order = (['rare spares', 'rare spares'] + ['last slot', 'rare spares'] * 3 + ['roomy', 'plain spares'] * 2
             + ['rare spares', 'roomy'] * 3 + ['last slot', 'last slot', 'plain spares'])
    starts, drops = 0, 0
    for decision, case in enumerate(order):
        view, hunted = views[case]
        policy.decisions, policy.clock = decision, 500_000 + 1000 * decision
        before = policy.collection.get('target')
        assert collection.pokedex_hunt(policy, view, None, 'day') == ('walk' if hunted else None)
        after = policy.collection.get('target')
        starts += before is None and after is not None
        drops += before is not None and after is None
        assert (after is not None) is hunted
        if decision and case == order[decision - 1] and not hunted:
            # Refused again on the same PC: the stand-down holds.
            assert standing_down(policy, hunt_key(16))
    passes = [decision for decision, case in enumerate(order)
              if views[case][1] and (decision == 0 or not views[order[decision - 1]][1])]
    assert (starts, drops) == (len(passes), len(passes))


def test_a_pc_change_that_leaves_a_hunt_refused_keeps_its_stand_down(monkeypatch):
    # A decision that picks another goal keeps the refused hunt's stand-down and not its dropped target. In
    # a Gold soak each level the trainee gained changed the PC, which lifted the stand-down. The old target
    # was refused again in the same decision, so one hunt stood down nine times in an hour.
    from pokesim.gen2 import collection
    from pokesim.gen2.standdown import hunt_key, monitor, standing_down
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = prerequisite_hunt('rare spares')[0]
    target = {'species': 16, 'time': 'any', 'map': 1, 'method': 'grass', 'chance': 30, 'started': 0}
    first = policy.clock
    for decision, case in enumerate(['rare spares', 'last slot'] * 4):
        policy.clock = first + 1000 * decision
        policy.collection['target'] = dict(target)
        view = prerequisite_hunt(case)[1]
        assert collection.pokedex_hunt(policy, view, None, 'day') is None
        assert monitor(policy).since(hunt_key(16)) == first
    # A changed PC is asked about once, however many decisions look at it.
    asked, refused = [], collection.hunt_refused
    monkeypatch.setattr(collection, 'hunt_refused', lambda *args: asked.append(args) or refused(*args))
    for _ in range(3):
        collection.lift_refusals(policy, prerequisite_hunt('rare spares')[1])
    assert len(asked) == 1
    # A PC that lets the catch pass still ends the wait.
    collection.lift_refusals(policy, prerequisite_hunt('roomy')[1])
    assert not standing_down(policy, hunt_key(16))


def test_the_probe_copy_is_the_commonest_of_the_rarest_share_and_never_shiny():
    # The battle keeps a shiny whatever its rarity, so a shiny probe would say nothing of the others.
    from pokesim.rarity import GENERIC, generic, roll_within
    from pokesim.shiny import is_shiny
    rolls = [((a & 1) << 3 | (b & 1) << 2 | (c & 1) << 1 | d & 1, a, b, c, d)
             for a in range(16) for b in range(16) for c in range(16) for d in range(16)]
    plain = {dvs: generic(16, dvs) for dvs in rolls if not is_shiny({'dvs': list(dvs)})}
    for share in (0.01, 0.3):
        probe = roll_within(GENERIC, share)
        assert probe in plain and plain[probe] == max(rarity for rarity in plain.values() if rarity <= share)
    # A share too small for any copy asks about the best one.
    assert roll_within(GENERIC, 0) == (15,) * 5


def test_trade_demand_collects_enough_spare_copies(monkeypatch):
    # One linked adventure asking means one copy more than the adventure's own, counted by the PC's
    # rating (pcvalue.copies_needed) as the hunt above counts it. A missing entry is wanted either way.
    from pokesim.gen2.collection import wanted
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = SimpleNamespace(data=SimpleNamespace(species={179: {'name': 'Mareep'}}, game='gold'),
                             demand={179: 1}, collection={}, trade_preferences=lambda: {})

    def view(*stored):
        held = snapshot(stored, party=(mon(179, box=None),), boxes=(10,) * 14)
        return SimpleNamespace(**vars(held), owned=frozenset({179}), hall_of_fame_count=1)

    assert wanted(policy, view(), 179)
    assert not wanted(policy, view(mon(179)), 179)
    assert wanted(policy, view(mon(179)), 180)


def test_a_peer_hunt_rates_the_pc_once_while_the_copies_the_pokedex_and_the_demand_hold(monkeypatch):
    # The hunts ask for each species they weigh, so the shortfall is kept in the facts (peer_wanted).
    from pokesim.gen2 import release
    from pokesim.gen2.collection import peer_wanted
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = SimpleNamespace(data=SimpleNamespace(species={179: {'name': 'Mareep'}, 183: {'name': 'Marill'}}, game='gold'),
                             demand={179: 1}, collection={}, trade_preferences=lambda: {})
    asked, work = [], release.release_rated
    monkeypatch.setattr(release, 'release_rated', lambda *args, **kwargs: asked.append(1) or work(*args, **kwargs))
    held = snapshot((mon(179),), boxes=(10,) * 14)
    one = SimpleNamespace(**vars(held), owned=frozenset({179, 183}), hall_of_fame_count=1)
    assert peer_wanted(policy, one, 179) and not peer_wanted(policy, one, 183) and len(asked) == 1
    assert peer_wanted(policy, SimpleNamespace(**vars(one)), 179) and len(asked) == 1
    # The demand is a dict the policy edits in place, so the key holds a sorted copy and sees the edit.
    policy.demand[183] = 1
    assert peer_wanted(policy, one, 183) and len(asked) == 2


def test_a_hunt_for_a_linked_adventure_s_unown_counts_each_letter_apart(monkeypatch):
    # The release rates each Unown letter apart (pcvalue.group) and keeps the adventure's own copy of
    # it plus one for each linked adventure that lacks Unown. One A and one B are each their letter's
    # only copy, so a trade may give neither (pcvalue.gives). Counted over all letters they were the
    # one more copy the peer needs, so the hunt never opened and the peer never got its Unown.
    from pokesim.gen2.collection import hunt_wanted
    from pokesim.gen2.release import keeps_another, release_rated
    from pokesim.pcvalue import gives, group
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = SimpleNamespace(data=SimpleNamespace(species={201: {'name': 'Unown'}}, game='gold'),
                             demand={201: 1}, collection={}, trade_preferences=lambda: {})
    first_a, second_a, b = (14, 9, 9, 13, 10), (15, 9, 9, 13, 11), (14, 9, 11, 9, 14)
    assert [group(201, dvs)[1] for dvs in (first_a, second_a, b)] == [1, 1, 2]

    def view(*stored):
        held = snapshot(stored, boxes=(10,) * 14)
        return SimpleNamespace(**vars(held), owned=frozenset({201}), hall_of_fame_count=1)

    letters = view(mon(201, dvs=first_a), mon(201, position=1, dvs=b))
    assert not any(gives(row) for row in release_rated(policy, letters))
    assert hunt_wanted(policy, letters)(201)
    assert keeps_another(policy, letters, 201, dvs=second_a) and keeps_another(policy, letters, 201, dvs=b)
    # A second A is the copy a trade may give, and the hunt closes.
    spare = view(mon(201, dvs=first_a), mon(201, position=1, dvs=b), mon(201, position=2, dvs=second_a))
    assert any(gives(row) for row in release_rated(policy, spare))
    assert not hunt_wanted(policy, spare)(201)


def test_a_copy_for_trade_counts_the_room_left_once_the_hunt_boxes_the_trainee(monkeypatch):
    from pokesim.gen2.collection import peer_store_slots
    from pokesim.gen2.release import keeps_worst_copy
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    names = {6: 'Charizard', 14: 'Kakuna', 16: 'Pidgey', 19: 'Rattata', 79: 'Slowpoke'}
    policy = SimpleNamespace(data=SimpleNamespace(species={dex: {'name': name} for dex, name in names.items()},
                                                  items={'EXP_SHARE': 57}, game='crystal'),
                             demand={14: 1, 16: 1, 79: 1}, trade_preferences=lambda: {},
                             collection={'training': {'identity': [7726, [11, 13, 14, 3, 11]]}})
    lead = mon(6, box=None, level=100, moves=(19, 53))
    kakuna = dict(trainer_id=7726, dvs=(11, 13, 14, 3, 11), level=9, moves=(40, 81))
    stored = [mon(79, position=19), mon(16, position=0), mon(16, position=1), mon(19, position=2), mon(19, position=3)]

    def view(party, boxed, free):
        held = snapshot(stored + boxed, party, boxes=(20,) * 13 + (20 - free,))
        return SimpleNamespace(**vars(held), owned=frozenset(names), hall_of_fame_count=1)

    # A Gold run withdrew a Kakuna, which a linked adventure asks for, to train it. The slot it left
    # was the one the visit reserve wanted, so a copy for trade was hunted. The picked hunt dropped the
    # training and boxed the Kakuna for the peer, and the slot was gone again. Counted after that
    # boxing, the room is the same with the Kakuna out or in.
    training = view([lead, mon(14, box=None, **kakuna)], [], free=6)
    assert peer_store_slots(policy, training) == [] and peer_store_slots(policy, training, trainee=False) == [1]
    assert not keeps_worst_copy(policy, training, 79)
    assert not keeps_worst_copy(policy, view([lead], [mon(14, position=4, **kakuna)], free=5), 79)
    # One more free slot is room either way.
    assert keeps_worst_copy(policy, view([lead, mon(14, box=None, **kakuna)], [], free=7), 79)
    # A trainee no peer asks for stays in the party, so it takes no box slot.
    policy.demand = {16: 1, 79: 1}
    assert keeps_worst_copy(policy, training, 79)


def test_the_worst_copy_test_is_asked_again_only_when_the_rating_or_the_slots_change(monkeypatch):
    from pokesim.gen2 import release
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    names = {16: 'Pidgey', 19: 'Rattata', 79: 'Slowpoke'}
    policy = SimpleNamespace(data=SimpleNamespace(species={dex: {'name': name} for dex, name in names.items()},
                                                  game='crystal'),
                             demand={16: 1, 79: 1}, collection={}, trade_preferences=lambda: {})
    stored = (mon(79, position=19), mon(16, position=0), mon(16, position=1), mon(19, position=2), mon(19, position=3))

    def view(**place):
        return SimpleNamespace(**vars(snapshot(stored, **place)), owned=frozenset(names), hall_of_fame_count=1)

    # pc_rated hands back the one rated list it keeps until the rating changes.
    kept = release.release_rated(policy, view())
    policy.pc_rated = lambda snapshot, extra=(): release.release_rated(policy, snapshot, extra=extra) if extra else kept
    asked, count = [], release.catch_worth
    monkeypatch.setattr(release, 'catch_worth', lambda *args, **kwargs: asked.append(args[2]) or count(*args, **kwargs))
    full = view()
    assert not release.keeps_worst_copy(policy, full, 79) and not release.keeps_worst_copy(policy, view(), 79)
    assert asked == [79]
    # Each species is asked once.
    release.keeps_worst_copy(policy, full, 16)
    release.keeps_worst_copy(policy, full, 79)
    assert asked == [79, 16]
    # Free slots and the open box are asked again.
    assert release.keeps_worst_copy(policy, view(boxes=(10,) * 14), 79) and len(asked) == 3
    release.keeps_worst_copy(policy, view(active_box=3), 79)
    assert len(asked) == 4
    # So is a new rating, though the boxes are as they were.
    policy.demand = {79: 1}
    kept = release.release_rated(policy, full)
    release.keeps_worst_copy(policy, view(active_box=3), 79)
    assert len(asked) == 5


def test_trade_targets_read_each_data_load_not_the_first_one_with_its_game_name():
    from pokesim.gen2.collection import trade_targets
    # The test above reads a Crystal stand-in with no evolutions. Keyed by game name, its empty answer
    # stayed for the real Crystal data, and a later peer-store test failed by test order.
    bare = SimpleNamespace(game='crystal', species={64: {'name': 'Kadabra'}})
    full = SimpleNamespace(game='crystal', species={64: {'name': 'Kadabra',
                                                         'evolutions': [{'method': 'trade', 'species': 65}]}})
    assert trade_targets(bare) == set()
    assert trade_targets(full) == {65}


def test_a_copy_with_known_dvs_is_kept_only_when_twice_as_rare(monkeypatch):
    from pokesim.gen2.release import keeps_another
    from pokesim.rarity import generic
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = SimpleNamespace(data=SimpleNamespace(species={16: {'name': 'Pidgey'}}, game='gold'), demand={},
                             collection={}, trade_preferences=lambda: {})
    held, rarer, rarest = even(8), (0, 0, 5, 14, 15), (0, 0, 9, 14, 15)
    assert 1.5 <= generic(16, held) / generic(16, rarer) < 2 <= generic(16, held) / generic(16, rarest)
    view = snapshot([mon(16, dvs=held)])
    assert not keeps_another(policy, view, 16, dvs=rarer)
    assert keeps_another(policy, view, 16, dvs=rarest)
    # A missing entry and a shiny are always kept.
    assert keeps_another(policy, SimpleNamespace(**vars(view), owned=frozenset()), 16, dvs=even(2))
    assert keeps_another(policy, view, 16, dvs=(0, 2, 10, 10, 10))
    assert not keeps_another(policy, view, 16, dvs=even(2))


def test_facts_keep_an_answer_until_its_inputs_or_arguments_change():
    from pokesim.gen2.facts import Facts
    store, asked = Facts(), []

    def count(*args):
        asked.append(args)
        return len(asked)
    party = (mon(16),)
    assert store.answer('count', (party,), count) == store.answer('count', (party,), count) == 1
    # Equal inputs that are new objects answer from the store, and another question keeps its own.
    assert store.answer('count', (tuple(party),), count) == 1
    assert store.answer('other', (party,), count) == 2
    assert store.answer('count', (party,), count, 'one more') == 3
    assert store.answer('count', ((mon(16), mon(19)),), count, 'one more') == 4
    assert store.answer('other', (party,), count) == 2


def test_a_wild_battle_rates_the_pc_with_its_catch_once_and_notes_it_every_step(monkeypatch):
    from pokesim import pcvalue
    from pokesim.gen2 import release
    from pokesim.gen2.facts import Facts
    from pokesim.gen2.policy.storage import StoragePart
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    ratings, rate = [], release.release_rated

    def counted(policy, snapshot, **extra):
        ratings.append(bool(extra.get('extra') or extra.get('marks')))
        return rate(policy, snapshot, **extra)
    monkeypatch.setattr(release, 'release_rated', counted)
    scored, score = [], pcvalue._rate
    monkeypatch.setattr(pcvalue, '_rate', lambda entries, *args: scored.append(
        [entry.dex for entry in entries]) or score(entries, *args))
    added, adding = [], pcvalue.Rating.adding
    monkeypatch.setattr(pcvalue.Rating, 'adding', lambda rating, extra: added.append(extra) or adding(rating, extra))
    noted = []

    class Policy(StoragePart):
        data = SimpleNamespace(species={16: {'name': 'Pidgey'}}, game='gold')
        demand, collection, facts = {}, {}, Facts()
        visit_team = SimpleNamespace(keys=frozenset())
        goal_watch = SimpleNamespace(expect=lambda dex, dvs, found: noted.append((dex, dvs)))

        def trade_preferences(self):
            return {}

        def release_owners(self):
            return None
    policy, rarest = Policy(), (0, 0, 9, 14, 15)
    view = snapshot([mon(16, dvs=even(8))])
    policy.pc_rated(view)
    # Every battle step asks again with the same wild DVs. The PC is rated with the catch once, by adding
    # its row to the plain rating, and every step still notes the catch on the goal watch.
    assert all(release.keeps_another(policy, view, 16, dvs=rarest) for _ in range(3))
    policy.pc_rated(view)
    assert ratings == [False] and len(added) == 1 and noted == [(16, rarest)] * 3
    release.keeps_another(policy, view, 16, dvs=even(2))
    release.keeps_another(policy, snapshot([mon(16, dvs=even(9))]), 16, dvs=even(2))
    assert ratings == [False, False] and len(added) == 3 and len(noted) == 5
    # A box that gained one Pokémon rates that species again and keeps the rows of the rest.
    stored = [*view.stored, mon(19, position=1)]
    policy.pc_rated(snapshot(stored))
    scored.clear()
    assert [row.entry.dex for row in policy.pc_rated(snapshot([*stored, mon(21, position=2)]))] == [16, 19, 21]
    assert scored == [[21]]


def test_a_better_dv_hunt_keeps_only_a_copy_the_pc_keeps(monkeypatch):
    from pokesim.gen2 import release
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    hunt = {'postgame': {'activity': {'kind': 'quality', 'species': 16, 'row': {'chance': 50}}}}
    policy = SimpleNamespace(data=SimpleNamespace(species={16: {'name': 'Pidgey'}}, game='gold'), demand={},
                             collection=hunt, trade_preferences=lambda: {})
    view = snapshot([mon(16, dvs=even(6)), mon(19, position=1, dvs=even(2))], boxes=(10,) * 14)
    assert release.keeps_another(policy, view, 16, dvs=even(12))
    assert not release.keeps_another(policy, view, 16, dvs=even(6))
    # With the boxes full the visit it brings would release the rarer of what is held, not the spare.
    full = snapshot([mon(16, dvs=even(6)), mon(19, position=1, dvs=even(14)), mon(19, position=2, dvs=even(15))])
    assert not release.keeps_another(policy, full, 16, dvs=even(12))


def test_both_generations_judge_a_copy_by_one_rule():
    from pokesim.gen2.release import rarity
    from pokesim.investment import dex_rarity
    from pokesim.pcvalue import Entry, Inputs, rate, worth
    gen2 = rarity(gen2_game('gold'))
    # Alakazam's best attacks are special in both, so Attack is left out and the tables agree.
    samples = [(7, 0, 15, 15, 15), (8, 15, 14, 14, 14), (0, 8, 8, 8, 8), (0, 0, 1, 11, 15), (5, 9, 2, 13, 6)]
    for dvs in samples:
        assert gen2(65, dvs) == dex_rarity(65, dvs)
    copy = lambda slot, dvs: Entry(slot, (65, 0), 'Alakazam', 30, dvs=dvs)  # noqa: E731
    for held in samples:
        for found in samples:
            first = worth(rate([copy((0, 0), held), copy((0, 1), found)], Inputs(rarity=dex_rarity)))
            second = worth(rate([copy((0, 0), held), copy((0, 1), found)], Inputs(rarity=gen2)))
            assert first == second
