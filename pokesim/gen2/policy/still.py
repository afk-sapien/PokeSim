"""The one owner of a Generation II battle that is not advancing: one input again and again with no turn passing.

A turn passing is read from what a turn changes: the player's party slot and each side's species, HP, PP and
status. A turn that changes none of them, such as a Struggle that misses or a status move that fails, reads as no
turn, so the bound must sit above the longest run of one input across such turns in healthy battles.
"""
from __future__ import annotations

from collections import Counter

from ...runtime.policy import Action
from ..menus import Send

# Times one battle input may repeat with no turn passing before the battle step escalates. A wait counts as an
# input. The bound is the larger of twice the longest such run in healthy replays and a floor of 10, as
# training.IDLE_WINS was picked. Until those replays are measured it is the floor.
BATTLE_STILL_INPUTS = 10
# The escalation, one stage each time an input reaches the bound, then round again: B, A, a run in a wild battle
# the game lets the player leave, and a switch to another member who can fight. A stage that cannot be taken
# passes to the next.
STAGES = ('b', 'a', 'run', 'switch')


def turn_key(reads):
    """What a turn changes, from the decision's battle reads."""
    battle = reads.battle
    return (battle.player_slot, *(None if side is None else (side.species, side.hp, tuple(side.pp), side.status)
                                  for side in (battle.player, battle.enemy)))


class BattleStill:
    """Counts each input of a battle since a turn last passed, and escalates when one of them repeats too often."""

    def __init__(self):
        self.key, self.inputs, self.stage = None, Counter(), 0
        # Escalations by stage over the run, for the log and the replay audit.
        self.fired = Counter()

    def clear(self):
        """No count and the first stage, as a new battle or a passing turn starts."""
        self.key, self.stage = None, 0
        self.inputs.clear()

    def watch(self, policy, snapshot, mem, action):
        """``action``, the input the battle step chose, or the next stage's once one input repeated
        BATTLE_STILL_INPUTS times since a turn last passed."""
        if action is None:
            return action
        key = turn_key(policy.reads)
        if key != self.key:
            self.clear()
            self.key = key
        button = action.button or 'wait'
        self.inputs[button] += 1
        if self.inputs[button] < BATTLE_STILL_INPUTS:
            return action
        self.inputs.clear()
        # The plan that chose the repeated input did not move the battle, so its shortcut is dropped.
        policy.menu = None
        for _ in STAGES:
            stage = STAGES[self.stage % len(STAGES)]
            self.stage += 1
            escalated = self.escalate(policy, snapshot, mem, stage)
            if escalated:
                self.fired[stage] += 1
                policy.mode = f'Battle not advancing: {stage}'
                return escalated
        return Action('b', 8, 24)

    @staticmethod
    def escalate(policy, snapshot, mem, stage):
        """The input that takes ``stage`` now, or None when it cannot be taken in this battle."""
        battle = policy.reads.battle
        if stage in ('b', 'a'):
            return Action(stage, 8, 24)
        if stage == 'run':
            from .battle import NO_ESCAPE
            if snapshot.in_battle != 1 or battle.trapped or battle.battle_type in NO_ESCAPE:
                return None
            return policy.run_away(snapshot, mem)
        active = battle.player_slot
        slot = next((index for index, mon in enumerate(snapshot.party)
                     if index != active and mon.hp and not mon.egg), None)
        return None if slot is None else policy.battle_task(Send(slot), snapshot, mem)
