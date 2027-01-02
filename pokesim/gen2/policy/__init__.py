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
from .. import requests
from ..bank import LABEL, Savings
from ..navigation import Navigator, can_surf
from ..release import free_box
from pokecore.gen2.ram import Memory
from pokecore.gen2.screens import close_pc
from pokecore.shortcuts import current_screen
from pokecore.gen2.state import movement_ignored
from ..world import update as update_world
from ..naming import Naming
from ..menus import (TASKS, Buy, ChangeBox, DayCare, FieldMove, Fly, Forget, Give, Lead, PutAway, Radio, Register,
                     Remedy, Sell, ShowPartner, Storage, StoreOne, Take, Teach, Toss, Use, Vitamins, asks_to_give_up,
                     choose, drop_menu, gives_up, may_lose, restore)
from ..facts import Facts
from .battle import SUBSTATUS_TRANSFORMED, BattlePart, transformed
from .describe import DescribePart
from .errands import ErrandPart
from .items import ItemPart
from .kept_walk import KeptWalk
from .menus import MenuPart
from .navigation import NavigationPart
from .reads import Reads
from . import still
from .state import SAVE_VERSION, Goal, Saved
from .storage import StoragePart
from .story import StoryPart

__all__ = ['Goal', 'Memory', 'Policy', 'SAVE_VERSION', 'SUBSTATUS_TRANSFORMED', 'Saved', 'back_out', 'transformed',
           'update_world']

# Cut, Strength and Whirlpool, which the Move Deleter removes in this order.
DELETED = (15, 70, 250)
# In the order the team learns them.
HM_EVENTS = {15: 'EVENT_GOT_HM01_CUT', 19: 'EVENT_GOT_HM02_FLY', 57: 'EVENT_GOT_HM03_SURF', 70: 'EVENT_GOT_HM04_STRENGTH',
             250: 'EVENT_GOT_HM06_WHIRLPOOL', 127: 'EVENT_GOT_HM07_WATERFALL', FLASH: 'EVENT_GOT_HM05_FLASH'}
MENU_MODES = {Buy: 'Buy supplies', Sell: 'Sell a spare item', Storage: 'Manage Pokémon storage',
              ChangeBox: 'Choose a receiving box', Use: 'Use an item', Register: 'Register the Bicycle',
              ShowPartner: 'Show a Pokémon', DayCare: 'Manage the Day Care partners', Lead: 'Prepare the lead Pokémon',
              Give: 'Give a held item', Take: 'Take a held item', Fly: 'Fly to the next destination',
              FieldMove: 'Use a field move', Radio: 'Tune the radio', Teach: 'Teach a move',
              PutAway: 'Store a spare item in the PC', StoreOne: 'Store one copy of a full stack in the PC',
              Toss: 'Toss a spare item', Vitamins: 'Give vitamins to the Pokémon in training', Savings: LABEL}


def back_out(policy):
    """Back out of a screen that stopped changing, with only B on every third recovery. Returns the recovery level."""
    policy.backouts += 1
    goal = policy.goal
    policy.backed_out = (policy.screen(), 'screen unchanged', None if goal is None else goal.key)
    level = 1 if policy.recoveries % 3 == 0 else 2
    policy.recover(level)
    return level


