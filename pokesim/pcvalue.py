"""One value score for every Pokémon in the PC, and one rule for making room, in all six games.

When room is needed, the plain spares of no use go first, then the copies one that stays covers (cover), the others by
score (turns), the hard to replace ones (scarce), a covered second shiny or perfect one (hold_prized), and last the
scarce ones no level 100 covers (hold_scarce). With none left, a plain copy beside a level 100 shiny goes (last_resort).
Otherwise some never go (status floor): Keep-locked Pokémon, eggs, the party, the highest trained and every level 100
copy of a species, every legendary, the best and the rarest copy of a species (each Unown letter), and the copies a plan
relies on. Copies a family or a linked adventure needs go late (status kept).

``worth`` is the one worth call (docs/design/goal-system.md, section 5). Every producer must ask it
before it takes a Pokémon. It reads the same rows as a release, with the new copy last.

Each generation's adapter turns its snapshot into ``Entry`` rows, so this module knows nothing about a cartridge.
"""
import math
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property

from pokecore.dvs import is_perfect, is_shiny
from pokecore.gen1 import BOX_CAPACITY

from .rarity import RatingUnavailable, generic

# A score is the sum of the parts a Pokémon earns.
WEIGHTS = {
    'shiny': 900,       # shiny DVs, above the rarest plain DVs
    'rarity': 50,       # each halving of the share of copies that score as well (rarity.py), 800 at the rarest
    'focus': 150,       # the best candidate of an open DV hunt, locked until the hunt ends
    'demand': 50,       # each linked adventure that wishes for the species in trade
    'demand_cap': 100,  # the most trade demand can add
    'legendary': 200,   # a legendary or one-time event Pokémon: it only returns on a long timer, and trades best
    'gift': 80,         # an ordinary gift or fossil: the cartridge gives it once
    'traded': 60,       # traded in from a trainer who is not linked, so it cannot be traded back
    'reward': 0,        # a League reward: the ledger can always deliver another
    'caught': 0,        # caught by the player, or traded from a linked adventure
    'favor': 2,         # Favor shiny or Favor DVs multiplies that part
}
LEGENDARY_DEX = frozenset({144, 145, 146, 150, 151, 243, 244, 245, 249, 250, 251})


def held_origin(dex, *, reward=False, gift=False, stranger=False):
    """The origin a copy of ``dex`` carries in the PC (WEIGHTS). ``stranger`` is a trainer not linked.

    Held copies and copies not held yet must both ask this, or a new copy ranks apart from where the PC
    puts it. A cable arrival's trainer joins the partners (trade/partners.py), so a copy not held yet is
    never a stranger's."""
    if reward:
        return 'reward'
    if dex in LEGENDARY_DEX:
        return 'legendary'
    if gift:
        return 'gift'
    return 'traded' if stranger else 'caught'
# The most copies of a species that hold a stock role, so a breeding plan cannot pin a whole box.
ROLE_COPIES = 2
# Stat experience summed over the five stats.
TRAINED_STAT_EXP = 100000
# The reason of a copy that only its level 100 keeps, which goes only when it is covered (cover).
LEVEL_100 = 'Level 100'
# The reasons of a second legendary and of a second scarce one with no better copy, which a trade may still give (gives).
LEGENDARY, NO_BETTER = 'Legendary', 'No better copy'
# The floors a shiny or perfect copy loses while another one covers it (hold_prized).
LOOSE = ('Best copy', 'Trained', LEVEL_100)
# How many times rarer than the rarest held copy a new copy must be.
RARITY_STEP = 2
# The commonest DVs a hunt can meet, rarity 1 for every species.
WORST_WILD = (0, 0, 0, 0, 0)
LAST_COPY = 'last copy'
UNRATED = 'Not rated'
DEADLOCK = ('The PC is full, and every Pokémon in it is one worth keeping, so none is let go. The game goes on with the '
            'Pokémon in the party.')
TRAINING = 'Training makes room. A Pokémon may go once the one in training reaches its level.'
# No slot is free and nothing may go, so the producer must park.
FULL_LOCKED = 'PC full'
HUNT_BEST, FAMILY = 'Hunt best', 'Family'
# Kept for a linked adventure that lacks the species. It is the copy a trade gives.
SUPPLY = 'For trade'
# Goes only when nothing else may and no place is left (last_resort), so ten of these never stop a game for good.
FROM_FRIEND = 'From a friend'
STORY_FIRST = 'Story first'
PUSHES_OUT, SPARE, UPGRADE_ONLY = 'Pushes out a rarer copy', 'Spare', 'Upgrade slot only'
# The most wild battles a trainee's next level may take at a map's top encounter level. A small gain in
# every battle would otherwise keep a training trip from timing out.
TRAINING_BATTLES = 10


@dataclass(frozen=True)
class Entry:
    """``slot`` is (box, position), None in the party."""
    slot: tuple | None
    group: tuple            # (dex, Unown letter or 0)
    name: str
    level: int
    experience: int = 0
    dvs: tuple = ()         # HP, Attack, Defense, Speed, Special
    stat_exp: tuple = ()
    egg: bool = False
    origin: str = 'caught'  # caught, legendary, gift, traded or reward
    locked: bool = False    # Keep, or set to Never trade
    role: bool = False      # a specific Pokémon a plan relies on
    stock: bool = False     # breeding stock or an offered trade partner, capped at ROLE_COPIES
    requested: str = ''     # 'release' when the owner asked, LAST_COPY when the confirm named the last copy
    record: object = field(default=None, compare=False, hash=False)
    trade: bool = False     # the stock is a trade's give or an offered partner, so it holds a role but no floor
    friend: int = 0         # its place among the newest arrivals from linked adventures, 1 for the oldest (trade/friends.py)
    linked: bool = False    # its trainer is a linked adventure's, so it came in a trade, however long ago

    @property
    def dex(self):
        return self.group[0]


UNOWN = 201


def group(dex, dvs):
    """(dex, Unown letter), or 0 for the letter of any other species and an Unown without DVs."""
    if dex != UNOWN or len(dvs) != 5:
        return (dex, 0)
    attack, defense, speed, special = dvs[1:]
    return (UNOWN, unown_letter((attack << 4 | defense, speed << 4 | special)))


def unown_letter(dvs):
    """Letter number, 1 for A to 26 for Z, from the two DV bytes (pret GetUnownLetter)."""
    first, second = dvs[0], dvs[1]
    value = ((first & 0x60) << 1) | ((first & 0x06) << 3) | ((second & 0x60) >> 3) | ((second & 0x06) >> 1)
    return value // 10 + 1


INCOMING = (-1, 0)  # the slot of a copy not held yet (incoming)


def incoming(dex, name, level, *, dvs=(), stat_exp=(), gift=False, record=None):
    """A copy of ``dex`` not held yet. Every caller must build it here, with the group and origin it carries
    once held, or it ranks apart from where the PC puts it."""
    dvs = tuple(dvs or ())
    return Entry(INCOMING, group(dex, dvs), name, level, dvs=dvs, stat_exp=tuple(stat_exp or ()),
                 origin=held_origin(dex, gift=gift), record=record)


