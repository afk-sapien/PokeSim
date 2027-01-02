"""Cartridge menu operations for Gold, Silver and Crystal.

Most tasks run a Core shortcut machine one input per policy step. Core has no shortcut for the radio, the
Day Care and showing a Pokémon to a person.
"""
from dataclasses import KW_ONLY, dataclass, field, fields
import re

from pokecore.gen2.screens import choose, menu_label
from pokecore.shortcuts import (BuyItem, ChangeBox as CoreChangeBox, ChooseMove, DeleteMove, DepositItem, DepositPokemon,
                                    Done, FieldMove as CoreFieldMove, GiveItem, LearnMove, RegisterItem, ReleasePokemon,
                                    ReorderParty, RunAway, SellItem, SwitchPokemon, TakeItem, TossItem, UseItem,
                                    WithdrawPokemon, current_screen)
from pokecore.shortcuts.machine import BACKABLE
from pokecore.shortcuts.waits import input_wait
from pokecore.state import read_registered_item

from ..planning.ledger import FIELD_MOVES
from ..runtime.ledger import pokemon_key

# A menu task that needs more steps than this is lost. It ends and the stuck path takes over.
MAX_STEPS = 600
RADIO_MAX_STEPS = 300
# A place on the radio's dial with no station.
SILENCE = 46
# A slot session is hundreds of rounds.
SLOT_MAX_STEPS = 12000
# Up to ten each of five vitamins.
VITAMIN_MAX_STEPS = 3000
# Screens before Continue. No menu exists there, so a task ends and leaves the screen alone.
PRE_GAME = ('title', 'main_menu')


def core_ui(mem, battle=False):
    """Observation hints for a Core machine. A traded nickname holding <CONT> starts a wait in a Bill's PC
    list that only the stack pointer shows."""
    sp = getattr(mem, 'sp', None)
    if sp is None:
        return None
    return {'sp': sp, 'input_wait': input_wait(mem.memory, sp)} if battle else {'sp': sp}


def asks_yes_no(rows):
    """Whether a YES and NO box above the text box waits for an answer."""
    yes = next((i for i, row in enumerate(rows[:11]) if menu_label(row) == 'YES'), None)
    return yes is not None and menu_label(rows[yes + 1]) == 'NO' and '▶' in rows[yes] + rows[yes + 1]


def tracked(task, snapshot):
    """Return the party member a slot task works on, or None once that member has left its slot.

    A slot index outlives checkpoints, trades and reorders, so the first step records who holds the slot.
    Without that the task could act on a different Pokémon.
    """
    if not 0 <= task.slot < len(snapshot.party):
        return None
    mon = snapshot.party[task.slot]
    key = pokemon_key(mon)
    if task.member is None:
        task.member = key
    return mon if task.member == key else None


def pick_party(mem, slot):
    """The button toward party member ``slot`` in the open party list, 'a' once the cursor is on it."""
    cursor = mem.byte('wMenuCursorY') - 1
    return 'a' if cursor == slot else 'down' if cursor < slot else 'up'


@dataclass
class Radio:
    """Tune to ``knob`` and listen until the Poké Flute plays, or until the ``bit`` of a show is set, as in
    wDailyFlags2.7. After a show the dial goes on to SILENCE, or its music would play on."""
    phase: str = 'open'
    steps: int = 0
    exit_steps: int = 0
    knob: int = 78
    bit: str = ''

    def step(self, snapshot, mem):
        self.steps += 1
        if self.steps > RADIO_MAX_STEPS:
            return None
        rows, text = snapshot.tiles, snapshot.text
        if self.phase == 'open':
            if 'GEAR' in text:
                action = choose(rows, 'GEAR')
                if action == 'a':
                    self.phase = 'tune'
                return action or 'wait'
            return 'start'
        if self.phase == 'tune':
            return self._tune(mem)
        if self.phase == 'listen':
            self._listen(mem)
            return 'wait'
        self.exit_steps += 1
        return 'b' if self.exit_steps < 8 else None

    def _tune(self, mem):
        if mem.byte('wPokegearCard') != 3:
            return 'right'
        knob = mem.byte('wRadioTuningKnob')
        if knob == self.knob:
            self.phase = 'exit' if knob == SILENCE else 'listen'
            return 'wait'
        return 'up' if knob < self.knob else 'down'

    def _listen(self, mem):
        name, _, bit = self.bit.partition('.')
        if bit and mem.byte(name) >> int(bit) & 1:
            self.phase, self.knob = 'tune', SILENCE
        elif not bit and mem.byte('wMapMusic') == 0x40:
            self.phase = 'exit'


