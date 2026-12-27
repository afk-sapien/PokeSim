"""Observe and act through cartridge controls for Generation II adventures."""
from __future__ import annotations

from dataclasses import asdict
from collections import Counter, deque
import random

from ...planning.ledger import FIELD_MOVES
from ..flash import FLASH, task as flash_task
from ..field_keep import FETCHED, fetched
from ...planning.losses import ace_slot
from ..ledger import empty_hunt, no_ball
from ...runtime import policy as protocol
from ...runtime.policy import Action
from ..navigation import Navigator
from pokecore.gen2.ram import Memory
from pokecore.shortcuts import current_screen
from pokecore.gen2.state import movement_ignored
from ..world import update as update_world
from ..naming import Naming
from ..menus import (TASKS, Buy, ChangeBox, DayCare, FieldMove, Fly, Forget, Give, Lead, PutAway, Radio, Register,
                     Remedy, Sell, ShowPartner, Storage, StoreOne, Take, Teach, Toss, Use, asks_to_give_up,
                     choose, close_pc, drop_menu, gives_up, restore)
from ..facts import Facts
from .battle import SUBSTATUS_TRANSFORMED, BattlePart, transformed
from .errands import ErrandPart
from .items import ItemPart
from .kept_walk import KeptWalk
from .menus import MenuPart
from .navigation import NavigationPart
from .pins import PinPart
from .reads import Reads
from . import still
from .state import SAVE_VERSION, Goal, Saved
from .storage import StoragePart
from .story import StoryPart

__all__ = ['Goal', 'Memory', 'Policy', 'SAVE_VERSION', 'SUBSTATUS_TRANSFORMED', 'Saved', 'back_out', 'transformed',
           'update_world']

# Cut, Strength and Whirlpool, the field moves the Move Deleter removes, in the order it picks them.
DELETED = (15, 70, 250)
# The event that gives each field move's machine, in the order the team learns them.
HM_EVENTS = {15: 'EVENT_GOT_HM01_CUT', 19: 'EVENT_GOT_HM02_FLY', 57: 'EVENT_GOT_HM03_SURF', 70: 'EVENT_GOT_HM04_STRENGTH',
             250: 'EVENT_GOT_HM06_WHIRLPOOL', 127: 'EVENT_GOT_HM07_WATERFALL', FLASH: 'EVENT_GOT_HM05_FLASH'}
MENU_MODES = {Buy: 'Buy supplies', Sell: 'Sell a spare item', Storage: 'Manage Pokémon storage',
              ChangeBox: 'Choose a receiving box', Use: 'Use an item', Register: 'Register the Bicycle',
              ShowPartner: 'Show a Pokémon', DayCare: 'Manage the Day Care partners', Lead: 'Prepare the lead Pokémon',
              Give: 'Give a held item', Take: 'Take a held item', Fly: 'Fly to the next destination',
              FieldMove: 'Use a field move', Radio: 'Tune the radio', Teach: 'Teach a move',
              PutAway: 'Store a spare item in the PC', StoreOne: 'Store one copy of a full stack in the PC',
              Toss: 'Toss a spare item'}


def back_out(policy):
    """Back out of a screen that stopped changing: B first, then other buttons as well unless the last
    back-out started a new round of three. Notes the screen and goal for the invariant counters
    (pokesim.invariants). Returns the recovery level."""
    policy.backouts += 1
    goal = policy.goal
    policy.backed_out = (policy.screen(), 'screen unchanged', None if goal is None else goal.key)
    level = 1 if policy.recoveries % 3 == 0 else 2
    policy.recover(level)
    return level