@dataclass(frozen=True)
class Inputs:
    """What the adventure wants. ``demand`` maps a dex number to the copies linked adventures need and
    ``wishes`` to how many want it in trade. ``rarity(dex, dvs)`` gives a rarity or None. ``team`` holds the
    (dex, DVs) of the party as the PC visit began, so a member deposited at this visit is no spare. ``focus``
    holds the dex numbers of open hunts, ``evolutions`` maps a dex number to those it evolves into,
    ``owned`` is the Pokédex, or None to leave family demand out, ``let_go`` is what remember keeps, and ``no_place``
    says the party and every box are full (no_place), so none can be swapped."""
    demand: dict = field(default_factory=dict)
    focus: frozenset = frozenset()
    wishes: Counter = field(default_factory=Counter)
    favor: str | None = None   # 'shiny' or 'dvs'
    rarity: object = generic
    team: frozenset = frozenset()
    evolutions: dict = field(default_factory=dict)
    owned: frozenset | None = None
    hard: dict = field(default_factory=dict)    # hard_to_get
    let_go: dict = field(default_factory=dict)
    no_place: bool = False
    wanted: frozenset = frozenset()    # The (dex, DVs) of the extra shinies linked adventures would take.


def no_place(snapshot):
    """Whether the party and every box are full, so nothing boxed can come out."""
    boxes = getattr(snapshot, 'box_counts', ())
    return bool(boxes) and min(boxes) >= BOX_CAPACITY and len(snapshot.party) >= 6


def group_key(group):
    """The key of ``group`` in Inputs.let_go, a string since a save is JSON."""
    return f'{group[0]}:{group[1]}'


def hard_to_get(wild, leads_to):
    """{dex: 1 or 2} for the species this cartridge has no lasting ``wild`` source of: 1 when a wild one can become
    it, 2 for the rest, such as a gift, a fossil, a prize or a Pokémon that stands on the map once. ``leads_to`` maps
    a species to those it can become."""
    reached, todo = set(wild), list(wild)
    while todo:
        new = set(leads_to.get(todo.pop(), ())) - reached
        reached |= new
        todo += new
    return {dex: 1 if dex in reached else 2 for dex in range(1, 252) if dex not in wild}


@dataclass
class Rated:
    entry: Entry
    score: int
    parts: list
    # floor (never released automatically), kept (needed copy, after every spare) or spare
    status: str = 'spare'
    reason: str = ''
    rarity: float | None = None
    hard: int = 0    # hard_to_get
    covered: bool = False    # A copy that stays unless one covers it (cover), and one does.
    idle: bool = False    # Any copy, a plain spare too, that one covers.
    bar: float | None = None    # The rarity of a copy let go before (remember), None while copies are short.
    last: bool = False    # Goes only when nothing else can (hold_scarce).
    yields: bool = False    # A newest arrival, or a plain copy beside a level 100 shiny (give_way): may be the last_resort.
    needed: bool = False    # A newest arrival the game would keep for itself, such as for an evolution.
    wanted: bool = False    # An extra shiny (extra_shiny) a linked adventure would take.

    @property
    def second(self):
        """Whether it is a shiny or perfect one that may go (hold_prized)."""
        return self.status == 'spare' and bool(prize(self.entry))

    def describe(self):
        """Such as "Score 1238: Rarity 1 in 512 +450, Shiny +900"."""
        parts = ', '.join(f'{label} +{points}' for label, points in self.parts if points)
        head = ('Goes only when nothing else can. ' if self.last else 'Another has its level and is as rare. '
                if self.covered or self.second else f'{self.reason}. ' if self.reason else '')
        return f'{head}Score {self.score}' + (f': {parts}' if parts else '')


def rarity_of(entry, inputs=Inputs()):
    """The share of copies of the family that score at least as well as ``entry``, or None."""
    if len(entry.dvs) != 5 or entry.egg:
        return None
    return inputs.rarity(entry.dex, entry.dvs)


def rarity_points(tail):
    return round(WEIGHTS['rarity'] * math.log2(1 / tail)) if tail else 0


def parts(entry, inputs=Inputs()):
    """[(label, points)]."""
    weight = WEIGHTS
    record = {'dvs': list(entry.dvs)}
    shiny_x = weight['favor'] if inputs.favor == 'shiny' else 1
    dvs_x = weight['favor'] if inputs.favor == 'dvs' else 1
    known = len(entry.dvs) == 5
    rows = []
    if known and is_shiny(record):
        rows.append(('Shiny', weight['shiny'] * shiny_x))
    tail = rarity_of(entry, inputs)
    if tail:
        rows.append((f'Rarity 1 in {round(1 / tail)}', rarity_points(tail) * dvs_x))
    wished = min(weight['demand'] * inputs.wishes.get(entry.dex, 0), weight['demand_cap'])
    if wished:
        rows.append(('Wanted in trade', wished))
    origin = weight.get(entry.origin, 0)
    if origin:
        rows.append(({'gift': 'Gift', 'legendary': 'Legendary', 'traded': 'Traded in'}.get(entry.origin, entry.origin.title()), origin))
    return rows


def _rank(rated):
    # Level only breaks a tie, as between copies whose DVs are not known.
    entry = rated.entry
    return (rated.score, -(rated.rarity or 1), sum(entry.dvs), entry.experience, entry.level)


def leader(rows):
    """The best of the ``rows`` of one species, or None. A plan that relies on a copy makes it no better."""
    return max(rows, default=None, key=lambda row: (
        sum(points for label, points in row.parts if label not in ('Plan role', 'Focus')), *_rank(row)[1:]))


def unfinished(rated):
    """The row of each species' best copy that is still below level 100 while another copy is at 100, the highest
    level last."""
    found = []
    for places in () if rated.unrated else rated.places.values():
        rows = [rated[place] for place in places if not rated[place].entry.egg]
        best = leader(rows)
        if best and best.entry.level < 100 and any(row.entry.level == 100 for row in rows):
            found.append(best)
    return sorted(found, key=lambda row: row.entry.level)