@dataclass
class DayCare:
    parent: int
    slot: int | None = None
    steps: int = 0
    exit_steps: int = 0
    member: str | None = None

    def step(self, snapshot, mem):
        self.steps += 1
        done = (snapshot.daycare[self.parent] is None) == (self.slot is None)
        # The man's Odd Egg can take the last party slot, and then he gives no partner back.
        done = done or (len(snapshot.party) >= 6 if self.slot is None else tracked(self, snapshot) is None)
        if done or self.exit_steps or self.steps > 240:
            self.exit_steps += 1
            return 'b' if self.exit_steps < 8 else None
        if self.slot is not None and 'CANCEL' in snapshot.text and 'Choose a POKéMON' in snapshot.text:
            return pick_party(mem, self.slot)
        return choose(snapshot.tiles, 'YES', exact=True) or 'a'


@dataclass
class ShowPartner:
    slot: int
    event: str
    steps: int = 0
    exit_steps: int = 0
    member: str | None = None

    def step(self, snapshot, mem):
        self.steps += 1
        if snapshot.event(self.event) or self.exit_steps or self.steps > 240 or tracked(self, snapshot) is None:
            self.exit_steps += 1
            return 'b' if self.exit_steps < 8 else None
        if 'CANCEL' in snapshot.text and '/' in snapshot.text:
            return pick_party(mem, self.slot)
        return choose(snapshot.tiles, 'YES', exact=True) or 'a'


def restore(cls, state):
    """Rebuild a saved task, ignoring fields an older version of the task kept."""
    names = {field.name for field in fields(cls)}
    return cls(**{key: value for key, value in state.items() if key in names})


# The in-game Fly map names of fly points whose map has another name.
FLY_NAMES = {'Route 10 North': 'ROUTE 10', 'Route 23': 'INDIGO PLATEAU', 'Silver Cave Outside': 'SILVER CAVE'}


def fly_name(data, index):
    name = data.maps[data.fly_points[index]['map']]['name']
    return FLY_NAMES.get(name, name.upper())