class Policy(MenuPart, PinPart, StoryPart, StoragePart, ErrandPart, NavigationPart, ItemPart, BattlePart, protocol.Policy):
    name = 'strategic'
    # The emulator's progress_events.GoalWatch, where a catch kept for an improve reason is noted.
    goal_watch = None

    def __init__(self, data, *, seed=None, starter='random'):
        self.data = data
        self.rng = random.Random(seed)
        self.starter = self.rng.choice(('chikorita', 'cyndaquil', 'totodile')) if starter == 'random' else starter
        if self.starter not in {'chikorita', 'cyndaquil', 'totodile'}:
            raise ValueError('Choose Chikorita, Cyndaquil or Totodile for this cartridge')
        self.nav = Navigator(data)
        self.decisions = 0
        self.mode = 'opening'
        # True while the last step backed out of a screen no plan owns. A checkpoint taken then
        # would bring the run back into that screen, so the emulator skips it.
        self.backing_out = False
        self.goal = None
        # The heal and supply errands (gen2/errands.py), the one the last errand decision picked, the
        # step's journey pick, the pick of the step before, and whether this step reached the errand decision.
        from ...planning.errand import Trip
        from ..errands import Heal, Shop
        self.heal, self.shop, self.trip = Heal(), Shop(), Trip()
        self.pick = self.under = None
        self.decided = False
        self.menu = None
        self.talk_key, self.talk_frames = None, 0
        # The PC chosen last time, kept while it stays among the nearest so equal routes do not flip it.
        self.storage_pick = None
        self.completed = {}
        self.collection = {'target': None}
        # The best fighter level that lost to each boss. Store.attach keeps it in the adventure's store.
        from ...planning.losses import Losses
        self.losses = Losses()
        # The progress monitor's stand-downs and budgets, timed on ``clock``. Store.attach gives the adventure's.
        from ...runtime.supervision import Tables
        self.monitor_tables = Tables(clock=lambda: self.clock)
        # Owned one-time encounters that a walking return brought back for another capture.
        self.returned = set()
        # When each returned legendary's claim was delivered, by dex (return_claims.delivered_at).
        self.returned_at = {}
        # The party seen at this PC visit, so a member deposited at it is no spare (pcvalue.VisitTeam).
        from ...pcvalue import VisitTeam
        self.visit_team = VisitTeam()
        self.shop_offers = set()
        self.demand = {}
        self.naming = Naming(seed)
        self.learning = False
        self.refusals = {}
        # Core shortcuts the game refused, by key, with the PlayClock frame they may be tried again, who asked for
        # each (MenuPart.block), and the block each key's refusal was last counted for (MenuPart.charge). Never saved.
        self.blocked = {}
        self.refused_by = {}
        self.counted = {}
        # The PlayClock frames the last search read charged to the running hunt, for invariants.spare, and the
        # frame of that read (collection.observe_search). Never saved.
        self.charged = self.search_clock = None
        # The PlayClock frame of the latest decision, which the decider passes to step. Never saved.
        self.clock = 0
        # The emulator replaces this with the store's trade preferences. Locked and offered partners are never released.
        self.trade_preferences = dict
        # And this with the store's linked adventure trainer ids (trade/partners.py), whose Pokémon may be released.
        self.trade_partners = frozenset
        self.release_cache = (None, None)
        # Answers derived from the game state, kept until the state they read changes (facts.py). Never saved.
        self.facts = Facts()
        self.refused_in_row = 0
        self.result_ref = None
        self.recoveries = 0
        # Back-outs of a screen that stopped changing, and the screen, cause and goal of the last one
        # (pokesim.invariants).
        self.backouts, self.backed_out = 0, None
        self.stranded = 0
        self.rescue = deque()
        # Why the wild shiny in this battle cannot be caught, read by the emulator for its notice.
        self.shiny_missed = None
        # Whether the wild shiny of the last decision can end the battle itself, read by the emulator for the
        # same notice after the decision's reads are gone.
        self.shiny_can_leave = False
        # Run menu presses so far, read by the emulator to tell a run from a foe that left on its own.
        self.runs = 0
        # The catch lines of a wild battle (policies/catch_watch.py). Never saved.
        from ...policies.catch_watch import CatchWatch, gen2_balls
        self.catch_watch = CatchWatch(gen2_balls(data.items), lambda snapshot, memory: snapshot.enemy_hp,
                                      lambda species: data.species.get(species, {}).get('name', str(species)),
                                      lambda: self.running_hunt())
        # The battle a blackout lost, since the battle mode clears before the blackout shows.
        from ...planning.losses import LastBattle
        self.last_battle = LastBattle()
        # A missing entry was left uncaught because only the upgrade slot was free and nothing may go.
        self.boxes_full = False
        # Run attempts the battle stance made: failed tries in this battle, whether one is under
        # way, and counts over the whole run that the replay audit reads.
        self.flee_tries, self.fleeing = 0, False
        self.flees = Counter()
        # The PlayClock frame the battle under way began on, and the end frames of the Throw blocks set since,
        # which count its refusals (battle.throw_refused). Never saved.
        self.battle_began, self.throw_blocks = 0, set()
        # The one owner of a battle that is not advancing (runtime/battle_still.py). Never saved.
        from ...runtime.battle_still import BattleStill
        self.battle_still = BattleStill()
        self.failure = None
        self.menu_ref, self.menu_steps = None, 0
        self.partner_move = None
        self.interaction = None
        self.puzzle_cache = {}
        self.memory = None
        self.sp = None
        # The battle and screen state of the decision under way, read when first asked. Never saved.
        self.reads = None
        # The next activity a manager set (planning/pin.py). Never saved.
        self.pin = None
        self.resetting_puzzle = None
        # The dark map Flash was last offered on (gen2/flash.py). Never saved.
        self.flash_map = None
        self.unreachable_waits = 0
        # The step's decide pipeline offers (gen2/pipeline.py) and the pipeline's pick for the trace.
        # Never saved.
        self.ballot = None
        self.pipeline_pick = None
        # The offer the goal ran under when a ballot last chose it, which the goal record reads. Never saved.
        self.goal_offer = None
        # The offer ``pick`` ran under, so a kept goal is offered again as it was picked. Never saved.
        self.pick_offer = None
        # When a walk goes on under the plan's last answer (kept_walk.py). Never saved.
        self.kept_walk = KeptWalk()
        # The source and goal key of the last decision's pick, which tells the stuck guard whether the
        # goal that stopped is the collection's and can be set aside. Never saved.
        self.picked = None

    def state_dict(self):
        return Saved(
            starter=self.starter, rng=self.rng.getstate(), completed=self.completed, collection=self.collection,
            demand=self.demand, decisions=self.decisions, naming=self.naming.state_dict(), learning=self.learning,
            partner_move=self.partner_move,
            menu={'kind': type(self.menu).__name__, 'state': asdict(self.menu)} if self.menu else None,
            errands={errand.key: errand.state_dict() for errand in (self.heal, self.shop)},
            interaction=self.interaction, resetting_puzzle=self.resetting_puzzle,
            objects={str(mid): {str(index): point for index, point in objects.items()}
                     for mid, objects in self.nav.objects.items()},
            progress={name: dict(table) for name, table in self.monitor_tables.items() if table},
            progress_clock=self.monitor_tables.now(self.clock),
            ladder_record=getattr(self, 'ladder_record', None)).to_dict()

    def load_state_dict(self, state):
        from ..gamecorner import Coins, Prize, Slots
        from ..npc_trades import Trade
        # A pin belongs to the moment it was set, so it never outlives a load, even of a save it cannot read.
        self.pin = None
        self.catch_watch.reset()
        # A reload may land in another battle, which begins at the next step.
        self.battle_began, self.throw_blocks = None, set()
        saved = Saved.read(state)
        if saved is None:
            self.on_restore()
            return
        if saved.starter is not None:
            self.starter = saved.starter
        if saved.rng is not None:
            # Saved as JSON lists, so the tuples the generator wants are rebuilt.
            def tuples(value):
                return tuple(tuples(item) for item in value) if isinstance(value, (list, tuple)) else value
            self.rng.setstate(tuples(saved.rng))
        self.completed = saved.completed
        self.collection = saved.collection
        # The save's stand-downs only when the run has none, as a reload keeps its own, newer tables.
        if saved.progress_clock is not None:
            self.monitor_tables.adopt(saved.progress, saved.progress_clock)
        from ..standdown import migrate
        migrate(self, saved.decisions)
        from ..kinds import adopt
        adopt(self.collection)
        self.demand = {int(key): value for key, value in saved.demand.items()}
        self.decisions = saved.decisions
        self.ladder_record = saved.ladder_record
        self.naming.load_state_dict(saved.naming)
        self.learning = saved.learning
        self.partner_move = saved.partner_move
        menu = saved.menu
        kinds = {**TASKS, 'Trade': Trade}
        self.menu = restore(kinds[menu['kind']], menu['state']) if menu and menu.get('kind') in kinds else None
        if menu and menu.get('kind') in {'Coins', 'Prize', 'Slots'}:
            self.menu = {'Coins': Coins, 'Prize': Prize, 'Slots': Slots}[menu['kind']](**menu['state'])
        for errand in (self.heal, self.shop):
            errand.load_state_dict(saved.errands.get(errand.key, {}))
        self.interaction = saved.interaction
        self.resetting_puzzle = saved.resetting_puzzle
        if isinstance(self.interaction, list):
            self.interaction = tuple(self.interaction)
        self.nav.objects = {int(mid): {int(index): tuple(point) for index, point in objects.items()}
                            for mid, objects in saved.objects.items()}
        self.on_restore()

    def recover(self, level=1):
        """Drop every half-finished plan and press buttons that back out of unknown screens.

        Level 1 backs out with B. Level 2 mixes in directions and A from a seeded sequence, so a
        screen that B cannot leave still gets explored, and the same trouble gives the same buttons.
        """
        self.recoveries += 1
        drop_menu(self)
        self.interaction = self.pick = None
        self.learning = False
        self.refusals.clear()
        self.new_navigator()
        if self.menu is not None:
            # A release or an in-game trade leaves its own menus with B.
            self.rescue.clear()
        elif level <= 1:
            self.rescue = deque(['b', 'b', 'b'])
        else:
            rng = random.Random(self.recoveries)
            self.rescue = deque(button for _ in range(8)
                                for button in (rng.choice(('up', 'down', 'left', 'right')), 'b', rng.choice(('a', 'b'))))

    def fail(self, reason):
        """A menu task exceeded its step limit. Reset and let the emulator count the failure."""
        self.failure = reason
        self.recover(1)

    def take_failure(self):
        failure, self.failure = self.failure, None
        return failure

    def screen(self):
        """The screen the last decision's memory shows, by pokecore's name, or None before the first decision.
        ``self.memory`` is the host's view of the emulator's memory (``PolicyContext.mem``), not the
        ``Memory`` wrapper a step builds over it."""
        return None if self.memory is None else current_screen(self.memory, self.data.game)

    def hunt_runs(self):
        """The goal runs a search read may have charged, as the state holds them now (invariants.live)."""
        from ..kinds import runs
        return runs(self.collection)

    def new_navigator(self):
        objects = self.nav.objects
        self.nav = Navigator(self.data)
        self.nav.objects = objects

    def on_restore(self):
        """Forget what belongs to the play before a load: the goal, how it was picked and a rescue under way."""
        self.new_navigator()
        self.goal = self.under = self.pick = self.goal_offer = self.pick_offer = self.picked = None
        self.ladder_pick = None
        self.trip.end()
        self.rescue.clear()

    def step(self, ctx):
        """The one action of a decision. ``ctx.sp`` is the CPU stack pointer, which Core's PC lists read
        to press through a <CONT> name, and ``ctx.clock`` the PlayClock frame the policy's waits count."""
        snapshot = ctx.snapshot
        self.clock = ctx.clock
        self.under, self.pick, self.decided = self.pick, None, False
        self.ballot = self.pipeline_pick = None
        try:
            action = self._step(snapshot, ctx.mem, ctx.sp)
        finally:
            # The reads belong to this decision's memory, which the emulator changes before the next one.
            self.reads = None
        ballot = self.ballot
        if self.trip.goal is not None and not self.decided and self.goal is self.pick and not snapshot.in_battle:
            # An errand under way is the goal until the next errand decision ends it. Otherwise each
            # menu, conversation and team step on the way ran under the journey goal behind it. The step
            # has already decided under that goal, so menus read the same goal as before. It is offered again
            # as it was picked, so it is still the enabler of the goal it serves.
            self.goal = self.trip.resume(ballot)
        if ballot is not None:
            # Only the offer the step ends with writes, so an offer a later site overrides leaves nothing.
            ballot.commit()
            running = self.goal_offer = ballot.running
            self.picked = None if running is None else (running.source, running.key)
            if self.goal is not None:
                # The trace's decide record names the pick, its source and the rule that made it.
                self.pipeline_pick = ballot.decision.record()
        # A journey asked for outside a step weighs on a ballot of its own.
        self.ballot = None
        return [action]

    def _step(self, snapshot, memory, sp=None):
        self.memory, self.sp = memory, sp
        self.reads = Reads(memory, self.data.game)
        self._observe(snapshot, memory)
        mem = Memory(memory, self.data)
        mem.sp = sp
        action = (self._first_screen(snapshot, mem) or self._facility(snapshot, mem) or self._stray_menu(snapshot)
                  or self._battle_menu(snapshot, mem))
        if action:
            return action
        if snapshot.in_battle:
            self.mode = 'battle'
            return still.watch(self, snapshot, mem, self.battle(snapshot, mem))
        return self._overworld(snapshot, memory, mem)

    def _observe(self, snapshot, memory):
        """What each part of the policy learns from a read before anything is pressed."""
        self.shiny_can_leave = self.wild_shiny(snapshot) and self.foe_can_leave(self.reads.battle, self.reads.enemy)
        self.decisions += 1
        from ..release import team_keys
        self.visit_team.observe(snapshot.map, team_keys(snapshot.party))
        from ..postgame import observe
        observe(self, snapshot)
        from ..collection import observe_search
        observe_search(self, snapshot)
        from ..training import observe as observe_training
        observe_training(self, snapshot)
        self.catch_watch.observe(snapshot, memory)
        self.backing_out = False
        self.shiny_missed = None
        lost = self.last_battle.observe(snapshot)
        if getattr(snapshot, 'all_fainted', False):
            self.note_boss_loss(snapshot, lost)
        if not snapshot.in_battle:
            self.flee_tries, self.fleeing = 0, False
            self.battle_began, self.throw_blocks = None, set()
            self.battle_still.left()
        elif self.battle_began is None:
            self.battle_began = self.clock

    def _first_screen(self, snapshot, mem):
        """The answer to a screen that comes before all play: a question that ends a task, a rescue under way, the
        puzzle, a name, the credits and the opening."""
        if asks_to_give_up(self.menu, snapshot):
            # Before every other press, and as often as the question comes back.
            self.mode, self.backing_out = 'Close a menu', True
            return Action('b', 8, 36)
        if self.rescue:
            self.mode = 'finding another approach'
            self.backing_out = True
            return Action(self.rescue.popleft(), 8, 24)
        from ..ruins import control
        puzzle = control(snapshot, mem) if snapshot.started and snapshot.valid else None
        if puzzle:
            self.mode = 'Solve the Ruins of Alph picture puzzle'
            return Action(None, 0, 24) if puzzle == 'wait' else Action(puzzle, 6, 24)
        update_world(self.nav.regions, snapshot)
        naming = self.naming.step(snapshot, mem)
        if naming:
            self.mode = 'naming'
            return Action(naming, 6, 18)
        if snapshot.hall_of_fame_count and snapshot.map == self.data.map_ids['HALL_OF_FAME']:
            self.mode = 'Hall of Fame and credits'
            return Action('a', 8, 52)
        if not snapshot.started or self.unloaded(snapshot):
            self.mode = 'opening'
            return Action('start' if self.decisions % 20 == 1 else 'a', 8, 52)
        return None

    def _facility(self, snapshot, mem):
        """The answer of the Bug-Catching Contest or the Battle Tower, while one runs."""
        from ..contest import control as contest_control
        contest_button = contest_control(self, snapshot, mem)
        if contest_button:
            self.mode = 'Catch a Bug-Catching Contest partner'
            return Action(contest_button, 8, 28)
        from ..tower import control as tower_control
        tower_button = tower_control(self, snapshot, mem)
        if tower_button:
            self.mode = 'Choose the Battle Tower challenge'
            return Action(tower_button, 6, 26)
        return None

    def _stray_menu(self, snapshot):
        """The B that closes a menu no task of ours opened."""
        text = snapshot.text
        if self.menu is not None or snapshot.in_battle:
            return None
        pc = any(words in text for words in ('TURN OFF', 'CHANGE BOX', 'Choose a'))
        if pc and self.constant(snapshot).endswith('POKECENTER_1F'):
            self.mode, self.backing_out = 'Close the PC', True
            return Action(close_pc(snapshot) if 'TURN OFF' in text else 'b', 8, 36)
        if 'CANCEL' in text or 'PACK' in text and 'SAVE' in text or 'Teach ' in text and 'POKéMON?' in text:
            self.mode, self.backing_out = 'Close a menu', True
            return Action('b', 8, 28)
        return None

    def _battle_menu(self, snapshot, mem):
        """The next press of a running battle shortcut. Remedies run in and out of battle, and the others end with
        the battle."""
        if not getattr(self.menu, 'battle', False):
            return None
        button = self.menu_step(snapshot, mem)
        if not button:
            self.menu = None
            return None
        self.mode = 'Heal the team' if isinstance(self.menu, Remedy) else 'battle'
        action = Action(None, 0, 24) if button == 'wait' else Action(button, 8, 28)
        return still.watch(self, snapshot, mem, action) if snapshot.in_battle else action

    def _overworld(self, snapshot, memory, mem):
        """The step outside a battle: a menu or a talk to its end, then the team, then the walk to the goal."""
        # Textboxes cover the bottom six rows.
        talking = '┌' in snapshot.tiles[12] or snapshot.script_running
        if not talking:
            self.talk_key, self.talk_frames = None, 0
        # A script holds the pad while it runs and while it waits, as when a trainer walks up.
        self.nav.observe(snapshot, interrupted=movement_ignored(memory, self.data.game) is not None)
        if self.resetting_puzzle is not None and self.resetting_puzzle != snapshot.map:
            self.resetting_puzzle = None
        starting = self.goal is not None and self.battle_starting(snapshot)
        journey_goal = self._pick_goal(snapshot, mem, talking, starting)
        action = self._open_menu(snapshot, mem) if self.menu else self._question(snapshot)
        if action:
            return action
        # Scripted walking is allowed to finish.
        if talking:
            return self._talk(snapshot, mem, starting)
        if self._team_step(snapshot):
            return Action(None, 0, 24)
        return self._travel(snapshot, memory, mem, journey_goal)

    def _pick_goal(self, snapshot, mem, talking, starting):
        """Set the goal of the step and return the journey goal behind any errand."""
        releasing = self.goal is not None and self.goal.key == 'collection_release'
        # Each site that sets the goal from here on offers it on the step's ballot, and the goal is the
        # ballot's pick (gen2/pipeline.py). A site writes its state only when its goal is picked (rule A).
        from ..pipeline import Ballot
        self.ballot = ballot = Ballot()
        # An open menu or a talk runs to its end under the journey goal it began with, and a walk goes on under it
        # until something the plan reads changes. A release or an in-game trade cannot be undone, so until it is
        # done the plan is asked on every step and menu_step reads it fresh.
        held = self.menu if gives_up(self.menu) else None
        giving_up = held is not None and held.giving_up(snapshot)
        goes_on = not giving_up and (self.menu or talking or self.kept_walk.goes_on(self, snapshot, mem))
        kept = self.goal if starting else self.under if goes_on else None
        offered = self.goal_offer if starting else self.pick_offer
        if kept is None:
            self.goal = journey_goal = self.journey(snapshot, mem)
            self.kept_walk.answered(self, snapshot, mem, journey_goal)
        elif offered is not None and offered.goal is kept:
            self.goal = journey_goal = ballot.resume(offered)
        else:
            self.goal = journey_goal = ballot.offer(kept, 'current', self.story_candidate(kept, 'current'))
        release = self.release_goal(snapshot, mem, releasing)
        if release:
            self.goal = journey_goal = ballot.errand(release, 'release')
        if held is not None:
            # The plan never replaces a release or trade that is open. It ends or backs out first.
            self.menu = held
        self.pick, self.pick_offer = self.goal, ballot.running
        return journey_goal

    def _open_menu(self, snapshot, mem):
        """The next press of the running menu task."""
        if isinstance(self.menu, Storage) and (self.menu.box_full or 'BOX is full' in snapshot.text):
            box = next((box for box, count in enumerate(snapshot.box_counts) if count < 20), None)
            if box is not None:
                self.menu = ChangeBox(box)
        button = self.menu_step(snapshot, mem)
        if not button:
            self.menu = None
            return Action(None, 0, 24)
        self.mode = MENU_MODES.get(type(self.menu), 'Manage the team')
        return Action(None, 0, 24) if button == 'wait' else Action(button, 8, 28)

    def _question(self, snapshot):
        """The answer to a question with one right choice."""
        if self.data.game == 'crystal' and snapshot.map == self.data.map_ids['DRAGON_SHRINE']:
            for label in ('Pal', 'Strategy', 'Anybody', 'Love', 'Both'):
                action = choose(snapshot.tiles, label, exact=True)
                if action:
                    return Action(action, 8, 28)
        from ..item_sources import answer as number_answer
        action = number_answer(self, snapshot)
        if action:
            return Action(action, 8, 28)
        if self.goal.key == 'radio_card' and 'YES' in snapshot.text and 'NO' in snapshot.text:
            negative = any(word in snapshot.text for word in ('FLASH', 'CHARMANDER', 'APRIKORN', 'MARIE'))
            return Action(choose(snapshot.tiles, 'NO' if negative else 'YES', exact=True) or 'a', 8, 28)
        return None

    def _talk(self, snapshot, mem, starting):
        self.mode = 'conversation'
        # The nurse and every other talk on the way run under the heal, not the journey goal, so one
        # trip stays one goal and the restore lands inside it.
        if not starting and self.errand_allowed(snapshot, mem):
            heal, _ = self.heal.offer(self, snapshot)
            if heal:
                self.goal = self.ballot.errand(heal, 'talk_heal')
        return Action('b' if self.talk_progress(snapshot) else self.unknown_yes_no(snapshot) or 'a', 8, 36)

    def _start(self, task, snapshot):
        """Open the menu ``task``. A refused one is retried later rather than holding up the journey."""
        if not task or not self.allowed(task, snapshot):
            return False
        self.menu = task
        return True

    def _team_step(self, snapshot):
        """Start the next task that readies the team. True when one starts."""
        if self._start(self.level_lead(snapshot), snapshot) or self._teach_field_move(snapshot):
            return True
        flash = flash_task(self, snapshot)
        if flash is not None:
            self.menu = flash
            return True
        if self._wants_iron_tail(snapshot) and self._start(Teach(231, 0), snapshot):
            return True
        if self.in_league(snapshot):
            return bool(self.league_items(snapshot) or self.remedy(snapshot, cures=True))
        if self.collection.get('tower') or self.collection.get('contest'):
            return False
        from ..champion_shop import use as champion_use
        return self._start(champion_use(self, snapshot), snapshot) or bool(self.field_cure(snapshot))

    def _wants_iron_tail(self, snapshot):
        """The lead has only Normal and Grass attacks and can learn the machine in the bag."""
        lead = snapshot.party[0] if snapshot.party else None
        return bool(lead and not lead.egg and snapshot.badges & 128 and self.data.items['TM23'] in dict(snapshot.items)
                    and 231 in self.data.species[lead.species]['machines']
                    and all(self.data.moves.get(move, {}).get('type', 0) in (0, 22) for move in lead.moves))

    def _teach_field_move(self, snapshot):
        """Teach the next field move no member knows, or set the errand that makes it possible. True when a lesson
        starts."""
        if any(self.collection.get(key) for key in ('tower', 'contest', 'time_capsule_restore')):
            return False
        # The Move Deleter frees a slot only for a move it keeps, so those are taught first and the
        # freed slot goes to the move it was freed for.
        deleting = 'ice_path' in self.completed
        moves = sorted(HM_EVENTS, key=lambda move: move == FLASH or move in DELETED) if deleting else HM_EVENTS
        ace = ace_slot(snapshot.party, self.move_power)
        for move in moves:
            if not snapshot.event(HM_EVENTS[move]) or any(move in mon.moves for mon in snapshot.party):
                continue
            able = [i for i, mon in enumerate(snapshot.party)
                    if not mon.egg and move in self.data.species[mon.species]['machines']]
            # Flash only lights a cave and is never forgotten once known, so it never takes one of the
            # ace's battle slots. A later member that can learn it gets it instead.
            slot = min((i for i in able if not FIELD_MOVES.issuperset(snapshot.party[i].moves)
                        and (move, i) != (FLASH, ace)),
                       key=lambda i: (i == ace, len(FIELD_MOVES.intersection(snapshot.party[i].moves)), i), default=None)
            if slot is None:
                if self._make_room(snapshot, move, able, deleting):
                    return False
            elif self._start(Teach(move, slot), snapshot):
                return True
        return False

    def _make_room(self, snapshot, move, able, deleting):
        """Set the errand that lets the team learn ``move``: the trip for a partner that can, or the visit to the
        Move Deleter for a member that can (``able``). True when the later moves wait for it."""
        if not able and move in FETCHED and not self.no_room(snapshot):
            # The trip fishes on the shore for this move, and the move it is for is written only when
            # the trip runs.
            partner = self.partner_goal(snapshot, move, shore=move)
            if partner is not None:
                def commit():
                    self.partner_move = move
                self.goal = self.ballot.errand(partner, 'partner', commit=commit)
                return True
        # A dark cave is walkable without Flash, so no field move is deleted to make room for it.
        # Nor is one deleted for a move the deleter would remove next, which only trades one for
        # the other.
        if not able or not deleting or move == FLASH or move in DELETED:
            return False
        goal = self.person(snapshot, f'delete_hm_{able[0]}', f'Make room for {self.data.moves[move]["name"]}',
                           'MOVE_DELETERS_HOUSE', 'MoveDeleter')
        if goal is not None:
            self.goal = self.ballot.errand(goal, 'delete_hm')
        return True

    def _pick_errand(self, snapshot, mem, empty):
        """Put the heal or the shop trip before the goal when one is due. ``empty`` says no ball is left for it."""
        errand, shops, commit = (self._due_errand(snapshot, empty) if self.errand_allowed(snapshot, mem)
                                 else (None, False, None))
        self.trip.end()
        if errand is not None:
            self.goal = self.ballot.errand(errand, 'shop' if shops else 'heal', commit=commit)
            if self.goal is errand:
                self.trip.start(errand, self.ballot.running)

    def _due_errand(self, snapshot, empty):
        """The heal or the shop trip due now, whether it shops, and what the trip writes once picked."""
        heal, _ = self.heal.offer(self, snapshot)
        # A heal that waits for a route does not hide the shop from an empty hunt. With no trip to be had
        # it parks (_leave_dead_route), as it does for any other goal.
        waits = bool(empty and heal) and self.no_route_waiting(heal)
        if (heal and not waits or self.goal.key in
                {'collection_coin_case', 'collection_coins', 'collection_prize', 'collection_slots'}):
            return heal, False, None
        trip, commit = self.shop.offer(self, snapshot, **({'empty': True} if empty else {}))
        return (heal, False, None) if trip is None else (trip, True, commit)

    def _leave_dead_route(self, snapshot, memory, journey_goal):
        """A goal that found no route lately (no_route): an errand gives way to what the ballot picks without it,
        and a goal with nothing to run instead looks around rather than walk the same missing route again."""
        if self.trip.goal is not None and not self.no_route_waiting(journey_goal):
            self.goal = self.ballot.park(self.trip.goal) or journey_goal
            self.trip.end()
        if not self.no_route_waiting(self.goal):
            return None
        self.decided = True
        self.mode = 'finding another approach'
        path = self.nav.explore(snapshot, memory, surf=self._surfs(snapshot))
        return self.walk(snapshot, memory, path) if path else Action(None, 0, 24)

    @staticmethod
    def _surfs(snapshot):
        return bool(snapshot.badges & 8) and any(57 in mon.moves for mon in snapshot.party)

    def _toward(self, goal, snapshot, memory, surf):
        return self.nav.toward(snapshot, self.data.map_ids[goal.map_name], [(goal.x, goal.y)], memory, surf=surf)

    def _travel(self, snapshot, memory, mem, journey_goal):
        """Pick the errand on the way, if any, and take the next step to the goal."""
        # A hunt with no ball it may throw goes on only as a trip to buy balls (collection.Rungs.unarmed).
        hunt = empty_hunt(self, snapshot, self.goal)
        # A trip for a field-move partner the story needs fishes on when no trip buys balls.
        fishing = self.goal.key == 'fish_surf' and no_ball(self, snapshot, None)
        empty = bool(hunt or fishing and self.shop.restocks(self, snapshot))
        self._pick_errand(snapshot, mem, empty)
        if self.no_route_waiting(self.goal):
            action = self._leave_dead_route(snapshot, memory, journey_goal)
            if action:
                return action
        self.decided = True
        if hunt and empty_hunt(self, snapshot, self.goal):
            # No trip buys balls after all, so the hunt does not walk. The next decision reads the note and
            # runs other work with that work's own writes.
            from ..collection import note_empty
            note_empty(self, snapshot, self.goal)
            self.mode = 'waiting for balls to hunt with'
            return Action(None, 0, 24)
        # A marathon runner covers the course on foot, so neither Fly nor Surf shortens a leg. The way
        # to the starting line is not timed, and from Kanto it needs both.
        from ..marathon import racing
        running = self.goal.key == 'collection_marathon' and racing(self)
        from ..flight import shortcut
        flight = None if running else shortcut(self, snapshot, mem, self.data.map_ids[self.goal.map_name])
        if flight:
            self.menu = flight
            self.mode = 'Fly to the next destination'
            return Action(None, 0, 24)
        return self._walk_to_goal(snapshot, memory, mem, journey_goal, surf=not running and self._surfs(snapshot),
                                  stays=empty and bool(hunt or self.goal is self.trip.goal), fishing=fishing)

    def _walk_to_goal(self, snapshot, memory, mem, journey_goal, surf, stays, fishing):
        """The next step to the goal. ``stays`` says a goal with no path here gives way to nothing, and ``fishing``
        that a trip for a partner fishes with no ball."""
        path = self._toward(self.goal, snapshot, memory, surf)
        fallback = (self._toward(journey_goal, snapshot, memory, surf)
                    if path is None and self.goal is not journey_goal else None)
        if fallback is not None:
            if stays:
                # The hunt with no ball must not walk in the errand's place. The next decision reads the wait: a
                # heal then no longer hides the shop, and a buy trip lets the hunt stand down.
                return self.no_route(snapshot)
            path = self._give_way(snapshot, memory, journey_goal, fallback, surf)
        waypoint = False
        if path is None:
            path, waypoint = self.detour(snapshot, mem, memory, self.data.map_ids[self.goal.map_name], surf)
        # The goal's arrival reads what its site wrote, so the pick writes now (rule A).
        self.ballot.commit()
        self.mode = ('Fishing for a field-move partner with no ball and no way to buy one'
                     if fishing and self.goal.key == 'fish_surf' else self.goal.label)
        action = self.follow(snapshot, memory, path, waypoint, surf)
        if action:
            if path and not waypoint:
                self.kept_walk.walked(self, snapshot)
            return action
        self.stranded = 0
        return self._arrive(snapshot, memory, surf) if path == [] else Action(None, 0, 24)

    def _give_way(self, snapshot, memory, journey_goal, fallback, surf):
        """A side goal that cannot be reached from here must not hide the main objective. It gives way to what the
        ballot picks without it, and so on down to the journey goal, whose path is ``fallback``."""
        path = None
        while path is None and self.goal is not journey_goal:
            goal = self.ballot.park(self.goal) or journey_goal
            self.goal = journey_goal if goal is self.goal else goal
            path = fallback if self.goal is journey_goal else self._toward(self.goal, snapshot, memory, surf)
        return path

    def _arrive(self, snapshot, memory, surf):
        """What the goal asks for on its own tile."""
        goal = self.goal
        action = self.step_off(snapshot, memory, surf) if goal.key == 'return_from_cable' else None
        if goal.key.startswith('collection_'):
            from ..collection import arrive
            if goal.face and self.reads.ui.facing != goal.face:
                return Action(goal.face, 8, 16)
            button = arrive(self, snapshot)
            if button:
                return Action(None, 0, 24) if button == 'wait' else Action(button, 8, 36)
        action = action or self._use_place(snapshot, goal) or self.shop.act(self, snapshot)
        if action:
            return action
        if goal.face and self.interaction != goal.key:
            self.interaction = goal.key
            return Action(goal.face, 8, 8)
        from ..quests import gift_goal, pressed
        if gift_goal(goal.key):
            # Each press here is a try at the gift, so a gift that never comes is set aside.
            pressed(self, goal.key, goal.map_name)
        return Action('a', 8, 36)

    def _use_place(self, snapshot, goal):
        """The task a goal opens where it stands, or None."""
        if goal.key == 'snorlax' and snapshot.map_music != 0x40:
            self.menu = Radio()
            return Action(None, 0, 24)
        if goal.key.startswith('push_') and snapshot.strength:
            self.nav.issued(snapshot, goal.face)
            return Action(goal.face, 16, 32)
        if self.interaction != goal.key:
            return None
        if goal.key == 'fish_surf':
            self.menu = Use(self.data.items['GOOD_ROD'])
            return Action(None, 0, 24)
        if goal.key == 'storage':
            return self._use_storage(snapshot)
        if goal.key.startswith('delete_hm_'):
            slot = int(goal.key.rsplit('_', 1)[1])
            moves = snapshot.party[slot].moves
            self.menu = Forget(slot, next((move for move in DELETED if move in moves), moves[0]))
            return Action('a', 8, 36)
        return None

    def _use_storage(self, snapshot):
        """Withdraw a stored partner that learns the needed field move, or make room for one."""
        party, active = snapshot.party, snapshot.active_box
        needed = self.needed_move(snapshot)
        partners = [mon for mon in snapshot.stored
                    if not mon.egg and needed in self.data.species[mon.species]['machines']]
        box = (next((i for i, count in enumerate(snapshot.box_counts) if count < 20), None)
               if snapshot.box_counts[active] == 20 else None)
        if len(party) < 6 and partners:
            box = partners[0].box if partners[0].box != active else None
        if box is not None:
            self.menu = ChangeBox(box)
        elif len(party) == 6:
            from ..breeding import put_away_rank
            owned = fetched(snapshot)
            slot = min(range(1, len(party)), key=lambda i:
                       (put_away_rank(self, snapshot, party, party[i], owned),
                        bool(FIELD_MOVES.intersection(party[i].moves)), party[i].egg, party[i].level))
            self.menu = Storage('DEPOSIT', slot, len(party))
        elif partners:
            self.menu = Storage('WITHDRAW', partners[0].position, len(party))
        else:
            return Action('b', 8, 36)
        return Action('a', 8, 36)
