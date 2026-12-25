"""A catch target that can end a wild battle itself gets a ball on the first menu, before any switch or
status move.

A wild Pokémon that knows a move that ends a wild battle can leave on its own turn, and a target that leaves
is gone. A move that knocks out its user ends the battle on that turn too, with the target fainted. A switch,
a status move or a weakening hit each gives it that turn. So when the foe knows such a move the catch branch
throws first.

The rule is for every catch target other than a legendary: a shiny, a missing entry, a kept copy of an owned
species and a useful capture. A legendary keeps its own order, the Master Ball first and status before a
throw. The first two tests build the battle for each generation with no cartridge: a weak lead with one
plain hit, a healthy partner with a sleep move, balls in the bag and a full-HP foe that knows a move that
ends a wild battle. Without the rule the policy switches in the sleeper or chips with the lead, and the foe
gets its turn.

The replay needs a private checkpoint kept as a scenario under the data folder: a Yellow run 16 frames into
a wild battle with a shiny that knows such a move, before the first menu. The save carries no policy state,
so the run starts a fresh policy.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

TARGETS = ('shiny', 'missing')


@pytest.mark.parametrize('effect', ('SWITCH_AND_TELEPORT_EFFECT', 'EXPLODE_EFFECT'))
@pytest.mark.parametrize('target', (*TARGETS, 'repeat', 'useful'))
def test_gen1_a_catch_target_that_can_end_the_battle_gets_a_ball_first(target, effect):
    from test_events import snap
    from test_strategy import mon

    from pokesim.policies.battle import choose_battle
    from pokesim.strategy_data import ITEMS, MOVES
    ends = min(mid for mid, move in MOVES.items() if move.get('effect') == effect)
    sleep = min(mid for mid, move in MOVES.items() if move.get('effect') == 'SLEEP_EFFECT')
    tackle = 33
    lead = mon(level=5, hp=20, max_hp=20, moves=(tackle, 0, 0, 0), pp=(35, 0, 0, 0), attack=10, special=10)
    partner = mon(level=40, hp=120, max_hp=120, moves=(sleep, tackle, 0, 0), pp=(15, 35, 0, 0))
    if target == 'useful':
        # A useful capture is caught only by a catcher the foe cannot hurt much, which then chips it first.
        lead = mon(level=40, hp=120, max_hp=120, moves=(tackle, 0, 0, 0), pp=(35, 0, 0, 0))
    foe = mon(level=20, hp=60, max_hp=60, moves=(ends, tackle, 0, 0), pp=(20, 35, 0, 0))
    shiny, missing = target == 'shiny', target == 'missing'
    # The foe is the party's own species: missing for one case and owned for the others. The kept copy is the
    # species a better-copy hunt is after, and the useful capture is one the PC would keep.
    snapshot = snap(party=(lead, partner), in_battle=1, battle_type=0, enemy_species=foe.species, enemy_level=20,
                    enemy_shiny=shiny, owned=frozenset({4} if missing else {1}),
                    items=((ITEMS['POKE_BALL'], 20), (ITEMS['GREAT_BALL'], 10)))
    choice = choose_battle(snapshot, lead, foe, 0, collect_missing=missing,
                           repeat_species=foe.species if target == 'repeat' else None,
                           keeps=(lambda: True) if target == 'useful' else None)
    assert choice.kind == 'item', choice
    # A useful capture keeps its own ball, the cheaper one for an easy catch.
    balls = {ITEMS['POKE_BALL'], ITEMS['GREAT_BALL']} if target == 'useful' else {ITEMS['GREAT_BALL']}
    assert snapshot.items[choice.index][0] in balls, choice


def gen2_memory(enemy):
    """A fake memory that answers the wild foe's moves, PP and stats by symbol name."""
    words = {'wEnemyMonHP': enemy['hp'], 'wEnemyMonMaxHP': enemy['hp'],
             **{f'wEnemyMon{stat}': value for stat, value in zip(
                 ('Attack', 'Defense', 'Speed', 'SpclAtk', 'SpclDef'), enemy['stats'])}}
    blocks = {'wEnemyMonMoves': bytes(enemy['moves']), 'wEnemyMonPP': bytes(enemy['pp'])}
    single = {'wEnemyMonSpecies': enemy['species'], 'wEnemyMonStatus': enemy.get('status', 0),
              'wPlayerSubStatus5': 128 * enemy.get('held', False)}
    return SimpleNamespace(byte=lambda name: single.get(name, 0),
                           word=lambda name: words.get(name, 0),
                           read=lambda name, size: blocks.get(name, bytes(size))[:size])