class Rating(list):
    """Rated rows in the order given, with their ``inputs``, which a trade ships to the other adventure
    (trade/worth.py). ``copies`` counts by group and ``held`` by dex number, ``needed`` is copies_needed, and
    ``unrated`` marks a PC no rarity could be read for. ``answers`` holds the last one of each added group (_answer),
    which the next rating takes over."""

    def __init__(self, rows, inputs, copies, needed, held, unrated=False, answers=None):
        super().__init__(last_resort(rows, inputs.no_place))
        self.answers = {} if answers is None else answers
        self.inputs, self.copies, self.needed, self.held, self.unrated = inputs, copies, needed, held, unrated

    @cached_property
    def fullest(self):
        """The copies held by dex number. Each Unown letter keeps its own copies, so only the letter holding
        the most counts."""
        fullest = Counter()
        for (dex, _), count in self.copies.items():
            fullest[dex] = max(fullest[dex], count)
        return fullest

    @cached_property
    def goes_when_full(self):
        """Whether a copy may go once no place at all is left, so the PC gets its place for a swap back."""
        return any(map(may_go, last_resort(self, True)))

    @cached_property
    def finishers(self):
        """The species (dex number) of each of ``unfinished`` that lets another copy go once it is at level 100. A shiny
        covers no plain copy, for one, so its levels free no place."""
        leads = unfinished(self)
        older = [self[place].entry for lead in leads for place in self.places[lead.entry.group] if self[place] is not lead]
        grown = [replace(lead.entry, level=100) for lead in leads]
        rows = self._answer(older + grown, grown, self.needed) if leads else ()
        return frozenset(row.entry.dex for row in rows[:len(older)] if may_go(row))

    @cached_property
    def places(self):
        """{group: row indexes}."""
        places = defaultdict(list)
        for place, row in enumerate(self):
            places[row.entry.group].append(place)
        return places

    def short(self, dex):
        """How many more copies of ``dex`` the PC keeps whatever their rank."""
        return max(0, self.needed(dex) - self.fullest[dex])

    def adding(self, extra):
        """This rating with the ``extra`` rows last. Must equal a full ``rate``. A copy changes only its own
        group and, through family_need, its earlier stages, so only those are rated again."""
        extra = list(extra)
        copies, held = self.copies.copy(), self.held.copy()
        copies.update(entry.group for entry in extra if not entry.egg)
        held.update(entry.dex for entry in extra if not entry.egg)
        needed = copies_needed(held, self.inputs)
        moved = {dex for dex in self.earlier_stages({entry.dex for entry in extra}) if needed(dex) != self.needed(dex)}
        groups = {entry.group for entry in extra}
        places = sorted(place for group, found in self.places.items() if group in groups or group[0] in moved
                        for place in found)
        try:
            if self.unrated:
                raise RatingUnavailable
            fresh = self._answer([self[place].entry for place in places] + extra, extra, needed)
        except RatingUnavailable:
            return rate([row.entry for row in self] + extra, self.inputs)
        rows = [*self, *fresh[len(places):]]
        for place, row in zip(places, fresh):
            rows[place] = row
        return Rating(rows, self.inputs, copies, needed, held)

    def _answer(self, entries, extra, needed):
        """``_rate`` of ``entries`` with the ``extra`` ones last. Each plan asks this for dozens of species, and most of
        them still stand as at the last one."""
        key, wants = tuple(entry.group for entry in extra), [needed(entry.dex) for entry in entries]
        if key in self.answers:
            rated, wanted, inputs, rows = self.answers[key]
            if (rated == entries and wanted == wants and inputs == self.inputs
                    and all(same_record(entry.record, other.record) for entry, other in zip(entries, rated))):
                return rows
        rows = _rate(entries, self.inputs, needed)
        self.answers[key] = entries, wants, self.inputs, rows
        return rows

    @cached_property
    def before(self):
        """{species: those that evolve into it in one step}."""
        before = defaultdict(set)
        for dex, later in self.inputs.evolutions.items():
            for child in later:
                before[child].add(dex)
        return before

    def earlier_stages(self, species):
        """Every species that evolves into one of ``species``, in any number of steps."""
        found, todo = set(), list(species)
        while todo:
            new = self.before.get(todo.pop(), set()) - found
            found |= new
            todo += new
        return found

    def standing(self, entries, inputs, needed):
        """{group: rows} for the groups this rating still holds for. The rows hand out Entry.record, which holds
        more than the value reads, so a changed record counts too."""
        if self.unrated or (inputs.rarity, inputs.favor) != (self.inputs.rarity, self.inputs.favor):
            return {}
        before, now = defaultdict(list), defaultdict(list)
        for row in self:
            if not row.entry.egg:
                before[row.entry.group].append(row)
        for entry in entries:
            if not entry.egg:
                now[entry.group].append(entry)
        wants = lambda inputs, group: (inputs.demand.get(group[0]), inputs.wishes.get(group[0]),  # noqa: E731
                                       group[0] in inputs.focus, inputs.let_go.get(group_key(group)))
        moved = {dex for dex, _ in (inputs.team ^ self.inputs.team) | (inputs.wanted ^ self.inputs.wanted)}
        return {group: before[group] for group, copies in now.items()
                if len(copies) == len(before[group]) and group[0] not in moved and needed(group[0]) == self.needed(group[0])
                and wants(inputs, group) == wants(self.inputs, group)
                and all(same_record(entry.record, row.entry.record) and entry == row.entry
                        for entry, row in zip(copies, before[group]))}


def same_record(record, other):
    """Whether one stands for the other. Generation I builds its records anew for each rating, so equal ones do."""
    return record is other or isinstance(record, dict) and record == other


def rate(entries, inputs=Inputs(), last=None):
    """A Rating of ``entries`` in the order given. ``last`` is an earlier Rating to reuse (standing).

    When ``inputs.rarity`` raises RatingUnavailable, every row is a floor marked UNRATED, so only an owner's
    request may release. The only copy of a species keeps its reason, so a request still needs the last-copy
    confirm."""
    copies = Counter(entry.group for entry in entries if not entry.egg)
    held = Counter(entry.dex for entry in entries if not entry.egg)
    needed = copies_needed(held, inputs)
    try:
        kept, answers = {}, None
        if last is not None:
            kept, answers = {group: iter(rows) for group, rows in last.standing(entries, inputs, needed).items()}, last.answers
        fresh = iter(_rate([entry for entry in entries if entry.egg or entry.group not in kept], inputs, needed))
        return Rating([next(fresh if entry.egg else kept.get(entry.group, fresh)) for entry in entries],
                      inputs, copies, needed, held, answers=answers)
    except RatingUnavailable:
        reason = lambda entry: ('Egg' if entry.egg else 'Keep' if entry.locked else 'In the party' if entry.slot is None  # noqa: E731
                                else 'Only copy' if copies[entry.group] == 1 else UNRATED)
        return Rating([Rated(entry, 0, [], 'floor', reason(entry)) for entry in entries], inputs, copies, needed, held,
                      unrated=True)


def copies_needed(held, inputs=Inputs()):
    """A function from dex number to the copies the PC keeps whatever their rank. ``held`` counts copies by
    dex number. Releases and hunts must both ask it, so a hunt opens only while its battle keeps what it
    meets."""
    family = family_need(held, inputs)
    return lambda dex: max(1, family(dex)) + inputs.demand.get(dex, 0)


def family_need(held, inputs=Inputs()):
    """A function from dex number to the copies kept for the evolution family.

    Each later stage the Pokédex lacks, or a plan asks more copies of, needs one Pokémon of an earlier
    stage. Copies of a held later stage cover the stages after it first, so an Oddish is kept for Bellossom
    once the only Gloom is spoken for by Vileplume. A missing baby keeps no copy of its later stages."""
    if inputs.owned is None or not inputs.evolutions:
        return lambda dex: 0
    above = {}

    def from_above(dex, path=()):
        # What an earlier stage must supply for ``dex`` and every stage after it.
        if dex not in above:
            later = sum(from_above(child, (*path, dex)) for child in inputs.evolutions.get(dex, ())
                        if child not in path and child != dex)
            asked = max(int(dex not in inputs.owned), inputs.demand.get(dex, 0))
            above[dex] = max(0, asked + later - held.get(dex, 0))
        return above[dex]

    return lambda dex: sum(from_above(child, (dex,)) for child in inputs.evolutions.get(dex, ())
                           if child != dex) if dex in held else 0


def trained(entry):
    return sum(entry.stat_exp) >= TRAINED_STAT_EXP


def held_for_good(entry):
    """Whether a trained copy keeps its Trained floor beside one of a higher level."""
    return entry.origin == 'legendary' or shiny(entry)


def trained_floors(copies):
    """The trained ones among ``copies`` of one species that go only when covered: the one with the highest level,
    and any above it. A copy the owner released, offered or locked, or one a plan relies on, may leave the game, so
    it is not the highest while there is another. A trade locks the copy it is about to send."""
    ready = [entry for entry in copies if trained(entry)]
    top = max(ready, default=None, key=lambda entry: (
        not (entry.requested or entry.trade or entry.locked or entry.role),
        entry.level, sum(entry.stat_exp), entry.experience))
    return {entry for entry in ready if entry is top or entry.level > top.level or held_for_good(entry)}


def staying(row):
    """Whether ``row``, a floor for its own value, is sure to stay, so that it can cover another. A shiny covers none,
    since a species keeps its best plain copy too."""
    return row.status == 'floor' and row.reason != 'Plan role' and not shiny(row.entry) and not claimed(row.entry)