@dataclass
class CoreTask:
    """Drive one Core shortcut machine from the policy's per-step loop.

    Only the dataclass fields are saved, so the machine is rebuilt after a checkpoint restore. ``finished``
    guards against repeating an effect that already happened. ``leave`` presses B back to the overworld.
    """
    _: KW_ONLY
    phase: str = 'start'
    steps: int = 0
    exit_steps: int = 0
    # The project that asked for this task (training.ask).
    asked_by: str | None = field(default=None, compare=False)

    battle = False
    # Screens the machine starts from. None lets the machine open the menus itself.
    start = None
    leave = False
    # A Bill's PC task gets the stack pointer (core_ui).
    pc_list = False

    def build(self, snapshot):
        raise NotImplementedError

    def finished(self, snapshot):
        return False

    def after(self, done):
        """Called once with the machine's Done."""

    def approach(self, screen):
        if self.start is None:
            if screen in ('pc', 'mart', 'menu', 'yes_no', 'players_pc'):
                return 'b'
            return None
        if screen in BACKABLE or screen == 'yes_no':
            return 'b'
        return 'a'

    def step(self, snapshot, mem):
        self.steps += 1
        if self.phase == 'exit':
            return self.exit(mem)
        machine = getattr(self, 'machine', None)
        if machine is None:
            if self.steps > MAX_STEPS or self.finished(snapshot):
                return self.end(mem)
            version = snapshot.data.game
            screen = current_screen(mem.memory, version)
            if screen in PRE_GAME:
                return None
            if self.start is None or screen not in self.start:
                button = self.approach(screen)
                if button and self.steps < 60:
                    return button
            machine = self.machine = self.build(snapshot)
            if machine is None:
                return self.end(mem)
        battle = bool(snapshot.in_battle)
        action = machine.step(mem.memory, core_ui(mem, battle) if self.pc_list or battle else None)
        if isinstance(action, Done):
            self.result = action
            self.after(action)
            return self.end(mem)
        return 'wait' if action is None else action

    def end(self, mem):
        if self.leave:
            self.phase = 'exit'
            return 'wait'
        return None

    def exit(self, mem):
        """Press B until the overworld shows on two steps in a row. A task that gives a Pokémon up has no step
        limit, since the talk code's A could answer YES to a question left open."""
        self.exit_steps += 1
        screen = current_screen(mem.memory, mem.data.game)
        if screen in PRE_GAME:
            return None
        resting = screen == 'overworld'
        self.clear = getattr(self, 'clear', 0) + 1 if resting else 0
        if self.clear >= 2 or self.exit_steps > 40 and not gives_up(self):
            return None
        return 'wait' if resting else 'b'

    def back_out(self):
        """Leave every menu with B, which answers NO to a question on the way."""
        self.phase = 'exit'

    def key(self):
        """What the task asks for, so a refused request is not repeated at once."""
        return (type(self).__name__, *(getattr(self, field.name) for field in fields(self) if not field.kw_only
                                       and field.name not in ('initial', 'initial_count', 'member', 'box_full')
                                       and isinstance(getattr(self, field.name), (int, str))))

    @staticmethod
    def options(snapshot):
        return {'version': snapshot.data.game}


@dataclass
class Teach(CoreTask):
    move: int
    slot: int
    replace_move: int | None = None
    member: str | None = None

    def finished(self, snapshot):
        mon = tracked(self, snapshot)
        return mon is None or self.move in mon.moves

    def build(self, snapshot):
        data = snapshot.data
        key = data.moves[self.move].get('constant', data.moves[self.move]['name'].upper().replace(' ', '_'))
        item = data.items.get('TM_' + key, data.items.get('HM_' + key))
        if item is None:
            return None
        mon = snapshot.party[self.slot]
        forget = None
        if all(mon.moves):
            forget = min(range(4), key=lambda i: 999 if mon.moves[i] in FIELD_MOVES
                         else data.moves.get(mon.moves[i], {}).get('power', 0))
            if self.replace_move in mon.moves and self.replace_move not in FIELD_MOVES:
                forget = mon.moves.index(self.replace_move)
        return UseItem(item, self.slot, forget_move=forget, **self.options(snapshot))


