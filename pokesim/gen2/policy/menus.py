"""Run the policy's menu tasks and count the shortcuts the game refuses."""
from __future__ import annotations

from ...runtime.supervision import REFUSED_SHORTCUT
from ..menus import MAX_STEPS, RADIO_MAX_STEPS, SLOT_MAX_STEPS, Release, Remedy, Storage, block_key


def gives_up(menu):
    """Whether ``menu`` is a task that ends in a Pokémon given up for good, a release or an in-game trade."""
    from ..npc_trades import Trade
    return isinstance(menu, (Release, Trade))


def drop_menu(policy):
    """Let go of the policy's menu task. One that gives a Pokémon up stays and backs out, since B answers NO
    and any other press at its open question could answer YES."""
    if gives_up(getattr(policy, 'menu', None)):
        policy.menu.back_out()
    else:
        policy.menu = None


class MenuPart:
    """Menu tasks and refused shortcuts."""

    MENU_STEP_LIMIT = MAX_STEPS
    MENU_STEP_LIMITS = {'Radio': RADIO_MAX_STEPS, 'Slots': SLOT_MAX_STEPS}

    def menu_step(self, snapshot, mem):
        """Run the current menu task, giving up when it takes implausibly many steps."""
        menu = self.menu
        name = type(menu).__name__
        if menu is not self.menu_ref:
            self.menu_ref, self.menu_steps = menu, 0
            box = getattr(snapshot, 'active_box', None)
            if (hasattr(menu, 'key') and getattr(menu, 'phase', None) != 'exit'
                    and self.blocked.get(block_key(menu, box), -1) > self.clock):
                # The game refused this shortcut recently, so it is not tried again yet. One a save caught on its
                # way out still leaves its menus, and a release caught at its question backs out.
                self.refused(f'The game keeps refusing the {name} shortcut')
                drop_menu(self)
                if self.menu is not menu:
                    return None
        # What gives a Pokémon up for good is asked again before every press, the confirming one included,
        # against the plan this step just asked for (_step).
        from ..release import may_release
        if (isinstance(menu, Release) and menu.giving_up(snapshot)
                and not may_release(self, snapshot, menu.box, menu.position)):
            # The one release rule refuses it, as a team member or a Keep, so it waits as a refused shortcut.
            self.block(menu, getattr(snapshot, 'active_box', None))
            menu.back_out()
            self.refused('A release chose a Pokémon the PC values keep')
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
            # A Game Corner task saw its screen stop changing and failed itself.
            self.fail(failure)
            return None
        result = getattr(menu, 'result', None)
        if result is not None and menu is not self.result_ref:
            self.result_ref = menu
            if result.completed:
                self.refused_in_row = 0
            elif getattr(menu, 'battle', False) and not isinstance(menu, Remedy) and not snapshot.in_battle:
                pass  # The battle ended under the shortcut, which is no refusal.
            elif not getattr(menu, 'box_full', False):
                self.block(menu, getattr(snapshot, 'active_box', None))
                self.refused(f'The game keeps refusing the {name} shortcut')
                if self.menu is not menu:
                    return None
        return button

    def block(self, menu, box):
        """Block the refused shortcut ``menu`` for a minute by its key (menus.block_key, ``box`` the one open),
        and note who asked for it (training.ask), so a refusal counts only against the errand that asked."""
        key = block_key(menu, box)
        self.blocked[key] = REFUSED_SHORTCUT.until(self.clock)
        self.refused_by[key] = getattr(menu, 'asked_by', None)
        if len(self.blocked) > 64:
            self.blocked = {key: frame for key, frame in self.blocked.items() if frame > self.clock}
            self.refused_by = {key: who for key, who in self.refused_by.items() if key in self.blocked}
            self.counted = {key: frame for key, frame in self.counted.items() if key in self.blocked}

    def charge(self, key):
        """Whether the refusal that blocks ``key`` is new to a count. Each block counts once, by the frame it ends
        on, so a step replayed from a restored save (whose blocks the live policy keeps) never counts it again."""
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
        """Whether ``menu`` is the running hunt's own cast: its rod, Headbutt or Rock Smash. The invariants leave
        those casts to the hunt's budget."""
        from ..collection import hunt_casts
        return hunt_casts(self, menu)

    def allowed(self, task, snapshot):
        """Whether the game has not refused this shortcut recently, and its PC list can reach the slot.

        Without the stack pointer a nickname holding a text command can stop Bill's PC list, so
        pc_list guards every release and withdrawal in that box.
        """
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