def gen2_first_action(data, monkeypatch, target, foe_move, status=0, held=False):
    """What the policy does first against a full-HP wild foe that knows ``foe_move``, with a weak lead, a
    healthy partner that knows a sleep move, and balls in the bag."""
    from battle_fakes import fight

    from pokesim.gen2 import release
    from pokesim.gen2.policy import Policy
    policy = Policy(data)
    if target == 'returned':
        # A returned species comes back for a better copy, which the PC would keep.
        policy.returned = {1}
        monkeypatch.setattr(release, 'keeps_another', lambda *args, **kwargs: True)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    sleep = min(mid for mid, move in data.moves.items() if move.get('effect') == 'EFFECT_SLEEP'
                and all(data.matchups.get((move['type'], kind), 1) for kind in data.species[1]['types']))
    tackle = 33

    def member(level, hp, moves, pp, stats):
        return SimpleNamespace(species=1, level=level, moves=moves, pp=pp, held_item=0, stats=(hp, *stats), hp=hp,
                               max_hp=hp, status=0, egg=False)

    lead = member(5, 20, (tackle, 0, 0, 0), (35, 0, 0, 0), (10, 10, 10, 10, 10))
    partner = member(40, 120, (sleep, tackle, 0, 0), (15, 35, 0, 0), (60, 60, 60, 60, 60))
    shiny = target == 'shiny'
    poke, great = data.items['POKE_BALL'], data.items['GREAT_BALL']
    # The foe is the party's own species, missing for one case and owned for the others.
    snapshot = SimpleNamespace(party=(lead, partner), stored=(), text='FIGHT', tiles=(), map=data.map_ids['ROUTE_34'],
                               in_battle=1, enemy_species=1, enemy_level=20, enemy_hp=60, enemy_max_hp=60,
                               owned={4} if target == 'missing' else {1}, can_catch=True, badges=65535, money=10000,
                               pockets={'balls': [(poke, 20), (great, 10)]}, box_counts=(0,) * 14, active_box=0,
                               roamers=(), enemy_shiny=shiny, bug_contest=False, event=lambda name: False)
    mem = gen2_memory({'species': 1, 'hp': 60, 'stats': (30, 30, 30, 30, 30), 'moves': (foe_move, tackle, 0, 0),
                       'pp': (20, 35, 0, 0), 'status': status, 'held': held})
    return fight(policy, snapshot, mem).button


@pytest.mark.parametrize('effects', (('EFFECT_FORCE_SWITCH', 'EFFECT_TELEPORT'), ('EFFECT_SELFDESTRUCT',)))
@pytest.mark.parametrize('target', (*TARGETS, 'returned'))
def test_gen2_a_catch_target_that_can_end_the_battle_gets_the_best_ball_first(data, target, effects,
                                                                              monkeypatch):
    ends = min(mid for mid, move in data.moves.items() if move.get('effect') in effects)
    assert gen2_first_action(data, monkeypatch, target, ends) == ('Throw', data.items['GREAT_BALL'])


@pytest.mark.parametrize('target', (*TARGETS, 'returned'))
def test_gen2_a_catch_target_that_often_flees_gets_the_best_ball_first(data, target, monkeypatch):
    monkeypatch.setattr(data, 'often_flees', frozenset({1}))
    assert gen2_first_action(data, monkeypatch, target, 33) == ('Throw', data.items['GREAT_BALL'])


# Asleep for a turn, asleep for seven, frozen, and held by Mean Look.
@pytest.mark.parametrize('stays', ({'status': 1}, {'status': 7}, {'status': 32}, {'held': True}))
def test_gen2_a_foe_that_often_flees_is_played_as_any_other_while_it_cannot(data, stays, monkeypatch):
    monkeypatch.setattr(data, 'often_flees', frozenset())
    other = gen2_first_action(data, monkeypatch, 'shiny', 33, **stays)
    monkeypatch.setattr(data, 'often_flees', frozenset({1}))
    assert gen2_first_action(data, monkeypatch, 'shiny', 33, **stays) == other != ('Throw', data.items['GREAT_BALL'])