def claimed(entry):
    """Whether a person, a trade or a plan may take it away."""
    return bool(entry.locked or entry.requested or entry.friend or entry.stock or entry.role)


def covers(other, row):
    """Whether ``other`` is of the species of ``row``, has at least its level and is at least as rare."""
    return (other is not row and other.entry.group == row.entry.group and other.entry.level >= row.entry.level
            and None not in (other.rarity, row.rarity) and other.rarity <= row.rarity)


def covered_on_arrival(rows):
    """Whether a held copy covers the new one, the last of ``rows``, so it would add nothing to the PC."""
    return any(covers(other, rows[-1]) for other in rows)


def coverable(row, inputs):
    entry = row.entry
    return not (stays(entry, inputs) or claimed(entry) or row.reason == HUNT_BEST or row.rarity is None or prize(entry))


def scarce(row):
    """Whether the plain ``row`` is hard to replace: a gift, a reward, one from a trainer not linked, or one of a species
    no wild one leads to. An in-game trade's trainer is not linked either."""
    return (row.hard == 2 or row.entry.origin in ('gift', 'reward', 'traded')) and not prize(row.entry)


def beaten(rows, stay):
    """Each of ``rows``, one species with the best first, that one of ``stay`` covers, a ``scarce`` one only at level
    100. The least valuable is asked first, an untrained one before a trained one, and covers no other once it is given,
    so whatever covers the last one covers them all."""
    for row in sorted(reversed(rows), key=lambda row: trained(row.entry)):
        if any(covers(other, row) and (other.entry.level == 100 or not scarce(row)) for other in stay):
            stay = [other for other in stay if other is not row]
            yield row


def cover(rated, stay, need, inputs):
    """Mark each copy of ``rated``, one species, that one of ``stay`` covers, so nothing is lost when it goes. The
    first ``need`` are held for an evolution or a linked adventure. A copy that was a spare before is only ``idle``."""
    if rated[0].entry.dex in LEGENDARY_DEX:
        return hold_legendary(rated)
    free = rated[need if need > 1 else 0:]
    for row in beaten([row for row in free if coverable(row, inputs)], stay):
        row.idle, row.covered, row.status = True, row.status != 'spare', 'spare'
    stay = [row for row in stay if not row.idle]
    hold_scarce(rated, stay)
    hold_traded(rated, stay)
    hold_prized(rated, need)
    for row in rated:
        row.wanted = extra_shiny(row) and (row.entry.dex, row.entry.dvs) in inputs.wanted


def extra_shiny(row):
    """Whether ``row`` is a boxed shiny that may go, since a better one of its species stays (hold_prized)."""
    return row.status == 'spare' and prize(row.entry) == 'shiny' and row.entry.slot not in (None, INCOMING)


def better_shiny_stays(rated, row):
    """Whether another shiny of ``rated`` that nobody may take away covers the shiny ``row``, by the rule hold_prized
    uses. A trade asks it once the one it sends is in the party, where no copy counts as spare."""
    return any(prize(other.entry) == 'shiny' and not claimed(other.entry) and covers(other, row) for other in rated)


def hold_scarce(rated, stay):
    """Each ``scarce`` one of ``rated``, one species, that none of ``stay`` covers at level 100 goes last, and only while
    a rarer one stays, or one as rare with at least its level. A new one that is a spare is still refused."""
    for row in rated:
        if row.status == 'floor' or not scarce(row) or any(covers(other, row) and other.entry.level == 100 for other in stay):
            continue
        row.last = row.rarity is not None and any(covers(other, row) or other.rarity is not None and other.rarity < row.rarity
                                                  for other in stay)
        if not row.last and row.entry.slot != INCOMING:
            hold(row, NO_BETTER)


def hold_traded(rated, stay):
    """Each plain one of ``rated``, one species, that came from a linked adventure is a floor while none of ``stay``, or
    of those held before it, covers it."""
    for row in rated:
        if (row.entry.linked and row.status != 'floor' and row.entry.slot != INCOMING
                and not prize(row.entry) and not any(covers(other, row) for other in stay)):
            hold(row, NO_BETTER)
            stay = [*stay, row]


def hold(row, reason):
    """Make ``row`` a floor that a trade may still give when it was a spare (gives)."""
    row.reason = reason if row.status == 'spare' else row.reason
    row.status = 'floor'


def hold_legendary(rated):
    """Make each held copy of ``rated``, one legendary, a floor. A plain new one that is a spare is still refused."""
    for row in rated:
        if row.status != 'floor' and (row.entry.slot != INCOMING or prize(row.entry)):
            hold(row, LEGENDARY)


def hold_prized(rated, need):
    """Each shiny of ``rated``, one species, is a floor unless another shiny that stays covers it, and so is each
    perfect one. The first ``need`` are held for an evolution or a linked adventure."""
    free = rated[need if need > 1 else 0:]
    for kind, label in (('shiny', 'Shiny'), ('perfect', 'Perfect DVs')):
        rows = [row for row in rated if prize(row.entry) == kind]
        loose = [row for row in rows if row.status != 'floor' or row.reason in LOOSE]
        going = list(beaten([row for row in loose if row in free and not claimed(row.entry)],
                            [row for row in rows if not claimed(row.entry)]))
        for row in loose:
            row.status, row.reason = ('spare', row.reason) if row in going else ('floor', row.reason or label)


def give_way(rated, need, inputs):
    """Mark each plain copy of ``rated``, one species, that may be the last_resort: one of the newest arrivals, or while a
    level 100 shiny stays, one no hunt, evolution or linked adventure needs."""
    dex = rated[0].entry.dex
    if dex in LEGENDARY_DEX:
        return
    beside = (len(rated) > need and dex not in inputs.focus
              and any(prize(row.entry) == 'shiny' and row.entry.level == 100 and not claimed(row.entry)
                      and row.status == 'floor' for row in rated))
    for row in rated:
        row.yields = (row.reason == FROM_FRIEND and not prize(row.entry)
                      or beside and row.status == 'floor' and row.entry.slot != INCOMING and coverable(row, inputs)
                      and not scarce(row) and not row.entry.linked)


def last_resort(rows, no_place):
    """``rows`` in which the most common copy that ``yields`` may go, while no other one of the PC may, and after those
    the newest arrivals, those that a copy that stays covers first and each time the oldest. An arrival, or one rarer than
    one in 1,000, goes only with ``no_place`` (Inputs), so the next swap has one. A row taken over from an earlier rating
    is first set back."""
    rows = [replace(row, status='floor', covered=False, last=False) if row.yields and row.last else row for row in rows]
    ready = [place for place, row in enumerate(rows)
             if row.yields and (no_place or not row.entry.friend and row.rarity >= 1 / 1000)]
    if ready and not any(may_go(row) for row in rows if row.entry.slot != INCOMING):
        stay = list(filter(staying, rows))

        def turn(place):
            row = rows[place]
            alone = bool(row.entry.friend) and not any(covers(other, row) for other in stay)
            return bool(row.entry.friend), alone, row.entry.friend, -(row.rarity or 1), _rank(row)
        place = min(ready, key=turn)
        rows[place] = replace(rows[place], status='spare', covered=True, last=True)
    return rows