class Policy(MenuPart, DescribePart, StoryPart, StoragePart, ErrandPart, NavigationPart, ItemPart, BattlePart, protocol.Policy):
    name = 'strategic'
    # The emulator sets its progress_events.GoalWatch here.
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
        # The last step backed out of a screen no plan owns. The emulator takes no checkpoint then, as it
        # would bring the run back into that screen.
        self.backing_out = False
        self.goal = None
        from ...planning.errand import Trip
        from ..errands import Heal, Shop
        self.heal, self.shop, self.trip = Heal(), Shop(), Trip()
        # The step's journey pick, the pick of the step before, and whether this step reached the errand decision.
        self.pick = self.under = None
        self.decided = False
        self.menu = None
        self.talk_key, self.talk_frames = None, 0
        self.storage_pick = None
        self.completed = {}
        self.collection = {'target': None}
        # Store.attach replaces these two with the adventure's own.
        from ...planning.losses import Losses
        self.losses = Losses()
        from ...runtime.supervision import Tables
        self.monitor_tables = Tables(clock=lambda: self.clock)
        # Owned one-time encounters that a walking return brought back for another capture.
        self.returned = set()
        # The species just caught as a present for a linked game, until the journal took it (presents.py).
        self.present_caught = None
        from ...pcvalue import VisitTeam
        self.visit_team = VisitTeam()
        self.shop_offers = set()
        self.demand = {}
        # The extra shinies linked adventures would take (pcvalue.Inputs.wanted). Never saved.
        self.wanted_shinies = frozenset()
        self.naming = Naming(seed)
        self.learning = False
        self.refusals = {}
        # Refused shortcuts by key: the PlayClock frame each may be tried again, who asked (MenuPart.block), and
        # the block last counted (MenuPart.charge).
        self.blocked = {}
        self.refused_by = {}
        self.counted = {}
        # The PlayClock frames the last search read charged to the running hunt, and the frame of that read.
        self.charged = self.search_clock = None
        # The PlayClock frame of the latest decision.
        self.clock = 0
        from ..turns import Turns
        self.turns = Turns()
        # The emulator replaces these two with the store's. Locked and offered partners are never released, and
        # the Pokémon of linked adventures' trainers may be.
        self.trade_preferences = dict
        self.trade_partners = frozenset
        self.release_cache = (None, None)
        self.facts = Facts()
        self.refused_in_row = 0
        self.result_ref = None
        self.recoveries = 0
        # Back-outs of a screen that stopped changing, and the (screen, cause, goal key) of the last one.
        self.backouts, self.backed_out = 0, None
        self.stranded = 0
        self.rescue = deque()
        # The emulator reads the next three: why the wild shiny in this battle cannot be caught, whether it can
        # end the battle itself, and the run presses so far.
        self.shiny_missed = None
        self.shiny_can_leave = False
        self.runs = 0
        from ...policies.catch_watch import CatchWatch, gen2_balls
        self.catch_watch = CatchWatch(gen2_balls(data.items), lambda snapshot, memory: snapshot.enemy_hp,
                                      lambda species: data.species.get(species, {}).get('name', str(species)),
                                      lambda: self.running_hunt())
        # The battle a blackout lost, since the battle mode clears before the blackout shows.
        from ...planning.losses import LastBattle
        self.last_battle = LastBattle()
        # A missing entry was left uncaught because the PC was full.
        self.boxes_full = False
        # Failed run attempts in this battle, whether one is under way, and counts over the whole run.
        self.flee_tries, self.fleeing = 0, False
        self.flees = Counter()
        # The PlayClock frame the battle began on, and the end frames of the Throw blocks set since.
        self.battle_began, self.throw_blocks = 0, set()
        from ...runtime.battle_still import BattleStill
        self.battle_still = BattleStill()
        self.failure = None
        self.menu_ref, self.menu_steps = None, 0
        self.partner_move = None
        self.interaction = None
        self.puzzle_cache = {}
        self.memory = None
        self.sp = None
        self.reads = None
        self.resetting_puzzle = None
        # The dark map Flash was last offered on.
        self.flash_map = None
        self.unreachable_waits = 0
        self.ballot = None
        self.pipeline_pick = None
        # The offers ``goal`` and ``pick`` ran under.
        self.goal_offer = None
        self.pick_offer = None
        self.kept_walk = KeptWalk()
        # The (source, goal key) of the last decision's pick, for the stuck guard.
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
            ladder_record=getattr(self, 'ladder_record', None), turns=self.turns.to_dict()).to_dict()

    def load_state_dict(self, state):
        from ..gamecorner import Coins, Prize, Slots
        from ..npc_trades import Trade
        from ..turns import Turns
        self.catch_watch.reset()
        self.battle_began, self.throw_blocks = None, set()
        saved = Saved.read(state)
        if saved is None:
            self.on_restore()
            return
        if saved.starter is not None:
            self.starter = saved.starter
        if saved.rng is not None:
            # JSON turned the generator's tuples into lists.
            def tuples(value):
                return tuple(tuples(item) for item in value) if isinstance(value, (list, tuple)) else value
            self.rng.setstate(tuples(saved.rng))
        self.completed = saved.completed
        self.collection = saved.collection
        # Older saves kept a League run for its own sake here. It ends like one for prize money.
        started = self.collection.pop('league_loop', None)
        if started is not None:
            self.collection.setdefault('funding', started)
        # Adopted only when the run has none, as a reload keeps its own, newer tables.
        if saved.progress_clock is not None:
            self.monitor_tables.adopt(saved.progress, saved.progress_clock)
        from ..standdown import migrate
        migrate(self, saved.decisions)
        from ..kinds import adopt
        adopt(self.collection)
        # An older save counts the linked adventures that ask, where one copy serves them all.
        self.demand = {int(key): 1 for key in saved.demand}
        self.decisions = saved.decisions
        self.ladder_record = saved.ladder_record
        self.turns = Turns(saved.turns)
        self.naming.load_state_dict(saved.naming)
        self.learning = saved.learning
        self.partner_move = saved.partner_move
        menu = saved.menu
        kinds = {**TASKS, **{task.__name__: task for task in (Trade, Coins, Prize, Slots, Savings)}}
        self.menu = restore(kinds[menu['kind']], menu['state']) if menu and menu.get('kind') in kinds else None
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
        """Drop every half-finished plan and back out of unknown screens: level 1 with B, level 2 with a seeded
        mix of buttons for a screen B cannot leave."""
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
        self.failure = reason
        self.recover(1)

    def take_failure(self):
        failure, self.failure = self.failure, None
        return failure

    def screen(self):
        """pokecore's name for the current screen, or None before the first decision. ``self.memory`` is
        ``PolicyContext.mem``, not the ``Memory`` wrapper a step builds over it."""
        return None if self.memory is None else current_screen(self.memory, self.data.game)

    def hunt_runs(self):
        from ..kinds import runs
        return runs(self.collection)

    def new_navigator(self):
        objects = self.nav.objects
        self.nav = Navigator(self.data)
        self.nav.objects = objects

    def on_restore(self):
        self.new_navigator()
        self.goal = self.under = self.pick = self.goal_offer = self.pick_offer = self.picked = None
        self.ladder_pick = None
        self.trip.end()
        self.rescue.clear()

    def step(self, ctx):
        """The one action of a decision. ``ctx.sp`` is the CPU stack pointer, which Core's PC lists need to
        press through a <CONT> name, and ``ctx.clock`` the PlayClock frame."""
        snapshot = ctx.snapshot
        self.clock = ctx.clock
        self.under, self.pick, self.decided = self.pick, None, False
        self.ballot = self.pipeline_pick = None
        try:
            action = self._step(snapshot, ctx.mem, ctx.sp)
        finally:
            # The emulator changes memory before the next decision.
            self.reads = None
        ballot = self.ballot
        if self.trip.goal is not None and not self.decided and self.goal is self.pick and not snapshot.in_battle:
            # An errand under way stays the goal through menus and talks until the next errand decision.
            self.goal = self.trip.resume(ballot)
        if ballot is not None:
            # Only the offer the step ends with writes.
            ballot.commit()
            running = self.goal_offer = ballot.running
            self.picked = None if running is None else (running.source, running.key)
            if self.goal is not None:
                self.pipeline_pick = ballot.decision.record()
        self.ballot = None
        return [action]

    def _step(self, snapshot, memory, sp=None):
        self.memory, self.sp = memory, sp
        self.reads = Reads(memory, self.data.game)
        self._observe(snapshot, memory)
        mem = Memory(memory, self.data)
        mem.sp = sp
        action = (requests.stop_evolution(self, snapshot) or self._first_screen(snapshot, mem)
                  or self._facility(snapshot, mem) or self._stray_menu(snapshot) or self._battle_menu(snapshot, mem))
        if action:
            return action
        if snapshot.in_battle:
            self.mode = 'battle'
            return still.watch(self, snapshot, mem, self.battle(snapshot, mem))
        return self._overworld(snapshot, memory, mem)

    def _observe(self, snapshot, memory):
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
        requests.observe(self, snapshot)
        self.catch_watch.observe(snapshot, memory)
        self.backing_out = False
        self.shiny_missed = None
        lost = self.last_battle.observe(snapshot)
        from .. import red
        red.observe(self, snapshot, lost)
        red.note_win(self, snapshot, Memory(memory, self.data))
        if getattr(snapshot, 'all_fainted', False):
            self.note_boss_loss(snapshot, lost)
        if not snapshot.in_battle:
            self.flee_tries, self.fleeing = 0, False
            self.battle_began, self.throw_blocks = None, set()
            self.battle_still.left()
        elif self.battle_began is None:
            self.battle_began = self.clock

    def _first_screen(self, snapshot, mem):
        """The answer to a screen that comes before all play."""
        if asks_to_give_up(self.menu, snapshot):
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
        """The answer of the Bug-Catching Contest, the Battle Tower or a place visited for fun, while one runs."""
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
        from ..sights import control as look
        button = look(self, snapshot, mem)
        if button:
            return Action(None, 0, 12) if button == 'wait' else Action(button, 6, 26)
        return None

    def _stray_menu(self, snapshot):
        """The B that closes a menu no task opened."""
        text = snapshot.text
        if self.menu is not None or snapshot.in_battle:
            return None
        pc = any(words in text for words in ('TURN OFF', 'CHANGE BOX', 'Choose a'))
        if pc and self.constant(snapshot).endswith('POKECENTER_1F'):
            self.mode, self.backing_out = 'Close the PC', True
            return Action(close_pc(snapshot.tiles, text) if 'TURN OFF' in text else 'b', 8, 36)
        # The second is a team of the Hall of Fame, left open by a visit that ran out of time.
        if 'CANCEL' in text or '-Time Famer' in text or 'PACK' in text and 'SAVE' in text or 'Teach ' in text and 'POKéMON?' in text:
            self.mode, self.backing_out = 'Close a menu', True
            return Action('b', 8, 28)
        return None

    def _battle_menu(self, snapshot, mem):
        """The next press of a running battle shortcut. Remedies also run outside battle."""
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
        from ..swarms import follow
        follow(self, snapshot, memory)
        # Textboxes cover the bottom six rows.
        box = '┌' in snapshot.tiles[12]
        talking = box or snapshot.script_running
        if not talking:
            self.talk_key, self.talk_frames = None, 0
        if self.menu or box:
            self.kept_walk.walk = None
        # A script holds the pad while it runs and while it waits, as when a trainer walks up.
        self.nav.observe(snapshot, interrupted=movement_ignored(memory, self.data.game) is not None)
        if self.resetting_puzzle is not None and self.resetting_puzzle != snapshot.map:
            self.resetting_puzzle = None
        starting = self.goal is not None and self.battle_starting(snapshot)
        journey_goal = self._pick_goal(snapshot, mem, talking, starting)
        action = self._open_menu(snapshot, mem) if self.menu else self._question(snapshot)
        if action:
            return action
        if talking:
            return self._talk(snapshot, mem, starting)
        if self._team_step(snapshot):
            return Action(None, 0, 24)
        return self._travel(snapshot, memory, mem, journey_goal)

    def _plan_goal(self, snapshot, mem, ballot, kept, offered):
        """The goal ``kept`` from the last step, whose offer is ``offered``, or what the plan says when that is None."""
        if kept is None:
            goal = self.journey(snapshot, mem)
            self.kept_walk.answered(self, snapshot, mem, goal)
            return goal
        if offered is not None and offered.goal is kept:
            return ballot.resume(offered)
        return ballot.offer(kept, 'current', self.story_candidate(kept, 'current'))

    def _pick_goal(self, snapshot, mem, talking, starting):
        """Set the goal of the step and return the journey goal behind any errand."""
        # An errand on the way, as over a door, takes the goal's place for its steps.
        releasing = any(goal is not None and goal.key == 'collection_release' for goal in (self.goal, self.under))
        # From here on a goal is set only through the ballot. A site writes its state only when its goal is picked (rule A).
        from ..pipeline import Ballot
        self.ballot = ballot = Ballot()
        # A release or an in-game trade cannot be undone, so the plan is asked at every press that could end in one.
        held = self.menu if gives_up(self.menu) else None
        release = self.release_goal(snapshot, mem, True) if releasing else None
        goes_on = not may_lose(self.menu, snapshot) and (self.menu or talking or self.kept_walk.goes_on(self, snapshot, mem, release))
        kept = self.goal if starting else self.under if goes_on else None
        offered = self.goal_offer if starting else self.pick_offer
        # A release goes before whatever the plan says, so the plan is not asked while one is under way.
        if not release:
            self.goal = self._plan_goal(snapshot, mem, ballot, kept, offered)
        if not releasing:
            release = self.release_goal(snapshot, mem)
        if release:
            self.goal = ballot.errand(release, 'release')
        journey_goal = self.goal
        if held is not None:
            # An open release or trade ends or backs out before the plan replaces it.
            self.menu = held
        self.pick, self.pick_offer = self.goal, ballot.running
        return journey_goal

    def _open_menu(self, snapshot, mem):
        if isinstance(self.menu, Storage) and (self.menu.box_full or 'BOX is full' in snapshot.text):
            box = free_box(snapshot)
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
        # A talk on the way to the nurse runs under the heal, so one trip stays one goal.
        if not starting and self.errand_allowed(snapshot, mem):
            heal, _ = self.heal.offer(self, snapshot)
            if heal:
                self.goal = self.ballot.errand(heal, 'talk_heal')
        return Action('b' if self.talk_progress(snapshot) else self.unknown_yes_no(snapshot) or 'a', 8, 36)

    def _start(self, task, snapshot):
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
            return bool(self.league_items(snapshot) or self.field_cure(snapshot, league=True))
        if self.collection.get('tower') or self.collection.get('contest'):
            return False
        from ..champion_shop import use as champion_use
        from ..vitamins import offer as vitamins
        return (self._start(champion_use(self, snapshot), snapshot) or self._start(vitamins(self, snapshot), snapshot)
                or bool(self.field_cure(snapshot)))

    def _wants_iron_tail(self, snapshot):
        """The lead has only Normal and Grass attacks and can learn the machine in the bag."""
        lead = snapshot.party[0] if snapshot.party else None
        return bool(lead and not lead.egg and snapshot.badges & 128 and self.data.items['TM23'] in dict(snapshot.items)
                    and 231 in self.data.species[lead.species]['machines']
                    and all(self.data.moves.get(move, {}).get('type', 0) in (0, 22) for move in lead.moves))

    def _teach_field_move(self, snapshot):
        """Teach the next field move, or set the errand that makes it possible. True when a lesson starts."""
        if any(self.collection.get(key) for key in ('tower', 'contest', 'time_capsule_restore')):
            return False
        # The deletable moves come last, so a freed slot goes to the move it was freed for.
        deleting = 'ice_path' in self.completed
        moves = sorted(HM_EVENTS, key=lambda move: move == FLASH or move in DELETED) if deleting else HM_EVENTS
        ace = ace_slot(snapshot.party, self.move_power)
        for move in moves:
            if not snapshot.event(HM_EVENTS[move]) or any(move in mon.moves for mon in snapshot.party):
                continue
            able = [i for i, mon in enumerate(snapshot.party)
                    if not mon.egg and move in self.data.species[mon.species]['machines']]
            # Flash only lights a cave and is never forgotten, so it never takes one of the ace's slots.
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
        """Set the errand that lets the team learn ``move``: a trip for a partner, or the Move Deleter for one of
        the ``able`` slots. True when the later moves wait for it."""
        if not able and move in FETCHED and not self.no_room(snapshot):
            partner = self.partner_goal(snapshot, move, shore=move)
            if partner is not None:
                def commit():
                    self.partner_move = move
                self.goal = self.ballot.errand(partner, 'partner', commit=commit)
                return True
        # A dark cave is walkable without Flash. Deleting one deletable move for another only trades them.
        if not able or not deleting or move == FLASH or move in DELETED:
            return False
        goal = self.person(snapshot, f'delete_hm_{able[0]}', f'Make room for {self.data.moves[move]["name"]}',
                           'MOVE_DELETERS_HOUSE', 'MoveDeleter')
        if goal is not None:
            self.goal = self.ballot.errand(goal, 'delete_hm')
        return True

    def _pick_errand(self, snapshot, mem, empty):
        """Put the heal or the shop trip before the goal when due. ``empty`` says the goal has no ball left."""
        errand, shops, commit = (self._due_errand(snapshot, empty) if self.errand_allowed(snapshot, mem)
                                 else (None, False, None))
        self.trip.end()
        if errand is not None:
            self.goal = self.ballot.errand(errand, 'shop' if shops else 'heal', commit=commit)
            if self.goal is errand:
                self.trip.start(errand, self.ballot.running)

    def _due_errand(self, snapshot, empty):
        """The trip due now, whether it shops, and what it writes once picked."""
        heal, _ = self.heal.offer(self, snapshot)
        # A heal that waits for a route does not hide the shop from an empty hunt.
        waits = bool(empty and heal) and self.no_route_waiting(heal)
        if (heal and not waits or self.goal.key in
                {'collection_coin_case', 'collection_coins', 'collection_prize', 'collection_slots'}):
            return heal, False, None
        trip, commit = self.shop.offer(self, snapshot, **({'empty': True} if empty else {}))
        return (heal, False, None) if trip is None else (trip, True, commit)

    def _leave_dead_route(self, snapshot, memory, journey_goal):
        """Leave a goal that found no route lately: an errand gives way, and any other goal looks around."""
        if self.trip.goal is not None and not self.no_route_waiting(journey_goal):
            self.goal = self.ballot.park(self.trip.goal) or journey_goal
            self.trip.end()
        if not self.no_route_waiting(self.goal):
            return None
        self.decided = True
        self.mode = 'finding another approach'
        path = self.nav.explore(snapshot, memory, surf=can_surf(snapshot))
        return self.walk(snapshot, memory, path) if path else Action(None, 0, 24)

    def _toward(self, goal, snapshot, memory, surf):
        return self.nav.toward(snapshot, self.data.map_ids[goal.map_name], [(goal.x, goal.y)], memory, surf=surf)

    def _travel(self, snapshot, memory, mem, journey_goal):
        # A hunt with no ball it may throw goes on only as a trip to buy balls.
        hunt = empty_hunt(self, snapshot, self.goal)
        # The story needs its field-move partner, so that trip fishes on when no trip buys balls.
        fishing = self.goal.key == 'fish_surf' and no_ball(self, snapshot, None)
        empty = bool(hunt or fishing and self.shop.restocks(self, snapshot))
        self._pick_errand(snapshot, mem, empty)
        if self.no_route_waiting(self.goal):
            action = self._leave_dead_route(snapshot, memory, journey_goal)
            if action:
                return action
        self.decided = True
        if hunt and empty_hunt(self, snapshot, self.goal):
            # No trip buys balls after all. The next decision reads the note and runs other work.
            from ..collection import note_empty
            note_empty(self, snapshot, self.goal)
            self.mode = 'waiting for balls to hunt with'
            return Action(None, 0, 24)
        # A marathon is run on foot, but the way to its starting line may Fly and Surf.
        from ..marathon import racing
        running = self.goal.key == 'collection_marathon' and racing(self)
        from ..flight import shortcut
        flight = None if running else shortcut(self, snapshot, mem, self.data.map_ids[self.goal.map_name])
        if flight and self.allowed(flight, snapshot):
            self.menu = flight
            self.mode = 'Fly to the next destination'
            return Action(None, 0, 24)
        return self._walk_to_goal(snapshot, memory, mem, journey_goal, surf=not running and can_surf(snapshot),
                                  stays=empty and bool(hunt or self.goal is self.trip.goal), fishing=fishing)

    def _walk_to_goal(self, snapshot, memory, mem, journey_goal, surf, stays, fishing):
        """The next step to the goal. ``stays``: a goal with no path does not give way. ``fishing``: a partner
        trip fishes with no ball."""
        path = self._toward(self.goal, snapshot, memory, surf)
        fallback = (self._toward(journey_goal, snapshot, memory, surf)
                    if path is None and self.goal is not journey_goal else None)
        if fallback is not None:
            if stays:
                # The hunt with no ball must not walk in the errand's place.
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
        """Park goals that cannot be reached until one can, down to the journey goal, whose path is ``fallback``."""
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
        box = free_box(snapshot) if snapshot.box_counts[active] == 20 else None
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