@pytest.mark.parametrize('species', (243, 244))
def test_gen2_a_roaming_beast_is_still_trapped_before_the_first_ball(data, species, monkeypatch):
    """The beasts flee too, but a faster lead with Mean Look holds them first, listed or not."""
    from battle_fakes import fight

    from pokesim.gen2.policy import Policy
    policy = Policy(data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    mean_look = next(mid for mid, move in data.moves.items() if move.get('effect') == 'EFFECT_MEAN_LOOK')
    lead = SimpleNamespace(species=94, level=60, moves=(33, mean_look, 0, 0), pp=(35, 5, 0, 0), held_item=0,
                           stats=(200, 100, 100, 200, 100, 100), hp=200, max_hp=200, status=0, egg=False)
    snapshot = SimpleNamespace(party=(lead,), stored=(), text='FIGHT', tiles=(), map=data.map_ids['ROUTE_34'],
                               in_battle=1, enemy_species=species, enemy_level=40, enemy_hp=140, enemy_max_hp=140,
                               owned={1}, can_catch=True, badges=65535, money=10000,
                               pockets={'balls': [(data.items['ULTRA_BALL'], 20)]}, box_counts=(0,) * 14,
                               active_box=0, roamers=(), enemy_shiny=False, bug_contest=False,
                               event=lambda name: False)
    mem = gen2_memory({'species': species, 'hp': 140, 'stats': (90, 90, 90, 90, 90), 'moves': (33, 0, 0, 0),
                       'pp': (35, 0, 0, 0)})
    for listed in (frozenset(), frozenset({species})):
        monkeypatch.setattr(data, 'often_flees', listed)
        assert fight(policy, snapshot, mem).button == ('Attack', 1)


# Poisoned, burned and paralyzed foes still flee.
@pytest.mark.parametrize('status', (8, 16, 64))
def test_gen2_other_conditions_do_not_stop_a_foe_from_fleeing(data, status, monkeypatch):
    monkeypatch.setattr(data, 'often_flees', frozenset({1}))
    assert gen2_first_action(data, monkeypatch, 'shiny', 33, status=status) == ('Throw', data.items['GREAT_BALL'])

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_ROOT = Path(os.environ.get('POKESIM_SCENARIOS') or Path(os.environ.get('DATA_DIR', ROOT / 'data')) / 'scenarios')
NAME = 'yellow-shiny-ends-battle-20261207'
# The first menu comes about 630 frames after the save. A game minute leaves room for the intro.
FRAMES = 3600


def first_action(folder):
    """Play the checkpoint until the policy picks its first battle action, and say what it was."""
    from pokecore.gen1 import W_ENEMY_MON

    from pokesim.policies.battle import BALLS, read_battler
    from pokesim.ram import read_snapshot
    from pokesim.scenarios import Scenario, open_run
    from pokesim.strategy_data import ITEMS, MOVES
    ending = {mid for mid, move in MOVES.items() if move.get('effect') == 'SWITCH_AND_TELEPORT_EFFECT'}
    balls = {*BALLS, ITEMS['MASTER_BALL']}
    run, _ = open_run(Scenario.load(folder))
    try:
        start = run.frame
        snapshot = read_snapshot(run.pb.memory, run.frame)
        foe = read_battler(run.pb.memory, W_ENEMY_MON)
        found = {'shiny': bool(snapshot.in_battle == 1 and snapshot.enemy_shiny),
                 'foe_can_leave': any(move in ending for move in foe.moves), 'kind': None, 'ball': False}
        while run.frame - start < FRAMES and snapshot.in_battle:
            before = snapshot
            run.step(snapshot)
            snapshot = read_snapshot(run.pb.memory, run.frame)
            intent = run.policy.intent
            if intent is not None:
                item = before.items[intent.index][0] if intent.kind == 'item' and intent.index < len(before.items) else None
                found.update(kind=intent.kind, ball=item in balls, reason=intent.reason)
                break
        found['frames'] = run.frame - start
        return found
    finally:
        run.stop()


def _in_variant(folder, variant):
    """The Gen I tables load once per process, so a run of the other variant gets its own interpreter."""
    from pokesim.game_data import VARIANT_ENV, current_variant
    if variant == current_variant():
        return first_action(folder)
    env = {**os.environ, VARIANT_ENV: variant}
    done = subprocess.run([sys.executable, __file__, str(folder)], cwd=ROOT, env=env, capture_output=True,
                          text=True, timeout=1800, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_shiny_that_can_end_the_battle_gets_a_ball_on_the_first_menu():
    from pokesim.cartridges import rom_candidates
    from pokesim.scenarios import Scenario, find_rom, gen1_variant
    from pokesim.scenarios import cartridge as checkpoint_cartridge
    folder = SCENARIO_ROOT / NAME
    if not (folder / 'scenario.json').is_file():
        pytest.skip(f'No private {NAME} scenario under {SCENARIO_ROOT}')
    scenario = Scenario.load(folder)
    if find_rom(checkpoint_cartridge(scenario.checkpoint)[1], rom_candidates()) is None:
        pytest.skip(f'No cartridge for {NAME}')
    result = _in_variant(folder, gen1_variant(scenario))
    # The save is the case the rule is for: a shiny that knows a move that ends a wild battle.
    assert result['shiny'] and result['foe_can_leave'], result
    assert result['kind'] == 'item' and result['ball'], result


if __name__ == '__main__':
    print(json.dumps(first_action(Path(sys.argv[1]))))
