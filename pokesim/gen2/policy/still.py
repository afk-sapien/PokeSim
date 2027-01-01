"""Generation II's side of the battle backstop (runtime/battle_still.py)."""
from __future__ import annotations

from pokecore.gen2.state import park_balls

from ...runtime.policy import Action
from ..menus import Send


def turn_key(snapshot, reads, mem):
    """What a turn changes. The bag and the contest's balls count, as an item used is a turn even when the foe's move
    changes nothing."""
    battle = reads.battle
    return (battle.player_slot, getattr(snapshot, 'items', None), park_balls(mem),
            *(None if side is None else (side.species, side.hp, tuple(side.pp), side.status)
              for side in (battle.player, battle.enemy)))


def watch(policy, snapshot, mem, action):
    """``action``, or the next stage's input once one repeated BATTLE_STILL_INPUTS times with no turn passing."""
    if action is None:
        return action
    fired = policy.battle_still.watch(turn_key(snapshot, policy.reads, mem), action.button,
                                      lambda stage: escalate(policy, snapshot, mem, stage))
    if fired is None:
        return action
    stage, taken = fired
    policy.mode = f'Battle not advancing: {stage}'
    return taken


def escalate(policy, snapshot, mem, stage):
    """The input that takes ``stage`` now, or None when this battle does not allow it."""
    policy.menu = None
    battle = policy.reads.battle
    if stage in ('b', 'a'):
        return Action(stage, 8, 24)
    if stage == 'run':
        from .battle import NO_ESCAPE
        # Never run from a wanted foe: a lost shiny or legendary is gone for good.
        if (snapshot.in_battle != 1 or battle.trapped or battle.battle_type in NO_ESCAPE
                or policy.catch_watch.wanted):
            return None
        return policy.run_away(snapshot, mem)
    active = battle.player_slot
    slot = next((index for index, mon in enumerate(snapshot.party)
                 if index != active and mon.hp and not mon.egg), None)
    return None if slot is None else policy.battle_task(Send(slot), snapshot, mem)
