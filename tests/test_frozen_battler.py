"""A battler whose turn never comes hands over, revives a partner or leaves. Freeze never thaws in these
games, and a sleeper whose pick byte holds CANNOT_MOVE never wakes."""
import pytest
from pokecore.gen1 import CANNOT_MOVE

from pokesim.policies.battle import FROZEN, choose_battle
from pokesim.strategy_data import ITEMS
from test_events import snap
from test_strategy import mon

# The two states in which the game skips the battler's turn with no end: freeze, and sleep once a foe's
# trapping move has left CANNOT_MOVE in the pick byte. The battle loop gives a sleeper no move pick, so
# the byte stays, and the turn ends before the sleep count (pokered engine/battle/core.asm 310 to 321,
# 3076 to 3079 and 3331).
NEVER = pytest.mark.parametrize('status, pick', [(FROZEN, None), (7, CANNOT_MOVE)], ids=['frozen', 'asleep-held'])


def frozen_party(*others):
    return (mon(status=FROZEN, hp=12),) + others


@NEVER
def test_a_last_partner_whose_turn_never_comes_revives_the_strongest_fainted_partner(status, pick):
    # Lance's Aerodactyl had only Normal attacks against a frozen Gengar: neither side could end it.
    party = (mon(status=status, hp=12), mon(hp=0, level=30), mon(hp=0, level=57))
    state = snap(party=party, in_battle=2, items=((ITEMS['POKE_BALL'], 8), (ITEMS['REVIVE'], 5)))
    decision = choose_battle(state, party[0], mon(level=60), 0, can_switch=False, pick=pick)
    assert (decision.kind, decision.index, decision.target) == ('item', 1, 2)


@NEVER
def test_a_battler_whose_turn_never_comes_hands_over_to_any_partner_who_can_act(status, pick):
    party = (mon(status=status, hp=12), mon(hp=0), mon(hp=5, level=9), mon(hp=40, status=FROZEN), mon(hp=40, status=3))
    state = snap(party=party, in_battle=2, items=((ITEMS['REVIVE'], 1),))
    decision = choose_battle(state, party[0], mon(level=60), 0, can_switch=False, pick=pick)
    assert (decision.kind, decision.index) == ('switch', 2)


def test_a_sleeper_held_by_the_pick_byte_leaves_and_any_other_sleeper_fights():
    # Blue on Route 7, training: a wild foe's Wrap left CANNOT_MOVE in the pick byte, then its Sleep Powder
    # put the battler to sleep. Sleep stayed at 7 for about 200 turns, each losing 1 HP to Wrap, and the
    # live timeout reloaded the battle three times. No switch writes the byte, so a sleeping partner
    # would stay asleep too.
    from pokesim.planning.stance import TRAIN
    party = (mon(status=7, hp=40, max_hp=40), mon(hp=40, status=2), mon(hp=0))
    state = snap(party=party, in_battle=1, items=((ITEMS['POKE_BALL'], 5),))
    assert choose_battle(state, party[0], mon(level=5), 0, kind=TRAIN, pick=CANNOT_MOVE).kind == 'run'
    # Any other pick lets the turn reach the sleep count, so the battler wakes within 7 turns.
    for pick in (33, None):
        assert choose_battle(state, party[0], mon(level=5), 0, kind=TRAIN, pick=pick).kind == 'fight'
    # Awake, a held battler gets its pick back once the foe's trapping move ends.
    awake = mon(hp=40, max_hp=40)
    decision = choose_battle(snap(party=(awake,) + party[1:], in_battle=1), awake, mon(level=5), 0, kind=TRAIN,
                             pick=CANNOT_MOVE)
    assert decision.kind == 'fight'


def test_an_ice_heal_is_preferred_and_a_wild_battle_is_left_without_options():
    party = frozen_party(mon(hp=0))
    cured = choose_battle(snap(party=party, in_battle=2, items=((ITEMS['ICE_HEAL'], 1), (ITEMS['REVIVE'], 1))),
                          party[0], mon(level=60), 0)
    assert (cured.kind, cured.index, cured.target) == ('item', 0, 0)
    assert choose_battle(snap(party=party, in_battle=1, items=()), party[0], mon(level=5), 0).kind == 'run'
    assert choose_battle(snap(party=party, in_battle=2, items=()), party[0], mon(level=5), 0).kind == 'fight'


