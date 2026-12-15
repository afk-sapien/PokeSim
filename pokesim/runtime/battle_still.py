"""The one owner of a battle that is not advancing, in all six games: one input again and again with no turn passing.

Each generation reads what a turn changes into a key: the player's party slot, the bag, and each side's species,
HP, PP and status (policies/still.py, gen2/policy/still.py). A turn that changes none of them, such as a Struggle
that misses or a status move that fails, reads as no turn, so the bound must sit above the longest run of one
input across such turns in healthy battles. When one input reaches the bound the battle step escalates in a fixed
order, each generation taking the stage its own way. A battle that escalates logs two lines whatever its length: one
at its first escalation, and its escalations by stage at the first step out of it.
"""
from __future__ import annotations

import logging
from collections import Counter

log = logging.getLogger(__name__)

# Times one battle input may repeat with no turn passing before the battle step escalates. A wait counts as an
# input. The bound is the larger of twice the longest such run in healthy replays and a floor of 10, as
# training.IDLE_WINS was picked. The replays: the six deep speed fixtures, seeds 7 to 9, 216,000 frames each with
# battle animations on and the bound never firing. The longest run was 40 waits with no turn passing, in Yellow
# (Gold 29, Silver 23, Crystal 36, Red 25, Blue 33), so the bound is 80.
BATTLE_STILL_INPUTS = 80
# The escalation, one stage each time an input reaches the bound, then round again: B, A, a run in a wild battle
# the game lets the player leave from a foe no catch rule wants, and a switch to another member who can fight. A
# stage that cannot be taken passes to the next; B and A can always be taken.
STAGES = ('b', 'a', 'run', 'switch')


class BattleStill:
    """Counts each input of a battle since a turn last passed, and escalates when one of them repeats too often."""

    def __init__(self):
        self.key, self.inputs, self.stage = None, Counter(), 0
        # Escalations by stage over the run, for the replay audit, and in the battle being fought, for the log.
        self.fired, self.battle = Counter(), Counter()

    def clear(self):
        """No count and the first stage, as a new battle or a passing turn starts."""
        self.key, self.stage = None, 0
        self.inputs.clear()

    def left(self):
        """Each step out of battle: no count, and once a battle that escalated is left, its escalations logged."""
        if self.battle:
            log.info('A battle that was not advancing was left after %d escalations: %s', self.battle.total(),
                     ', '.join(f'{stage} {self.battle[stage]}' for stage in STAGES))
            self.battle.clear()
        self.clear()

    def watch(self, key, button, escalate):
        """None while ``button`` (None for a wait) may go ahead, or ``(stage, taken)`` once one input repeated
        BATTLE_STILL_INPUTS times since ``key``, what a turn changes, last changed: ``taken`` is what
        ``escalate(stage)`` returned for the first stage in order that it could take."""
        if key != self.key:
            self.clear()
            self.key = key
        button = button or 'wait'
        self.inputs[button] += 1
        if self.inputs[button] < BATTLE_STILL_INPUTS:
            return None
        self.inputs.clear()
        for _ in STAGES:
            stage = STAGES[self.stage % len(STAGES)]
            self.stage += 1
            taken = escalate(stage)
            if taken:
                if not self.battle:
                    log.info('A battle is not advancing: the input %s repeated %d times with no turn passing, so the '
                             'backstop takes %s', button, BATTLE_STILL_INPUTS, stage)
                self.fired[stage] += 1
                self.battle[stage] += 1
                return stage, taken
        return None