def remember(gone, row):
    """``gone`` (Inputs.let_go) once ``row`` leaves: the rarity a new copy of its species must then have (to_beat),
    whatever becomes of the one that covered it. Only a covered copy counts, never an owner's request."""
    if not row.covered or row.rarity is None:
        return gone
    key = group_key(row.entry.group)
    # The shiny beside the last resort is no bar itself, and to_beat lets in one as rare as the bar.
    return {**gone, key: min(row.rarity / (RARITY_STEP if row.yields and not row.entry.friend else 1), gone.get(key, 1))}


def to_beat(best, bar):
    """The rarity a new copy must be RARITY_STEP times rarer than: ``best``, the rarest held, or while none is as
    rare as ``bar``, the one let go before (remember), what lets one just as rare as that in."""
    return best if bar is None or best is not None and best <= bar else bar * RARITY_STEP


def shiny(entry):
    return len(entry.dvs) == 5 and is_shiny({'dvs': list(entry.dvs)})


def prize(entry):
    """'shiny', 'perfect' or ''."""
    return 'shiny' if shiny(entry) else 'perfect' if is_perfect({'dvs': list(entry.dvs)}) else ''


def keep_arrival(row):
    """Make a newest arrival that is no floor yet one, and note whether the game would keep it for itself."""
    if row.status != 'floor':
        row.needed = row.status == 'kept' and row.reason != SUPPLY
        row.status, row.reason = 'floor', FROM_FRIEND


def stays(entry, inputs):
    """Why no value counts and the copy is a floor, or ''."""
    if entry.locked:
        return 'Keep'
    if entry.slot is None:
        return 'In the party'
    # Deposited from the party at this visit.
    team = entry.slot != INCOMING and len(entry.dvs) == 5 and (entry.dex, entry.dvs) in inputs.team
    return 'Team member' if team else ''


def _ranked(copies, inputs, bar):
    """The scored rows of ``copies`` of one species, the best first."""
    rated = [Rated(entry, 0, parts(entry, inputs), rarity=rarity_of(entry, inputs),
                   hard=inputs.hard.get(entry.dex, 0), bar=bar) for entry in copies]
    for row in rated:
        row.score = sum(points for _, points in row.parts)
    return sorted(rated, key=_rank, reverse=True)


def _rate(entries, inputs, needed):
    groups = defaultdict(list)
    for entry in entries:
        if not entry.egg:
            groups[entry.group].append(entry)
    rows = {}
    for group, copies in groups.items():
        need = needed(group[0])
        rated = _ranked(copies, inputs, inputs.let_go.get(group_key(group)) if len(copies) > need else None)
        stock = [row.entry for row in rated if row.entry.stock and not row.entry.role]
        roles = {entry for entry in copies if entry.role} | set(stock[:ROLE_COPIES])
        # Another part, such as a gift's, can put a commoner copy first.
        known = [row for row in rated if row.rarity is not None]
        rarest = min(known, key=lambda row: row.rarity) if known else None
        floors, stay = trained_floors(copies), []
        own = need - inputs.demand.get(group[0], 0)
        if group[0] in inputs.focus:
            # Only the best candidate, so the hunt can make room by releasing a plainer one.
            rated[0].parts.append(('Focus', WEIGHTS['focus']))
            rated[0].score += WEIGHTS['focus']
        for index, row in enumerate(rated):
            if index == 0:
                row.status, row.reason = 'floor', 'Only copy' if len(rated) == 1 else 'Best copy'
                if len(rated) > 1 and group[0] in inputs.focus:
                    row.reason = HUNT_BEST
            elif row.entry.role or (row.entry in roles and not row.entry.trade):
                # A trade's stock holds no floor, but the one copy the trade will hand over does.
                row.status, row.reason = 'floor', 'Plan role'
            elif row is rarest and (rated[0].rarity is None or row.rarity < rated[0].rarity):
                row.status, row.reason = 'floor', 'Rarest copy'
            elif row.entry in floors:
                row.status, row.reason = 'floor', 'Trained'
            elif row.entry.level == 100:
                row.status, row.reason = 'floor', LEVEL_100
            elif trained(row.entry):
                # Only one plain trained copy per species is a floor, or trained copies fill the PC and
                # nothing more can be caught.
                row.status, row.reason = 'kept', 'Trained'
            elif index < need or row.entry in roles:
                row.status = 'kept'
                if row.entry not in roles:
                    row.reason = FAMILY if index < own else SUPPLY
            if len(rated) <= need and row.reason in BETTER:
                # While copies are short, a new one need not be rarer to be kept (verdict), so a hunt for a
                # short species keeps what it meets.
                row.reason = 'Needed'
            if staying(row):
                stay.append(row)
            reason = stays(row.entry, inputs)
            if reason:
                row.status, row.reason = 'floor', reason
            elif row.entry.friend:
                keep_arrival(row)
            rows[row.entry] = row
        cover(rated, stay, need, inputs)
        give_way(rated, need, inputs)
    for entry in entries:
        if entry.egg:
            rows[entry] = Rated(entry, 0, [], 'floor', 'Egg')
    return [rows[entry] for entry in entries]


@dataclass(frozen=True)
class Worth:
    """Whether the PC keeps a new copy if it is taken now, and why. The releases are those its PC visit would
    make, cheapest first."""
    keep: bool
    reason: str
    rarity: float | None = None
    best: float | None = None
    score: int = 0
    replaces: tuple = ()
    reasons: tuple = ()


# Floors a new copy earns only by being better than what is held.
BETTER = ('Best copy', 'Rarest copy', HUNT_BEST)
# The reasons that write an improve row (progress_events). A new entry writes its own dex row.
IMPROVES = frozenset({'Rarer', 'Shiny', FAMILY, 'Needed'})


def locked(row):
    entry = row.entry
    return bool(entry.locked or entry.role or trained(entry) or row.reason == HUNT_BEST)


def gives(row):
    """Whether a trade may give a held Pokémon away. The only copy of a species is the owner's choice and is
    not counted here, and a covered copy is only released."""
    spare = row.status == 'spare' and not row.covered and row.reason not in LOOSE
    return (spare or row.reason in (SUPPLY, LEGENDARY, NO_BETTER)) and not row.entry.egg and not locked(row)


def worth_levels(rated, entry, stages, role, experience):
    """Whether the PC would keep the held ``entry`` once levels made it each species of ``stages``.

    ``stages`` are the Pokédex numbers of the evolutions ahead in order, or its own with none left. At the
    last one the copy counts as level 100 with that ``experience``, or as it is without one. An only copy of
    an early stage is a floor but can be a spare once it evolves, and the levels are lost. A training turn can
    end at any stage, so each one counts. A copy kept only as 'Trained' still goes once the spares are gone, and
    one that only the levels would make a floor (LEVEL_100) is no reason to spend them. ``role`` says
    whether another plan than the training relies on the copy."""
    if rated.unrated:
        return True
    for dex in stages:
        moved = replace(entry, slot=INCOMING, group=group(dex, entry.dvs), role=role)
        needed = copies_needed(rated.held - Counter([entry.dex]) + Counter([dex]), rated.inputs)
        peers = [row.entry for row in rated if row.entry is not entry and row.entry.group == moved.group]
        if dex == stages[-1] and experience is not None:
            moved = replace(moved, level=100, experience=experience)
        # Last, so a full tie goes to the copy that is there already.
        row = _rate([*peers, moved], rated.inputs, needed)[-1]
        if row.status == 'spare' or (row.status, row.reason) in (('kept', 'Trained'), ('floor', LEVEL_100)):
            return False
    return True