@NEVER
def test_a_catcher_whose_turn_never_comes_is_never_told_to_use_a_move(status, pick):
    from pokesim.strategy_data import SPECIES
    from test_strategy import flags
    pidgey = next(i for i, row in SPECIES.items() if row['dex'] == 16)
    # Only Growl, so neither side can end the battle while the catcher cannot act.
    foe = mon(species=pidgey, level=20, hp=60, max_hp=60, moves=(45,), pp=(40,))
    state = lambda me: snap(party=(me,), in_battle=1, battle_type=0, owned=frozenset({1}),  # noqa: E731
                            event_flags=flags('EVENT_GOT_POKEDEX'), items=((ITEMS['POKE_BALL'], 10),))
    sleeper = mon(status=status, hp=200, max_hp=200, moves=(79, 33, 0, 0), pp=(15, 35, 0, 0))
    gentle = mon(status=status, hp=200, max_hp=200, level=10, attack=10, moves=(33, 0, 0, 0), pp=(35, 0, 0, 0))
    for me in (sleeper, gentle):
        decision = choose_battle(state(me), me, foe, 0, collect_missing=True, pick=pick)
        assert decision.kind != 'fight', decision.reason


def test_the_league_shopping_list_includes_a_cure_for_freeze():
    from pokesim.policies.battle import shopping_item
    stock = [ITEMS[name] for name in ('ULTRA_BALL', 'GREAT_BALL', 'FULL_RESTORE', 'MAX_POTION', 'FULL_HEAL', 'REVIVE', 'MAX_REPEL')]
    stocked = ((ITEMS['REVIVE'], 5), (ITEMS['FULL_RESTORE'], 10), (ITEMS['ULTRA_BALL'], 15))
    assert shopping_item(stocked, stock, 20000, league=True, collecting=True) == ITEMS['FULL_HEAL']
    assert shopping_item(stocked + ((ITEMS['FULL_HEAL'], 3),), stock, 20000, league=True, collecting=True) is None


def test_autosaves_stop_rotating_during_a_battle_that_may_never_end():
    from contextlib import nullcontext
    from types import SimpleNamespace
    from pokesim import config
    from pokesim.emulator import Emulator
    from pokesim.runtime.reload import FRAMES_PER_SECOND
    writes = []
    store = SimpleNamespace(get=lambda key: None, set=lambda *a: None, write_checkpoint=lambda *a: writes.append(1),
                            prune_autosaves=lambda n: None, prune_events=lambda n: None, transaction=nullcontext)
    frame = 10 ** 6
    game = SimpleNamespace(store=store, play_clock=SimpleNamespace(state_dict=dict), snapshot=None, frame=frame,
                           battle_frame=frame - config.BATTLE_TIMEOUT_SECONDS * FRAMES_PER_SECOND, policy=None)
    Emulator._autosave(game)
    assert writes == [], 'the save from before the battle must survive until the timeout reloads it'


def test_a_league_attempt_is_checkpointed_on_entry_and_restarted_when_a_battle_repeats_unending(tmp_path):
    from types import SimpleNamespace
    from pokesim import emulator
    from pokesim.checkpoints import CheckpointStore
    from pokesim.events import RunMemory
    from pokesim.play_clock import PlayClock
    from pokesim.runtime.supervision import Supervisor
    store = CheckpointStore(tmp_path)
    store.write_checkpoint(b'entry', {'policy_state': {}, 'run_memory': {}}, name=emulator.LEAGUE_CHECKPOINT)
    assert store.autosaves() == [], 'the entry checkpoint is not a rotating autosave'
    assert store.checkpoint_metadata(store.state_path(emulator.LEAGUE_CHECKPOINT))['sha256']
    recent = store.write_checkpoint(b'doomed', {'policy_state': {}, 'run_memory': {}})
    restored = []

    def restore(paths):
        # As the real one does, return the save that loaded.
        restored.append(paths[0].name)
        return paths[0]

    game = SimpleNamespace(store=SimpleNamespace(autosaves=store.autosaves, state_path=store.state_path,
                                                 checkpoint_metadata=store.checkpoint_metadata),
                           snapshot=SimpleNamespace(map=emulator.MAPS['LANCES_ROOM']), reloads=0, frame=10 ** 6,
                           play_clock=PlayClock(), adventure_seed=7, supervisor=Supervisor(), mem=RunMemory(),
                           _restore_first_valid=restore, _tick=lambda n: None,
                           _behind_barrier=lambda metadata: False, _state_bytes=lambda: b'')
    emulator.Emulator._unstick(game, game.frame, 'battle never ended')
    emulator.Emulator._unstick(game, game.frame, 'battle never ended')
    assert restored == [recent.name, emulator.LEAGUE_CHECKPOINT]
    game.snapshot.map, game.supervisor.reloads = emulator.MAPS['ROUTE_1'], 5
    emulator.Emulator._unstick(game, game.frame, 'battle never ended')
    assert restored[-1] == recent.name, 'outside the League the entry checkpoint is never used'