@dataclass
class Buy(CoreTask):
    item: int
    amount: int
    initial: int

    start = ('mart',)
    leave = True

    def finished(self, snapshot):
        return dict(snapshot.items).get(self.item, 0) > self.initial

    def build(self, snapshot):
        from .store_stock import price as store_price
        price = store_price(snapshot.data, self.item)
        amount = min(self.amount, snapshot.money // price if price else self.amount, 99 - self.initial)
        return BuyItem(self.item, amount, **self.options(snapshot)) if amount > 0 else None


@dataclass
class Sell(CoreTask):
    item: int
    initial: int

    start = ('mart',)
    leave = True

    def finished(self, snapshot):
        return dict(snapshot.items).get(self.item, 0) < self.initial

    def build(self, snapshot):
        return SellItem(self.item, 1, **self.options(snapshot))


@dataclass
class PutAway(CoreTask):
    """Store every copy of a bag item in the player's PC, which frees its pocket entry."""
    item: int
    initial: int

    start = ('pc', 'players_pc')
    leave = True

    def finished(self, snapshot):
        return dict(snapshot.items).get(self.item, 0) < self.initial

    def build(self, snapshot):
        return DepositItem(self.item, self.initial, **self.options(snapshot))


@dataclass
class StoreOne(CoreTask):
    """Store one copy of a full stack in the player's PC, so the bag takes back the copy a give hands back.

    ``initial`` is the copies over all the item's entries at the start."""
    item: int
    initial: int

    start = ('pc', 'players_pc')
    leave = True

    def finished(self, snapshot):
        return sum(count for entry, count in snapshot.items if entry == self.item) < self.initial

    def build(self, snapshot):
        return DepositItem(self.item, 1, **self.options(snapshot))


@dataclass
class Toss(CoreTask):
    """Toss every copy of a bag item, for when the item PC has no room left."""
    item: int
    initial: int

    def finished(self, snapshot):
        return dict(snapshot.items).get(self.item, 0) < self.initial

    def build(self, snapshot):
        return TossItem(self.item, self.initial, **self.options(snapshot))


@dataclass
class Use(CoreTask):
    item: int

    def finished(self, snapshot):
        return self.item not in dict(snapshot.items)

    def build(self, snapshot):
        return UseItem(self.item, **self.options(snapshot))


@dataclass
class Register(CoreTask):
    """Register a key item to SELECT. One press then uses it from the overworld with no message."""
    item: int

    def step(self, snapshot, mem):
        if getattr(self, 'machine', None) is None and registered(mem.memory, mem.data) == self.item:
            return self.end(mem)
        return super().step(snapshot, mem)

    def build(self, snapshot):
        return RegisterItem(self.item, **self.options(snapshot))


def registered(memory, data):
    return read_registered_item(memory, data.game)


@dataclass
class UseOn(CoreTask):
    item: int
    slot: int
    initial: int
    move: int | None = None
    member: str | None = None

    def finished(self, snapshot):
        return dict(snapshot.items).get(self.item, 0) < self.initial or tracked(self, snapshot) is None

    def build(self, snapshot):
        # A level gained from a Rare Candy never replaces a planned move.
        return UseItem(self.item, self.slot, self.move, forget_move='keep', **self.options(snapshot))


@dataclass
class Storage(CoreTask):
    operation: str
    slot: int
    initial_count: int
    box_full: bool = False

    start = ('pc', 'bills_pc')
    leave = True
    pc_list = True

    def finished(self, snapshot):
        return len(snapshot.party) != self.initial_count

    def build(self, snapshot):
        shortcut = DepositPokemon if self.operation == 'DEPOSIT' else WithdrawPokemon
        return shortcut(self.slot, **self.options(snapshot))

    def after(self, done):
        # The policy changes to a box with room and starts the deposit again.
        self.box_full = not done.completed and 'box is full' in done.outcome.lower()


def block_key(task, box):
    """The key a refusal of ``task`` is blocked under (policy.menus). A withdrawal's slot means nothing
    without its box, so the key names the box."""
    key = task.key() if hasattr(task, 'key') else (type(task).__name__,)
    return (*key, box) if isinstance(task, Storage) and task.operation != 'DEPOSIT' else key


@dataclass
class Remedy(CoreTask):
    item: int
    slot: int
    initial: int
    member: str | None = None

    battle = True

    def finished(self, snapshot):
        return dict(snapshot.items).get(self.item, 0) < self.initial or tracked(self, snapshot) is None

    def build(self, snapshot):
        return UseItem(self.item, self.slot, **self.options(snapshot))


class UseInBag(UseItem):
    """A use that ends in the bag, where the next one starts."""

    def resting(self, obs, seen):
        return obs.screen == 'bag' or super().resting(obs, seen)


@dataclass
class Vitamins(CoreTask):
    """Give a party member all the vitamins it can take in one visit to the bag (vitamins.py)."""
    slot: int
    member: str | None = None
    # Copies given by item name, for the journal.
    given: dict = field(default_factory=dict)
    told: bool = field(default=False, kw_only=True)

    leave = True

    @property
    def use(self):
        return getattr(self, 'machine', None)

    def key(self):
        return (*super().key(), sum(self.given.values()))

    def build(self, snapshot):
        from .vitamins import following
        mon = tracked(self, snapshot)
        self.name = mon and following(snapshot, mon)
        return UseInBag(snapshot.data.items[self.name], self.slot, **self.options(snapshot)) if self.name else None

    def after(self, done):
        if done.completed:
            self.given[self.name] = self.given.get(self.name, 0) + 1

    def end(self, mem):
        if getattr(self, 'machine', None) is not None and self.result.completed:
            self.machine, self.steps = None, 0
            return 'wait'
        return super().end(mem)


@dataclass
class Lead(CoreTask):
    slot: int
    identity: tuple
    # Keyword only, since ``key`` names what was asked before either was read.
    species: int | None = field(default=None, kw_only=True)
    experience: int | None = field(default=None, kw_only=True)

    def finished(self, snapshot):
        # A deposit or trade may have moved the Pokémon from its old slot.
        wanted = (self.identity[0], tuple(self.identity[1]))
        slots = [i for i, mon in enumerate(snapshot.party) if (mon.trainer_id, tuple(mon.dvs)) == wanted]
        # Party members can share a trainer and DVs. The species and the experience tell them apart.
        for name in ('species', 'experience'):
            if getattr(self, name) is None and self.slot in slots:
                setattr(self, name, getattr(snapshot.party[self.slot], name, None))
            value = getattr(self, name)
            slots = [i for i in slots if value is None or getattr(snapshot.party[i], name, None) == value]
        # Twins at level 100 differ in none of these, so the slot asked for stays as long as one of them is in it.
        if slots and self.slot not in slots:
            self.slot = slots[0]
        return not slots or self.slot == 0

    def build(self, snapshot):
        return ReorderParty(self.slot, 0, **self.options(snapshot))


@dataclass
class FieldMove(CoreTask):
    slot: int
    label: str
    member: str | None = None

    def finished(self, snapshot):
        return tracked(self, snapshot) is None

    def build(self, snapshot):
        return CoreFieldMove(self.label, self.slot, **self.options(snapshot))


@dataclass
class Fly(CoreTask):
    slot: int
    target: int
    origin: int
    destination: int
    member: str | None = None

    def finished(self, snapshot):
        return snapshot.map == self.destination or tracked(self, snapshot) is None

    def build(self, snapshot):
        return CoreFieldMove('FLY', self.slot, fly_name(snapshot.data, self.target), **self.options(snapshot))


@dataclass
class Give(CoreTask):
    item: int
    slot: int
    member: str | None = None

    def finished(self, snapshot):
        mon = tracked(self, snapshot)
        return mon is None or mon.held_item == self.item

    def build(self, snapshot):
        return GiveItem(self.item, self.slot, swap=True, **self.options(snapshot))


@dataclass
class Take(CoreTask):
    slot: int
    member: str | None = None

    def finished(self, snapshot):
        mon = tracked(self, snapshot)
        return mon is None or not mon.held_item

    def approach(self, screen):
        # A withdrawal leaves the PC's closing text up, and the machine only starts from the overworld.
        return 'b' if screen == 'dialogue' else super().approach(screen)

    def build(self, snapshot):
        return TakeItem(self.slot, **self.options(snapshot))


@dataclass
class Throw(CoreTask):
    item: int

    battle = True

    def build(self, snapshot):
        # 'caller' hands the nickname prompt back to the policy.
        from ..nicknames import configured_pool
        return UseItem(self.item, nickname='caller' if configured_pool() else 'no', **self.options(snapshot))


@dataclass
class ChangeBox(CoreTask):
    """Make ``box`` the current box through BILL's PC. The game saves as part of the change."""
    box: int

    start = ('pc', 'bills_pc')
    leave = True
    pc_list = True

    def finished(self, snapshot):
        return snapshot.active_box == self.box

    def build(self, snapshot):
        return CoreChangeBox(self.box, **self.options(snapshot))


@dataclass
class Release(CoreTask):
    """Let the spare at ``position`` of the open box go through BILL's PC. Releasing is permanent.

    Core releases whoever is in the slot, so the task ends without input unless it is ``member``.
    """
    box: int
    position: int
    member: list | None = None

    start = ('pc', 'bills_pc')
    leave = True
    pc_list = True

    def spare(self, snapshot):
        mon = next((mon for mon in snapshot.stored if mon.box == self.box and mon.position == self.position), None)
        return mon is not None and not mon.egg and [mon.species, mon.trainer_id, list(mon.dvs)] == self.member

    def giving_up(self, snapshot):
        """Whether the spare can still be let go by this task's next press."""
        return self.phase != 'exit' and self.spare(snapshot)

    def finished(self, snapshot):
        return snapshot.active_box != self.box or not self.spare(snapshot)

    def build(self, snapshot):
        return ReleasePokemon(self.position, allow_release=True, **self.options(snapshot))


def gives_up(menu):
    """Whether ``menu`` ends in a Pokémon given up for good."""
    from .npc_trades import Trade
    return isinstance(menu, (Release, Trade))


# The PC's "Release PKMN?", whose PK and MN tiles read as spaces, and the end of every in-game trader's
# question. The PC menu's own entry is RELEASE in capitals.
RELEASE_QUESTION = re.compile(r'\bRelease\W*$')
TRADE_QUESTION = re.compile(r'\btrade it for my\b')


def asks_release(snapshot):
    return any(RELEASE_QUESTION.search(row) for row in snapshot.tiles)


def may_lose(menu, snapshot):
    """Whether the next press of ``menu`` can give its Pokémon up for good. Only YES at its question ends a release."""
    return gives_up(menu) and menu.giving_up(snapshot) and (not isinstance(menu, Release) or asks_release(snapshot))


def asks_to_give_up(menu, snapshot):
    """Whether the screen asks to release or trade away a Pokémon and ``menu`` is not the task that asked.

    A load, a resume or a person can leave such a question open with no task, and A at it answers YES.
    """
    from .npc_trades import Trade
    if asks_release(snapshot):
        return not isinstance(menu, Release)
    return (TRADE_QUESTION.search(re.sub(r'\W+', ' ', ' '.join(snapshot.tiles))) is not None
            and not isinstance(menu, Trade))


def drop_menu(policy):
    """Let go of the policy's menu task. One that gives a Pokémon up backs out with B, since another press at
    its open question could answer YES."""
    if gives_up(getattr(policy, 'menu', None)):
        policy.menu.back_out()
    else:
        policy.menu = None


@dataclass
class Forget(CoreTask):
    """Have the Move Deleter remove ``move`` from the party member in ``slot``. Start at its greeting."""
    slot: int
    move: int
    member: str | None = None

    start = ('dialogue', 'yes_no')

    def approach(self, screen):
        # The greeting is still opening after the A press that started the task.
        return 'wait'

    def finished(self, snapshot):
        mon = tracked(self, snapshot)
        return mon is None or self.move not in mon.moves

    def build(self, snapshot):
        mon = snapshot.party[self.slot]
        return DeleteMove(self.slot, mon.moves.index(self.move), **self.options(snapshot))


@dataclass
class Learn(CoreTask):
    """Answer a level-up learn-a-new-move prompt in battle. ``forget`` is a move slot or 'keep'."""
    forget: int | str

    battle = True

    def build(self, snapshot):
        return LearnMove(self.forget, **self.options(snapshot))


@dataclass
class Send(CoreTask):
    """Send out a party member in battle, from the battle menu or the forced party screen."""
    slot: int

    battle = True

    def build(self, snapshot):
        return SwitchPokemon(self.slot, **self.options(snapshot))


@dataclass
class Attack(CoreTask):
    slot: int

    battle = True

    def approach(self, screen):
        # The battle menu reads as dialogue while it draws. ChooseMove refuses there.
        return 'wait' if screen in ('dialogue', 'transition') else None

    def build(self, snapshot):
        return ChooseMove(self.slot, **self.options(snapshot))


@dataclass
class Flee(CoreTask):
    battle = True

    def build(self, snapshot):
        return RunAway(**self.options(snapshot))


TASKS = {cls.__name__: cls for cls in (Teach, Buy, Sell, PutAway, StoreOne, Toss, Use, Register, UseOn, Storage, Remedy, Lead, FieldMove, Fly, Give, Take,
                                       Throw, Send, Attack, Flee, Forget, ChangeBox, Release, Learn, Radio, DayCare, ShowPartner,
                                       Vitamins)}