def worth(rows, *, missing=False, headroom=None, active_box=None, room=None, story=False):
    """The one worth call for a new copy, the last of ``rows``. Its DVs may not be rolled yet, as for a
    return or a gift before it arrives.

    ``headroom`` is the free box slots before it, or None when the snapshot does not show them. ``room`` is
    the free party and box slots a catch may fill (reserve_allows). With no slot free and nothing that may
    go, the answer is FULL_LOCKED.

    ``story`` is True for a catch before the Champion. A copy only its family would keep, or a 'Needed' one
    that is not rarer, is then not caught (STORY_FIRST), since each extra catch battle costs the walk HP and
    PP."""
    row = rows[-1]
    held = rows[:-1]
    reasons = tuple(label for label, points in row.parts if points) + ((row.reason,) if row.reason else ())
    extra = dict(score=row.score, reasons=reasons)
    if room is not None and deadlocked(held, room):
        return Worth(False, FULL_LOCKED, row.rarity, **extra)
    needed = 0 if headroom is None else visit_takes(rows, headroom, active_box)
    found = verdict(rows, missing=missing, needed=needed, active_box=active_box)
    if story and found.keep and (found.reason in (FAMILY, SUPPLY) or found.reason == 'Needed' and not rarer(rows)):
        found = Worth(False, STORY_FIRST, found.rarity, found.best)
    if found.keep and not reserve_allows(rows, room, missing=missing):
        found = Worth(False, UPGRADE_ONLY, found.rarity, found.best)
    replaces = tuple(other.entry for other in releases(rows, needed, active_box)
                     if other is not row and not other.entry.requested) if found.keep and needed else ()
    return replace(found, replaces=replaces, **extra)


def improvement(found):
    """The reason for the improve row a kept copy writes once it arrives, or ''."""
    return found.reason if found.keep and found.reason in IMPROVES else ''


def trains(battles):
    """``battles`` is None when the cartridge's tables are not known, which trains."""
    return battles is None or battles <= TRAINING_BATTLES


def training_makes_room(rated, slot, level):
    """Whether a boxed copy of the full ``rated`` may go once the party member at ``slot`` reaches ``level``, its goal
    (progress_events.trained)."""
    if slot is None or level is None:
        return False
    rows = [row.entry for row in rated]
    rows[slot] = replace(rows[slot], level=level, role=False)
    return bool(queue(rate(rows, rated.inputs, rated)))


def full_text(emu, snapshot):
    """What the PC page and the journal say while no slot is free and nothing may go."""
    from .progress_events import paged, trained
    if not hasattr(emu.policy, 'pc_rated'):
        return DEADLOCK
    training = trained(paged(emu, emu.store), snapshot.party)
    return TRAINING if training_makes_room(emu.policy.pc_rated(snapshot), *training) else DEADLOCK


def full_event(emu, snapshot, waiting=()):
    from .events import HIGH, Event
    said = full_text(emu, snapshot)
    text = full_alert(getattr(snapshot, 'box_counts', ()), waiting, said)
    if said == TRAINING:
        return Event('pc_full', 'Training makes room', text)
    return Event('pc_full', 'PC full', f'{text} Release or unlock one from the PC tab.', priority=HIGH, tags='warning')


def full_alert(box_counts, waiting=(), said=DEADLOCK):
    counts = list(box_counts or ())
    text = f'{said} {len(counts)} boxes hold {sum(counts)} Pokémon.'
    waiting = [goal for goal in waiting if goal]
    return text + (f" Waiting for room: {', '.join(waiting)}." if waiting else '')


def catch_visit(headroom):
    """Whether one more Pokémon in the boxes brings a PC visit that lets some go. ``headroom`` is the free box slots
    before it."""
    from .planning.ledger import box_wanted
    return bool(box_wanted(headroom - 1, False))


def visit(rated, headroom, active_box=None):
    """What a PC visit with ``headroom`` free box slots lets go, in its order. Every request goes, spares go until the
    refill, and kept copies and the trade stock only for what the reserve lacks."""
    from .planning.ledger import box_wanted
    return releases(rated, max(box_wanted(headroom, True), len(requested(rated)), 1), active_box, kept=box_wanted(headroom, False))


def visit_takes(rows, headroom, active_box=None):
    """How many of ``rows``, the new copy last, the visit after a catch lets go, or 0 when it brings none."""
    return len(visit(rows, headroom - 1, active_box)) if catch_visit(headroom) else 0


class VisitTeam:
    """The (dex, DVs) of every party member seen since the player entered the current map, for Inputs.team.
    A PC visit happens on one map, so a member deposited there is no spare until a later visit."""

    def __init__(self):
        self.where, self.keys, self.errands = None, frozenset(), frozenset()

    def observe(self, where, keys):
        same = where == self.where
        self.errands = self.errands if same else frozenset()
        self.keys = (frozenset(keys) - self.errands) | (self.keys if same else frozenset())
        self.where = where
        return self.keys

    def errand(self, key):
        """Only for a boxed spare withdrawn for one PC step, such as taking its item off in Gen II. It is no
        team member unless it already was one. Never call it for a Pokémon withdrawn for a role."""
        self.errands |= {key}


# Free slots, across the party and every box, that only an upgrade may fill, so a full PC can still
# replace a copy with a better one.
UPGRADE_RESERVE = 1


def last_place(room):
    """Whether the last free place is all that is left of ``room`` (worth). No gift, prize, contest catch or egg may take
    it, since with none no Pokémon can leave the PC and nothing but the party plays on."""
    return room is not None and room <= UPGRADE_RESERVE


def comes_home(room):
    """Whether the Pokémon at the Day Care leaves the last place free when it comes home."""
    return room is None or room >= UPGRADE_RESERVE


def full(room, rated, takes_last=False):
    """Whether only the last place is left and nothing may go to win it back at once, so no hunt runs. A missing entry
    and a shiny a person asked for (``takes_last``) may still take that place. ``rated`` gives the rated PC."""
    return last_place(room) and not (takes_last and room > 0) and not any(map(may_go, rated()))


def shiny_full(room, rated):
    """``full`` for the bot's own shiny hunt and a present, in the battle too. They may take the last place when a copy
    can go after it."""
    return full(room, rated) and full(room, rated, rated().goes_when_full)


def takes_reserve(room, added, missing):
    """``reserve_allows`` for a catch with its own rule, such as a missing entry, a field move carrier or a shiny.
    ``added`` gives the rated PC with the catch last, asked only at the last place."""
    return not last_place(room) or reserve_allows(added(), room, missing=missing, own_rule=True)


def upgrade(rows):
    """Whether the new copy, the last of ``rows``, is strictly better and a copy it replaces may now go. Its
    rarity decides and not its reason, since a copy the PC still needs is 'Needed' whatever its rank."""
    same, _ = held_copies(rows)
    return (shiny(rows[-1].entry) or rarer(rows)) and verdict(rows).keep and any(may_go(row) for row in same)


def rarer(rows):
    """About the new copy, the last of ``rows``. True too when it is the first with DVs to rate."""
    new = rows[-1]
    _, best = held_copies(rows)
    return new.rarity is not None and (best is None or new.rarity * RARITY_STEP <= best)


def held_copies(rows):
    """(held copies of the last row's species, the rarity a new one is measured by (to_beat), or None)."""
    candidate = rows[-1].entry
    same = [other for other in rows[:-1] if other.entry.group == candidate.group and not other.entry.egg]
    return same, to_beat(min((other.rarity for other in same if other.rarity is not None), default=None), rows[-1].bar)