def lorelei_dewgong():
    # Growl, Aurora Beam, Rest, Take Down. Rest is Psychic, which the trainer routine favours against Poison.
    return mon(level=54, moves=(45, 62, 156, 36), types=(21, 25))


def test_a_foe_that_favours_a_powerless_move_never_attacks():
    from pokesim.policies.battle import foe_never_attacks
    muk, graveler, lapras = mon(types=(3, 3)), mon(types=(5, 4)), mon(types=(21, 25))
    assert foe_never_attacks(lorelei_dewgong(), muk)
    assert not foe_never_attacks(lorelei_dewgong(), graveler)      # Aurora Beam is favoured too, and it hurts
    assert not foe_never_attacks(lorelei_dewgong(), lapras)        # nothing is favoured, so it attacks some turns


@NEVER
def test_a_party_that_cannot_act_hands_over_to_someone_the_foe_will_knock_out(status, pick):
    from pokesim.policies.battle import HOPELESS
    muk, graveler = mon(status=status, types=(3, 3)), mon(status=FROZEN, types=(5, 4), level=100)
    state = snap(party=(muk, graveler, mon(hp=0)), in_battle=2, items=())
    decision = choose_battle(state, muk, lorelei_dewgong(), 0, can_switch=False, pick=pick)
    assert (decision.kind, decision.index) == ('switch', 1)
    # The partner being attacked stays in, and a lone battler the foe ignores says the battle cannot end.
    assert choose_battle(state, graveler, lorelei_dewgong(), 1, can_switch=False, pick=pick).kind == 'fight'
    alone = snap(party=(muk, mon(hp=0)), in_battle=2, items=())
    assert choose_battle(alone, muk, lorelei_dewgong(), 0, can_switch=False, pick=pick).reason == HOPELESS


def test_a_hopeless_battle_still_says_so_once_its_move_is_under_way():
    # The emulator asks hopeless_battle after the policy has started the move, and a fresh decision
    # that only named the move made it wait out the battle timeout against Lance's Dragonair.
    from pokesim.policies.strategic import StrategicPolicy
    from shortcut_fakes import PRESS, Recorder
    muk = mon(status=FROZEN, types=(3, 3))
    alone = snap(party=(muk, mon(hp=0)), in_battle=2, items=())
    policy = StrategicPolicy(7)
    Recorder.on(policy)
    policy.intent = choose_battle(alone, muk, lorelei_dewgong(), 0, can_switch=False)
    assert policy.hopeless_battle(alone)
    assert policy._fight(alone, muk, lorelei_dewgong()) == [PRESS]
    assert policy.intent.kind == 'fight' and policy.hopeless_battle(alone)


def test_a_hopeless_battle_is_reloaded_without_waiting_for_the_timeout():
    from types import SimpleNamespace
    from pokesim.emulator import Emulator
    from pokesim.runtime.reload import FRAMES_PER_SECOND
    reloaded = []
    frame = 10 ** 6
    game = SimpleNamespace(frame=frame, last_reload_frame=0, invalid_frame=None, stuck_frame=frame, snapshot=None,
                           battle_frame=frame - 90 * FRAMES_PER_SECOND,
                           policy=SimpleNamespace(hopeless_battle=lambda snapshot: True), _check_stall=lambda: None,
                           _unstick=lambda since, why: reloaded.append(why))
    Emulator._check_guards(game)
    game.policy.hopeless_battle = lambda snapshot: False
    Emulator._check_guards(game)
    assert reloaded == ['battle cannot end']
