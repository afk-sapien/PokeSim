"""Red, Blue and Yellow's side of the battle backstop (runtime/battle_still.py): what a turn changes, and how each
stage of the escalation is taken."""
from __future__ import annotations

from pokecore.gen1 import W_BATTLE_MON, W_ENEMY_MON
from pokecore.shortcuts import SwitchPokemon

from ..runtime.policy import Action
from ..screen import W_PLAYER_MON_NUMBER


def turn_key(snapshot, mem):
    """What a turn changes, from the battle structs the battle decision reads (battle.read_battler) and the bag:
    each side's species, HP, status and PP, the player's party slot, and the bag, so a ball thrown or an item used
    is a turn even when the foe's move changes nothing."""
    sides = tuple(bytes(mem[base:base + 29]) for base in (W_BATTLE_MON, W_ENEMY_MON))
    return (mem[W_PLAYER_MON_NUMBER], snapshot.items,
            *((side[0], side[1:3], side[4], side[25:29]) for side in sides))


def watch(policy, ctx, actions):
    """``actions``, the inputs the battle step chose, or the next stage's once one input repeated
    BATTLE_STILL_INPUTS times since a turn last passed."""
    if not actions or ctx.mem is None:
        return actions
    s = ctx.snapshot
    fired = policy.battle_still.watch(turn_key(s, ctx.mem), actions[0].button,
                                      lambda stage: escalate(policy, s, ctx.mem, stage))
    if fired is None:
        return actions
    stage, taken = fired
    policy.mode = f'Battle not advancing: {stage}'
    return taken


def escalate(policy, s, mem, stage):
    """The inputs that take ``stage`` now, or None when it cannot be taken in this battle. The plan that chose the
    repeated input did not move the battle, so its shortcut and its decision are dropped first."""
    policy.shortcut.cancel()
    policy.intent = policy.confirming = None
    if stage in ('b', 'a'):
        return [Action(stage, 8, 24)]
    if s.battle_type != 0:
        # The Old Man's catch, the Safari Zone and Yellow's first Pikachu battle have no run or switch to take.
        return None
    if stage == 'run':
        # A wild battle the game lets the player leave, not a trainer's, and never from a foe a catch rule wants
        # (CatchWatch.wanted): a lost shiny or legendary is gone, and more time in a stuck battle is not.
        return policy._run(s) if s.in_battle == 1 and not policy.catch_watch.wanted else None
    active = mem[W_PLAYER_MON_NUMBER]
    slot = next((index for index, member in enumerate(s.party) if index != active and member.hp), None)
    if slot is None:
        return None
    return policy._start_shortcut(s, SwitchPokemon(slot), ('switch', slot, policy.battle_key, policy.turns),
                                  'Switch, because the battle is not advancing')