def reserve_allows(rows, room, *, missing=False, own_rule=False):
    """Whether a catch may take a slot when ``room``, the free party and box slots, is down to
    UPGRADE_RESERVE. A shiny and a missing entry always may. A plan role or a catch with its own rule may only when
    a release can follow it, so the slot comes back. None for ``room`` allows every catch."""
    if not last_place(room) or missing and room > 0 or shiny(rows[-1].entry) or upgrade(rows):
        return True
    return (missing or own_rule or rows[-1].entry.role) and any(row is not rows[-1] for row in releases(rows, 1))


def lodges(row):
    """Whether a party member may wait at the Day Care while the party and every box are full and nothing may go. The
    party slot it frees is then the only way for a boxed Pokémon to come out. At level 100 it gains no level and
    changes no move there."""
    entry = row.entry
    return entry.level >= 100 and not (entry.locked or entry.requested or entry.role or prize(entry))


BOXES_FULL = 'Boxes full'


def boxes_full(refused, room):
    """Whether to ask the owner for help. ``refused`` is a missing entry reserve_allows left uncaught."""
    return bool(refused) and last_place(room)


def verdict(rows, *, missing=False, needed=0, active_box=None):
    """``worth`` before its reserve rule, at a visit that releases ``needed`` Pokémon."""
    row = rows[-1]
    if missing:
        return Worth(True, 'New entry', row.rarity)
    if shiny(row.entry):
        return shiny_verdict(rows, needed, active_box)
    if row.entry.group == (UNOWN, 0):
        # An Unown without DVs has no letter.
        return Worth(False, 'DVs not known')
    if row.reason == UNRATED:
        return Worth(False, UNRATED)
    _, best = held_copies(rows)
    if row.status == 'spare':
        return Worth(False, SPARE, row.rarity, best)
    if row.entry.role:
        # A ready trade's give (collection.catch_worth). The trade takes any copy, so it need not be rarer.
        found = Worth(True, 'Plan role', row.rarity, best)
    elif row.reason in BETTER or row.bar is not None:
        # A held copy without DV data, as in a compact snapshot, is not counted.
        if row.rarity is None:
            return Worth(False, 'DVs not known', None, best)
        better = rarer(rows)
        found = Worth(better, 'Rarer' if better else 'Not rare enough', row.rarity, best)
    else:
        found = Worth(True, row.reason or 'Needed', row.rarity, best)
    if found.keep and pushes_out(rows, needed, active_box):
        return Worth(False, PUSHES_OUT, row.rarity, best)
    return found


def may_go_for(row, rarity):
    """Whether the PC visit a catch brings may release ``row``, of any species, for a new copy of ``rarity``.
    An owner's request or a covered copy goes whatever is caught."""
    return bool(row.entry.requested) or row.covered or row.rarity is None or rarity is None or row.rarity >= rarity


def added_release(rows, needed, active_box=None):
    """The one release a catch adds to the visit, or None. The ones before it go whatever is caught, so a
    catch is charged with this one alone."""
    return next(reversed(lowest(rows, needed, active_box)), None)


def shiny_verdict(rows, needed, active_box=None):
    """A new shiny, last in ``rows``, is kept unless the visit would release that one again."""
    new = rows[-1]
    again = any(row is new for row in lowest(rows, needed, active_box))
    return Worth(not again, SPARE if again else 'Shiny', new.rarity)


def may_cost(rows, row):
    """Whether the new copy, last in ``rows``, may send ``row`` away though that one is rarer. A ready trade's give may,
    since it is handed over at once, and the only copy of its species may for an ordinary one: nothing SCARCE, no prize."""
    new = rows[-1]
    return bool(new.entry.role) or new.reason == 'Only copy' and turns(rows)(row)[0] < SCARCE


def pushes_out(rows, needed, active_box=None):
    """Whether the visit would release the new copy itself, last in ``rows``, or a rarer one it is not worth."""
    new, chosen = rows[-1], lowest(rows, needed, active_box)
    if any(row is new for row in chosen):
        return True
    return bool(chosen) and not may_go_for(chosen[-1], new.rarity) and not may_cost(rows, chosen[-1])


def release_bar(rows, needed, active_box=None):
    """The rarity a new copy, last in ``rows``, must not be above for its visit to release no rarer copy, or
    None when nothing bars it (pushes_out)."""
    added = added_release(rows, needed, active_box)
    if added is None or added is rows[-1] or may_go_for(added, math.inf) or may_cost(rows, added):
        return None
    return added.rarity


# The plain spares a game holds for its next trades (stocked).
TRADE_STOCK = 4
REFUSED = ('Keep', 'In the party', 'Team member', 'Egg')


def needed_for_trades(rated):
    """The spares of ``rated`` while they are no more than TRADE_STOCK. None evolves unless that brings a new entry."""
    rows = list(filter(gives, rated))
    return rows if len(rows) <= TRADE_STOCK else []


# Where a release takes a copy (step), an owner's request first.
ASKED, PLAIN, COVERED, COVERED_100, GOOD, STOCK, KEPT, SCARCE, PRIZED, WANTED, LAST = range(11)


def no_use(row):
    """Whether a plain spare goes before the covered copies: one covers it, or it is low and common."""
    return row.idle or row.entry.level < 50 and (row.rarity or 1) > 1 / 100


def step(row, place):
    """Where a release takes ``row``, with its ``place`` among the spares (stocked)."""
    if row.entry.requested:
        return ASKED
    if row.last:
        return LAST
    if scarce(row):
        return SCARCE
    if row.covered:
        return COVERED_100 if row.entry.level == 100 else COVERED
    if row.status == 'kept':
        return KEPT
    return (PLAIN if no_use(row) else GOOD, STOCK, WANTED if row.wanted else PRIZED)[place]


def turns(rated):
    """The place in the release order of a row of ``rated``. The covered copies at level 100 go the most common first."""
    stock = stocked(rated)

    def turn(row):
        found = step(row, stock(row))
        return found, -row.rarity if found == COVERED_100 else 0
    return turn


def waits(row, turn):
    """Whether ``row`` goes only while the boxes are below their reserve, by its ``turn``."""
    return turn(row)[0] >= STOCK


def may_go(row):
    """Whether a release may take it. An owner's request may take a best copy, and the last copy of a
    species only when the confirm named it, but never a Keep, party or egg Pokémon."""
    asked = row.entry.requested
    if asked and row.reason not in REFUSED:
        return row.reason != 'Only copy' or asked == LAST_COPY
    return row.status in ('spare', 'kept')


def stocked(rated):
    """The place of a row among the spares: 1 for the few plain ones a game holds for its next trades, one of each
    species before a second, the hardest to get again first and then the newest. They go after the other spares, and
    only when a catch needs the room, as a scarce one does. A second shiny or perfect one outlasts them (2).

    A save holds no arrival time. The cartridge puts a catch at the front of its box, so the lowest place counts as
    the newest."""
    plain = sorted((row for row in rated if row.status == 'spare' and gives(row) and not row.entry.requested
                    and not prize(row.entry)), key=lambda row: row.entry.slot[::-1])
    seen, rows = Counter(), []
    for place, row in enumerate(plain):
        rows.append((seen[row.entry.group], -row.hard, place, row.entry.slot))
        seen[row.entry.group] += 1
    slots = {slot for *_, slot in sorted(rows)[:TRADE_STOCK]}

    def place_of(row):
        if row.entry.requested:
            return 0
        if scarce(row) or row.last:
            return 1
        if row.status != 'spare' or row.covered:
            return 0
        return 2 if prize(row.entry) else int(row.entry.slot in slots)
    return place_of


def queue(rated, takes=may_go):
    """Pokémon that may go, or those that ``takes`` picks, in release order."""
    rated = list(rated)
    turn = turns(rated)
    return sorted(filter(takes, rated), key=lambda row: (turn(row), _rank(row), row.entry.slot or ()))


