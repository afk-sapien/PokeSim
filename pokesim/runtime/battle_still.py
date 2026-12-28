"""The one owner of a battle that is not advancing, in all six games: one input again and again with no turn passing.

Each generation reads what a turn changes into a key (policies/still.py, gen2/policy/still.py). A turn that changes
nothing, such as a Struggle that misses or a status move that fails, reads as no turn, so the bound must sit above
the longest run of one input across such turns in healthy battles.
"""
from __future__ import annotations

import logging
from collections import Counter

log = logging.getLogger(__name__)

# Times one battle input, or a wait, may repeat with no turn passing. Twice the longest run in healthy battles,
# 40 waits in Yellow with battle animations on.
BATTLE_STILL_INPUTS = 80
# A run needs a wild battle the player can leave from a foe no catch rule wants, and a switch another member who
# can fight. A stage that cannot be taken passes to the next. B and A can always be taken.
STAGES = ('b', 'a', 'run', 'switch')


class BattleStill:
    def __init__(self):
        self.key, self.inputs, self.stage = None, Counter(), 0
        # Escalations by stage over the run, for the replay audit, and in the battle being fought, for the log.
        self.fired, self.battle = Counter(), Counter()

    def clear(self):
        self.key, self.stage = None, 0
        self.inputs.clear()

    def left(self):
        """Call on each step out of battle."""
        if self.battle:
            log.info('A battle that was not advancing was left after %d escalations: %s', self.battle.total(),
                     ', '.join(f'{stage} {self.battle[stage]}' for stage in STAGES))
            self.battle.clear()
        self.clear()

    def watch(self, key, button, escalate):
        """None while ``button`` (None for a wait) may go ahead, else ``(stage, taken)``, where ``taken`` is what
        ``escalate(stage)`` returned for the first stage it could take."""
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
