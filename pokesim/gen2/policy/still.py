"""Gold, Silver and Crystal's side of the battle backstop (runtime/battle_still.py): what a turn changes, and how
each stage of the escalation is taken."""
from __future__ import annotations

from ...runtime.policy import Action
from ..menus import Send


def turn_key(snapshot, reads):
    """What a turn changes, from the decision's battle reads and the bag: a ball thrown or an item used is a turn
    even when the foe's move changes nothing."""
    battle = reads.battle
    return (battle.player_slot, getattr(snapshot, 'items', None),
            *(None if side is None else (side.species, side.hp, tuple(side.pp), side.status)
              for side in (battle.player, battle.enemy)))


def watch(policy, snapshot, mem, action):
    """``action``, the input the battle step chose, or the next stage's once one input repeated
    BATTLE_STILL_INPUTS times since a turn last passed."""
    if action is None:
        return action
    fired = policy.battle_still.watch(turn_key(snapshot, policy.reads), action.button,
                                      lambda stage: escalate(policy, snapshot, mem, stage))
    if fired is None:
        return action
    stage, taken = fired
    policy.mode = f'Battle not advancing: {stage}'
    return taken


def escalate(policy, snapshot, mem, stage):
    """The input that takes ``stage`` now, or None when it cannot be taken in this battle. The plan that chose
    the repeated input did not move the battle, so its shortcut is dropped first."""
    policy.menu = None
    battle = policy.reads.battle
    if stage in ('b', 'a'):
        return Action(stage, 8, 24)
    if stage == 'run':
        from .battle import NO_ESCAPE
        # Never from a foe a catch rule wants (CatchWatch.wanted): a lost shiny or legendary is gone, and more
        # time in a stuck battle is not.
        if (snapshot.in_battle != 1 or battle.trapped or battle.battle_type in NO_ESCAPE
                or policy.catch_watch.wanted):
            return None
        return policy.run_away(snapshot, mem)
    active = battle.player_slot
    slot = next((index for index, mon in enumerate(snapshot.party)
                 if index != active and mon.hp and not mon.egg), None)
    return None if slot is None else policy.battle_task(Send(slot), snapshot, mem)
