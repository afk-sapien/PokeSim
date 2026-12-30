"""Run the policy's menu tasks and count the shortcuts the game refuses."""
from __future__ import annotations

from ...runtime.supervision import REFUSED_SHORTCUT
from ..menus import (MAX_STEPS, RADIO_MAX_STEPS, SLOT_MAX_STEPS, VITAMIN_MAX_STEPS, Buy, Release, Remedy, Storage, block_key,
                     drop_menu)


class MenuPart:
    MENU_STEP_LIMIT = MAX_STEPS
    MENU_STEP_LIMITS = {'Radio': RADIO_MAX_STEPS, 'Slots': SLOT_MAX_STEPS, 'Vitamins': VITAMIN_MAX_STEPS}

    def menu_step(self, snapshot, mem):
        menu = self.menu
        name = type(menu).__name__
        if menu is not self.menu_ref:
            self.menu_ref, self.menu_steps = menu, 0
            box = getattr(snapshot, 'active_box', None)
            if (hasattr(menu, 'key') and getattr(menu, 'phase', None) != 'exit'
                    and self.blocked.get(block_key(menu, box), -1) > self.clock):
                self.refused(f'The game keeps refusing the {name} shortcut')
                drop_menu(self)
                if self.menu is not menu:
                    return None
        # A release or trade gives a Pokémon up for good, so it is checked before every press, the confirming one too.
        from ..release import may_release, note_let_go
        if (isinstance(menu, Release) and menu.giving_up(snapshot)
                and not may_release(self, snapshot, menu.box, menu.position)):
            self.block(menu, getattr(snapshot, 'active_box', None))
            menu.back_out()
            self.refused('A release chose a Pokémon the PC values keep')
        note_let_go(self, snapshot, menu)
        from ..npc_trades import Trade, kept_back
        if isinstance(menu, Trade) and kept_back(self, snapshot, menu):
            menu.back_out()
        self.menu_steps += 1
        limit = self.MENU_STEP_LIMITS.get(name, self.MENU_STEP_LIMIT)
        if self.menu_steps > limit:
            self.fail(f'The {name} menu task made no progress after {limit} steps')
            if self.menu is not menu:
                return None
            self.menu_steps = 0
        button = menu.step(snapshot, mem)
        failure = getattr(menu, 'failure', '')
        if failure:
            self.fail(failure)
            return None
        result = getattr(menu, 'result', None)
        if result is not None and menu is not self.result_ref:
            self.result_ref = menu
            if result.completed:
                self.refused_in_row = 0
                from ..errands import BUY_KEY, buys_ball
                if isinstance(menu, Buy) and buys_ball(self.data, menu.item):
                    from ..standdown import forget
                    forget(self, BUY_KEY)
            elif getattr(menu, 'battle', False) and not isinstance(menu, Remedy) and not snapshot.in_battle:
                pass  # The battle ended under the shortcut, which is no refusal.
            elif not getattr(menu, 'box_full', False):
                self.block(menu, getattr(snapshot, 'active_box', None))
                self.refused(f'The game keeps refusing the {name} shortcut')
                if self.menu is not menu:
                    return None
        return button

    def block(self, menu, box):
        """Block the refused shortcut for a minute and note who asked, so it counts only against that errand."""
        key = block_key(menu, box)
        self.blocked[key] = REFUSED_SHORTCUT.until(self.clock)
        self.refused_by[key] = getattr(menu, 'asked_by', None)
        if len(self.blocked) > 64:
            self.blocked = {key: frame for key, frame in self.blocked.items() if frame > self.clock}
            self.refused_by = {key: who for key, who in self.refused_by.items() if key in self.blocked}
            self.counted = {key: frame for key, frame in self.counted.items() if key in self.blocked}

    def charge(self, key):
        """Whether the refusal that blocks ``key`` is not counted yet. A block is known by the frame it ends on, so
        a step replayed from a restored save never counts it again."""
        until = self.blocked.get(key)
        if until is None or self.counted.get(key) == until:
            return False
        self.counted[key] = until
        return True

    REFUSAL_LIMIT = 20

    @staticmethod
    def task_key(menu):
        key = getattr(menu, 'key', None)
        return key() if key else (type(menu).__name__,)

    def hunt_casts(self, menu):
        """Whether ``menu`` is the running hunt's own rod, Headbutt or Rock Smash, which the hunt's budget counts."""
        from ..collection import hunt_casts
        return hunt_casts(self, menu)

    def allowed(self, task, snapshot):
        """Whether the shortcut is not blocked and its PC list can reach the slot. Without the stack pointer a
        nickname holding a text command can stop Bill's PC list."""
        if getattr(self, 'sp', None) is None and self.unlisted_box(task, snapshot):
            return False
        return self.blocked.get(block_key(task, getattr(snapshot, 'active_box', None)), -1) <= self.clock

    @staticmethod
    def unlisted_box(task, snapshot):
        from ...pc_list import gen2_unlisted_boxes
        if isinstance(task, Release):
            box = task.box
        elif isinstance(task, Storage) and task.operation != 'DEPOSIT':
            box = getattr(snapshot, 'active_box', None)
        else:
            return False
        return box in gen2_unlisted_boxes(getattr(snapshot, 'stored', ()))

    def refused(self, reason):
        """Count a refusal. Many in a row mean the plan keeps asking for something impossible."""
        self.refused_in_row += 1
        if self.refused_in_row > self.REFUSAL_LIMIT:
            self.refused_in_row = 0
            self.fail(reason)
        return None