def farewell(rated, row):
    """What the release event says of ``row``: its value, its level and the best level that stays, of a shiny or
    perfect one's own kind."""
    entry, kind = row.entry, prize(row.entry)
    stay = max((other.entry.level for other in rated if other is not row and other.entry.group == entry.group
                and not other.entry.egg and not other.entry.trade and not may_go(other)
                and kind in ('', prize(other.entry))), default=None)
    of = {'': ('one', 'no other'), 'shiny': ('a shiny one', 'no other shiny'), 'perfect': ('a perfect one', 'no other perfect one')}
    left = f'{of[kind][1]} is sure to stay' if stay is None else f'{of[kind][0]} at Lv {stay} stays'
    return f'{row.describe()}. It was Lv {entry.level} and {left}'


def requested(rated):
    return queue(row for row in rated if row.entry.requested)


def refill_takes(row, headroom, rated):
    """Whether a PC visit with ``headroom`` free box slots lets ``row`` of ``rated`` go next. A kept copy or one of
    the trade stock goes only while the boxes are below their reserve, since one let go for the refill would only
    be caught again."""
    from .planning.ledger import box_wanted
    return not waits(row, turns(rated)) or bool(box_wanted(headroom, False))


def lowest(rated, needed, active_box=None):
    """The ``needed`` lowest in value of the rows that may go, lowest first. A release cannot be undone and a
    box change only costs frames, so the box only breaks a tie in score."""
    if needed <= 0:
        return []
    turn = turns(rated)
    candidates = [((turn(row), row.score), row.entry.slot[0], row) for row in rated if may_go(row)]
    per_tier = Counter((tier, box) for tier, box, _ in candidates)
    candidates.sort(key=lambda found: (found[0], found[1] != active_box, -per_tier[found[:2]],
                                       _rank(found[2]), found[2].entry.slot))
    return [row for _, _, row in candidates[:needed]]


def releases(rated, needed, active_box=None, kept=None):
    """``lowest``, ordered by box for one PC visit. With ``kept`` set, kept copies and the trade stock fill only
    what is left of it after the other spares and requests (refill_takes)."""
    chosen, turn = lowest(rated, needed, active_box), turns(rated)
    if kept is not None:
        held = [row for row in chosen if waits(row, turn)]
        free = [row for row in chosen if row not in held]
        chosen = free + held[:max(kept - len(free), 0)]
    per_box = Counter((turn(row), row.entry.slot[0]) for row in chosen)
    # A visit can end early, so what may go first does, whatever box it is in.
    return sorted(chosen, key=lambda row: (turn(row), row.entry.slot[0] != active_box,
                                           -per_box[turn(row), row.entry.slot[0]], row.entry.slot))


def spares(rated, dex, headroom, active_box=None):
    """The copies of ``dex`` a returned in-game trade may take, the first to go first: those a PC visit could let go with
    ``headroom`` free box slots, or while nothing in the PC may go the plain ones below its best plain one."""
    going = lowest(rated, len(rated), active_box)
    if going:
        return [row.entry.record for row in going if row.entry.dex == dex and refill_takes(row, headroom, rated)]
    plain = sorted((row for row in rated if row.entry.dex == dex and not (row.entry.egg or prize(row.entry))), key=_rank)
    return [row.entry.record for row in plain[:-1] if row.entry.level < 100 and not (row.entry.role or row.entry.friend)
            and not stays(row.entry, rated.inputs)]


# The PlayClock frames the copy caught for a returned in-game trade is held for it, a game hour. The trade is one trip,
# and a person out of reach must not keep a place in the PC for good.
TRADE_HOLD = 216000


def trade_hold(rated, dex, active_box=None):
    """The copy of ``dex`` a catch for a returned in-game trade leaves over, or None. It is the first a release would take,
    or else a plain one in the party that another copy covers. Held with a plan role, no release takes it."""
    party = (row.entry.record for row in rated if row.entry.dex == dex and row.entry.slot is None and not row.entry.egg
             and not claimed(row.entry) and not prize(row.entry)
             and any(covers(other, row) and not claimed(other.entry) for other in rated))
    return next(iter(spares(rated, dex, 0, active_box)), None) or next(party, None)


SHOWN = 5


def annotate(rated, active_box=None):
    """The PC tab's view by (box, position). ``next`` is the place among the next SHOWN releases."""
    upcoming = {row.entry.slot: index + 1 for index, row in enumerate(releases(rated, SHOWN, active_box))}
    return {row.entry.slot: {'score': row.score, 'text': row.describe(), 'status': row.status,
                             'reason': row.reason, 'next': upcoming.get(row.entry.slot),
                             'requested': row.entry.requested or None}
            for row in rated if row.entry.slot is not None}


MOVED = 'That Pokémon has moved. Refresh the PC and try again.'


def pc_request(rated, slot, key, keyof, named, confirm=''):
    """``request_value`` for the boxed Pokémon at ``slot``, checked against its ``key``.

    ``named`` are the slots of every held copy the request's trade key names. Twins alike in every stat
    share a key, so neither can be asked for.
    """
    row = next((row for row in rated if row.entry.slot == slot and keyof(row.entry.record) == key), None)
    value = request_value(row, confirm)
    if len(named) > 1:
        raise ValueError(f'Another {row.entry.name} from the same trainer has the same DVs, name and stats, '
                         "so this one can't be picked out safely.")
    if list(named) != [slot]:
        raise ValueError(MOVED)
    return value


def request_value(row, confirm=''):
    """The stored request for an owner's Release on ``row``, or ValueError with the reason it is refused.
    The last copy of a species goes only when ``confirm`` names it."""
    if row is None:
        raise ValueError(MOVED)
    if row.reason == 'Keep':
        raise ValueError(f'{row.entry.name} is set to Keep. Change its trade setting first.')
    if row.reason == 'In the party':
        raise ValueError(f'{row.entry.name} is in the party. Only boxed Pokémon can be released.')
    if row.reason == 'Egg':
        raise ValueError('An egg is never released.')
    if row.reason == 'Only copy':
        if plain_name(confirm) != plain_name(row.entry.name):
            raise ValueError(f'This is your only {row.entry.name}. Type its name to confirm.')
        return LAST_COPY
    return 'release'


def plain_name(name):
    """A species name to compare typed text with: no accents, spaces or punctuation, ♀ as F and ♂ as M,
    so "mr mime" names Mr. Mime and "Nidoran F" names Nidoran♀."""
    text = unicodedata.normalize('NFKD', str(name).replace('♀', 'F').replace('♂', 'M'))
    return ''.join(char for char in text if char.isalnum()).casefold()


# The PC is full this many frames before the journal says so. A swap with the party fills the last place for a moment.
FULL_WAIT = 36000


def full_notice(store, blocked, free):
    """Whether to journal DEADLOCK now. ``free`` is the free box slots. The mark kept in the store is the frame the PC
    was first full at, and True once that was said. Only a free slot clears it, since a policy restored from a save
    starts with ``blocked`` clear."""
    mark = store.read('pc_deadlock_logged')
    if free > 0:
        if mark:
            store.set('pc_deadlock_logged', False)
        return False
    if not blocked or mark is True:
        return False
    now = store.clock()
    said = bool(mark) and now - mark >= FULL_WAIT
    if said or not mark:
        store.set('pc_deadlock_logged', said or max(now, 1))
    return said


def deadlocked(rated, free):
    return free <= 0 and not queue(rated)
