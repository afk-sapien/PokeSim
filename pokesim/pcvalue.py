"""One value score for every Pokémon in the PC, and one rule for making room, in all six games.

Each stored Pokémon gets a score built from what it is worth to the adventure: a plan role, shiny,
how rare its DVs are for its family (rarity.py), the post-game focus, other adventures wanting it in
trade, and where it came from. Where it came from is only one input. It never keeps a Pokémon by
itself. Level is not in it, since any copy can be trained.

When room is needed, the lowest-value Pokémon goes first, so among plain spares the most common DVs
go first. A few never go: Keep-locked Pokémon, eggs, party members, the most trained copy of each
species and every trained shiny or event Pokémon, the best and the rarest copy of each species (each
Unown letter), so the Pokédex never loses an entry, and the copies a running plan relies on. Another
trained copy of a species goes after every spare. Each species keeps those, or the copies a plan or its evolution family
needs. An open DV hunt keeps only its best candidate. The rest are spares, released lowest score first, and only when room is needed. Copies
the demand needs come after every spare. So the PC can only fill with nothing to release when every
slot is locked. A copy kept for a linked adventure that lacks the species is marked For trade, and a
trade may give it or a spare (``gives``).

``worth`` is the one worth call (docs/design/goal-system.md, section 5). Every producer asks it before
it takes a Pokémon: a catch, a gift, a return, a trade, a hatch and a hunt. It reads the same rows as a
release, with the new copy last.

The generation adapters (release.py in each generation) turn their snapshot into ``Entry`` rows, so
this module knows nothing about either cartridge.
"""
import math
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property

from pokecore.dvs import is_shiny

from .rarity import RatingUnavailable, generic

# Every weight in one place. A score is the sum of the parts a Pokémon earns.
WEIGHTS = {
    'role': 400,        # a plan relies on it: breeding parent or stock, trainee, team member, offered trade
    'shiny': 900,       # shiny DVs, above the rarest plain DVs, so it only goes once every plain spare is gone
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
# The legendary birds, Mewtwo and Mew, the legendary beasts, Lugia, Ho-Oh and Celebi.
LEGENDARY_DEX = frozenset({144, 145, 146, 150, 151, 243, 244, 245, 249, 250, 251})


def held_origin(dex, *, reward=False, gift=False, stranger=False):
    """The origin a copy of ``dex`` carries in the PC (WEIGHTS): a League ``reward``, a legendary, a
    ``gift`` the cartridge gave, a trade from a ``stranger`` (a trainer not linked) or a catch.

    Both generations' rows ask it for each held copy (release.py in each generation), and every rating
    of a copy not held yet asks it too: the wild battle, the trade score and the incoming trade's
    accept check. A copy rated with another origin than the one it carries once held ranks apart from
    where the PC puts it: a wild Crystal copy rated as a gift was refused for its 80 points, and a
    trade rated as a stranger's was kept for its 60 and released at the next visit. A cable arrival's
    trainer joins the partners (trade/partners.py), so a copy not held yet is never a stranger's, and a
    reward is the adventure's own (rewards.marks)."""
    if reward:
        return 'reward'
    if dex in LEGENDARY_DEX:
        return 'legendary'
    if gift:
        return 'gift'
    return 'traded' if stranger else 'caught'
# Breeding stock and offered trade partners hold a plan role for at most this many copies of a
# species, so a breeding plan cannot pin a whole box.
ROLE_COPIES = 2
# Stat experience summed over the five stats that counts as fully trained. The most trained copy of a
# species is never released automatically, and another trained copy goes only after every spare.
TRAINED_STAT_EXP = 100000
# A new copy of a species already held is kept only when it is at least this many times rarer than
# the rarest copy held.
RARITY_STEP = 2
# A wild copy with no DV above 0, the worst a hunt can meet in either gen: its rarity is 1 for every
# species. A hunt for a linked adventure's copy asks the catch rule with it before it meets one.
WORST_WILD = (0, 0, 0, 0, 0)
LAST_COPY = 'last copy'
# The reason on every row when the PC cannot rate (rate).
UNRATED = 'Not rated'
DEADLOCK = 'PC full: every stored Pokémon is Keep-locked, trained, a plan\'s or the best copy of its species.'
# The reason worth gives when no slot is free and nothing may go, so the producer parks.
FULL_LOCKED = 'PC full'
# The reasons for the best candidate of an open hunt and for a copy its evolution family needs.
HUNT_BEST, FAMILY = 'Hunt best', 'Family'
# The reason for a copy kept for a linked adventure that lacks the species. It is the copy a trade gives.
SUPPLY = 'For trade'
# The reason worth gives a catch before the Champion that only its family would keep (worth's story).
STORY_FIRST = 'Story first'
# The reasons worth refuses a copy for: the PC visit it brings would release a rarer copy (pushes_out),
# nothing keeps it (a spare), or the last free slots wait for an upgrade (reserve_allows).
PUSHES_OUT, SPARE, UPGRADE_ONLY = 'Pushes out a rarer copy', 'Spare', 'Upgrade slot only'
# A trainee whose next level takes more than this many wild battles at a map's top encounter level is
# not worth training there. A level 41 partner on Route 11's level 15 grass gained a little in every
# battle, so its development excursion never timed out.
TRAINING_BATTLES = 10


@dataclass(frozen=True)
class Entry:
    """One Pokémon as both generations describe it. ``slot`` is (box, position), None in the party."""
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

    @property
    def dex(self):
        return self.group[0]


UNOWN = 201


def group(dex, dvs):
    """The group a copy of ``dex`` with ``dvs`` is rated in (Entry.group): its Pokédex number, and for an
    Unown the letter its DVs give, 1 for A to 26 for Z (pret GetUnownLetter). An Unown without DVs has
    no letter, 0, and verdict refuses it."""
    if dex != UNOWN or len(dvs) != 5:
        return (dex, 0)
    attack, defense, speed, special = dvs[1:]
    first, second = attack << 4 | defense, speed << 4 | special
    value = ((first & 0x60) << 1) | ((first & 0x06) << 3) | ((second & 0x60) >> 3) | ((second & 0x06) >> 1)
    return (UNOWN, value // 10 + 1)


INCOMING = (-1, 0)  # the slot of a copy not held yet (incoming)


def incoming(dex, name, level, *, dvs=(), stat_exp=(), gift=False, record=None):
    """A copy of ``dex`` not held yet, with the group (group) and origin (held_origin) its row carries
    once held. The wild battle, the trade score and the incoming trade's accept check each rate one.
    Built any other way, it ranks apart from where the PC puts it: an incoming Unown built as (201, 0)
    matched no held letter, so each one offered was kept as the "Only copy" and let go at the next visit."""
    dvs = tuple(dvs or ())
    return Entry(INCOMING, group(dex, dvs), name, level, dvs=dvs, stat_exp=tuple(stat_exp or ()),
                 origin=held_origin(dex, gift=gift), record=record)


@dataclass(frozen=True)
class Inputs:
    """What the adventure wants. ``demand`` maps a dex number to the copies a plan needs and ``wishes``
    to the linked adventures that want it in trade. ``rarity`` gives a copy's rarity from its dex number
    and DVs (rarity.py), or None when it cannot be told. ``team`` holds the (dex, DVs) of the party as
    the PC visit began, so a team member deposited at this visit is no spare. ``focus`` holds the dex
    numbers an open hunt works on. ``evolutions`` maps a dex number to the dex numbers it evolves into,
    from the game data, and ``owned`` is the Pokédex, or None to leave family demand out."""
    demand: dict = field(default_factory=dict)
    focus: frozenset = frozenset()
    wishes: Counter = field(default_factory=Counter)
    favor: str | None = None   # 'shiny' or 'dvs'
    rarity: object = generic
    team: frozenset = frozenset()
    evolutions: dict = field(default_factory=dict)
    owned: frozenset | None = None


@dataclass
class Rated:
    entry: Entry
    score: int
    parts: list
    # floor (never released automatically), kept (needed copy, after every spare) or spare
    status: str = 'spare'
    reason: str = ''
    rarity: float | None = None

    def describe(self):
        """The breakdown the PC tab and the journal show, such as "Score 1238: Rarity 1 in 512 +450, Shiny +900"."""
        parts = ', '.join(f'{label} +{points}' for label, points in self.parts if points)
        head = f'{self.reason}. ' if self.reason else ''
        return f'{head}Score {self.score}' + (f': {parts}' if parts else '')


def rarity_of(entry, inputs=Inputs()):
    """The share of copies of the family that score at least as well as ``entry``, or None."""
    if len(entry.dvs) != 5 or entry.egg:
        return None
    return inputs.rarity(entry.dex, entry.dvs)


def rarity_points(tail):
    """WEIGHTS['rarity'] for each halving of ``tail``."""
    return round(WEIGHTS['rarity'] * math.log2(1 / tail)) if tail else 0


def parts(entry, inputs=Inputs(), role=False):
    """The scored parts of one Pokémon as (label, points)."""
    weight = WEIGHTS
    record = {'dvs': list(entry.dvs)}
    shiny_x = weight['favor'] if inputs.favor == 'shiny' else 1
    dvs_x = weight['favor'] if inputs.favor == 'dvs' else 1
    known = len(entry.dvs) == 5
    rows = []
    if role:
        rows.append(('Plan role', weight['role']))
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


class Rating(list):
    """Rated rows in the order given, and the ``inputs`` they were rated with, which a trade ships so
    another adventure rates an offer as this PC would (trade/worth.py shipped). ``copies`` counts the
    copies by group (an Unown by letter) and ``held`` by dex number, ``needed`` gives how many of a species
    the PC keeps (copies_needed), and ``unrated`` marks a PC no rarity could be read for."""

    def __init__(self, rows, inputs, copies, needed, held, unrated=False):
        super().__init__(rows)
        self.inputs, self.copies, self.needed, self.held, self.unrated = inputs, copies, needed, held, unrated

    @cached_property
    def fullest(self):
        """The copies held of each species. Each Unown letter keeps its own copies, so a trade may give one
        only past its letter's own, and the letter holding the most counts. All letters together left a
        peer's hunt shut with one A and one B held."""
        fullest = Counter()
        for (dex, _), count in self.copies.items():
            fullest[dex] = max(fullest[dex], count)
        return fullest

    @cached_property
    def places(self):
        """The places of each group's rows, for the many species one hunt adds to the same rating."""
        places = defaultdict(list)
        for place, row in enumerate(self):
            places[row.entry.group].append(place)
        return places

    def short(self, dex):
        """How many more copies of ``dex`` the PC keeps whatever their rank. A hunt for a copy a linked
        adventure lacks opens only while one is short, so its battle keeps each copy it meets."""
        return max(0, self.needed(dex) - self.fullest[dex])

    def adding(self, extra):
        """This rating with the ``extra`` rows last, as rate rates them all, for a hunt that asks it of each
        species it weighs. A copy changes only its own group and, through family_need, the copies its earlier
        stages keep, so only those groups are rated again, and with no rarity every row is marked (rate)."""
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
            fresh = _rate([self[place].entry for place in places] + extra, self.inputs, needed)
        except RatingUnavailable:
            return rate([row.entry for row in self] + extra, self.inputs)
        rows = [*self, *fresh[len(places):]]
        for place, row in zip(places, fresh):
            rows[place] = row
        return Rating(rows, self.inputs, copies, needed, held)

    @cached_property
    def before(self):
        """The species that evolve into each one in a single step."""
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
        """The rows of each group that ``entries`` and ``inputs`` rate as this rating did, by group. The rows
        hand out Entry.record, which holds more than the value reads, so a changed record counts too."""
        if self.unrated or (inputs.rarity, inputs.favor) != (self.inputs.rarity, self.inputs.favor):
            return {}
        before, now = defaultdict(list), defaultdict(list)
        for row in self:
            if not row.entry.egg:
                before[row.entry.group].append(row)
        for entry in entries:
            if not entry.egg:
                now[entry.group].append(entry)
        wants = lambda inputs, dex: (inputs.demand.get(dex), inputs.wishes.get(dex), dex in inputs.focus)  # noqa: E731
        team = {dex for dex, _ in inputs.team ^ self.inputs.team}
        return {group: before[group] for group, copies in now.items()
                if len(copies) == len(before[group]) and group[0] not in team and needed(group[0]) == self.needed(group[0])
                and wants(inputs, group[0]) == wants(self.inputs, group[0])
                and all(entry.record is row.entry.record and entry == row.entry
                        for entry, row in zip(copies, before[group]))}


def rate(entries, inputs=Inputs(), last=None):
    """Score every Pokémon and mark which ones may go. Returns Rated rows in the order given, as a Rating.
    With ``last``, an earlier Rating, only the groups that changed since are rated again (standing).

    When ``inputs.rarity`` raises RatingUnavailable, every row is a floor marked UNRATED, so only an
    owner's request may release and no new copy is kept but a missing entry, a shiny or the only copy.
    The only copy of a species keeps its reason, so a request still needs the last-copy confirm."""
    copies = Counter(entry.group for entry in entries if not entry.egg)
    held = Counter(entry.dex for entry in entries if not entry.egg)
    needed = copies_needed(held, inputs)
    try:
        kept = {} if last is None else {group: iter(rows) for group, rows in last.standing(entries, inputs, needed).items()}
        fresh = iter(_rate([entry for entry in entries if entry.egg or entry.group not in kept], inputs, needed))
        return Rating([next(fresh if entry.egg else kept.get(entry.group, fresh)) for entry in entries],
                      inputs, copies, needed, held)
    except RatingUnavailable:
        reason = lambda entry: ('Egg' if entry.egg else 'Keep' if entry.locked else 'In the party' if entry.slot is None  # noqa: E731
                                else 'Only copy' if copies[entry.group] == 1 else UNRATED)
        return Rating([Rated(entry, 0, [], 'floor', reason(entry)) for entry in entries], inputs, copies, needed, held,
                      unrated=True)


def copies_needed(held, inputs=Inputs()):
    """How many copies of a species the PC keeps whatever their rank, as a function of its dex number: the
    adventure's own one, or the copies its evolution family needs (family_need), plus one for each linked
    adventure that lacks it (``inputs.demand``). ``held`` counts the held copies by dex number.

    The release keeps them (rate), and the hunts for a copy a linked adventure lacks ask this too
    (Rating.short), so a hunt opens only while its battle keeps what it meets."""
    family = family_need(held, inputs)
    return lambda dex: max(1, family(dex)) + inputs.demand.get(dex, 0)


def family_need(held, inputs=Inputs()):
    """The copies a held species keeps for its evolution family, as a function of its dex number.

    Each later stage the Pokédex still lacks, or a plan asks more copies of, needs one Pokémon of an
    earlier stage to evolve. The copies of a held later stage cover the stages after it first, so the
    rest falls to the stage before. A bred Squirtle counts toward Wartortle and Blastoise while both are
    missing, and an Oddish is kept for Bellossom once the only Gloom is spoken for by Vileplume. There
    is no backward step: a baby the Pokédex lacks keeps no copy of its later stages. ``held`` counts the
    held copies by dex number. Without ``inputs.owned`` there is no family demand."""
    if inputs.owned is None or not inputs.evolutions:
        return lambda dex: 0
    above = {}

    def from_above(dex, path=()):
        # The Pokémon an earlier stage must supply for ``dex`` and every stage after it.
        if dex not in above:
            later = sum(from_above(child, (*path, dex)) for child in inputs.evolutions.get(dex, ())
                        if child not in path and child != dex)
            asked = max(int(dex not in inputs.owned), inputs.demand.get(dex, 0))
            above[dex] = max(0, asked + later - held.get(dex, 0))
        return above[dex]

    return lambda dex: sum(from_above(child, (dex,)) for child in inputs.evolutions.get(dex, ())
                           if child != dex) if dex in held else 0


def trained(entry):
    """Whether a Pokémon has TRAINED_STAT_EXP or more stat experience."""
    return sum(entry.stat_exp) >= TRAINED_STAT_EXP


def held_for_good(entry):
    """Whether a trained copy keeps its Trained floor beside a more trained one: a shiny, or a
    legendary or one-time event Pokémon."""
    return entry.origin == 'legendary' or shiny(entry)


def shiny(entry):
    return len(entry.dvs) == 5 and is_shiny({'dvs': list(entry.dvs)})


def _rate(entries, inputs, needed):
    groups = defaultdict(list)
    for entry in entries:
        if not entry.egg:
            groups[entry.group].append(entry)
    rows = {}
    for group, copies in groups.items():
        # Breeding stock and offered partners hold a role for their best ROLE_COPIES only.
        plain = {entry: sum(points for _, points in parts(entry, inputs)) for entry in copies}
        stock = sorted((entry for entry in copies if entry.stock and not entry.role), reverse=True,
                       key=lambda entry: (plain[entry], sum(entry.dvs), entry.experience, entry.level))
        roles = {entry for entry in copies if entry.role} | set(stock[:ROLE_COPIES])
        rated = [Rated(entry, 0, parts(entry, inputs, entry in roles), rarity=rarity_of(entry, inputs))
                 for entry in copies]
        for row in rated:
            row.score = sum(points for _, points in row.parts)
        rated.sort(key=_rank, reverse=True)
        # The rarest copy stays too when another part, such as a gift's, puts a commoner copy first.
        known = [row for row in rated if row.rarity is not None]
        rarest = min(known, key=lambda row: row.rarity) if known else None
        # The species' one Trained floor: its most trained copy, the higher ranked on a tie.
        most_trained = max((row for row in rated if trained(row.entry)), default=None,
                           key=lambda row: (sum(row.entry.stat_exp), row.entry.experience))
        # The adventure's own copy, or the copies its family needs, plus one for each linked adventure
        # that lacks the species, so a copy is left to give.
        need = needed(group[0])
        own = need - inputs.demand.get(group[0], 0)
        if group[0] in inputs.focus:
            # Only the hunt's best candidate. A plainer copy stays a spare, so a hunt for a better
            # one can make room by releasing it.
            rated[0].parts.append(('Focus', WEIGHTS['focus']))
            rated[0].score += WEIGHTS['focus']
        for index, row in enumerate(rated):
            if index == 0:
                row.status, row.reason = 'floor', 'Only copy' if len(rated) == 1 else 'Best copy'
                if len(rated) > 1 and group[0] in inputs.focus:
                    # The best candidate of an open hunt stays until the hunt ends.
                    row.reason = HUNT_BEST
            elif row.entry.role or (row.entry in roles and not row.entry.trade):
                # A plan's trainee, partner or stock within ROLE_COPIES. Only an owner's request takes it. A
                # trade's stock holds no floor, but the one copy the trade will hand over does.
                row.status, row.reason = 'floor', 'Plan role'
            elif row is rarest and (rated[0].rarity is None or row.rarity < rated[0].rarity):
                row.status, row.reason = 'floor', 'Rarest copy'
            elif trained(row.entry):
                # Training is hours of play a new catch cannot make up, so only an owner's request takes
                # the most trained copy of a species, or a trained shiny or event Pokémon. Each other
                # trained copy goes after every spare. A Red PC once held 21 trained Kabutops, each a
                # floor, and with all 240 slots locked it caught nothing for a day.
                floor = row is most_trained or held_for_good(row.entry)
                row.status, row.reason = 'floor' if floor else 'kept', 'Trained'
            elif index < need or row.entry in roles:
                row.status = 'kept'
                if row.entry not in roles:
                    # A copy a later stage of its family still needs, then the copies for trade.
                    row.reason = FAMILY if index < own else SUPPLY
            if len(rated) <= need and row.reason in BETTER:
                # While the PC holds no more copies than it needs, each is kept whatever its rank, so a
                # new copy need not be rarer to be kept (verdict). The battle then keeps every copy a hunt
                # for a short species opens for. A Crystal hunt cast its Super Rod 65 times in an hour
                # while each Dratini that ranked first was "Not rare enough".
                row.reason = 'Needed'
            if row.entry.locked:
                row.status, row.reason = 'floor', 'Keep'
            elif row.entry.slot is None:
                row.status, row.reason = 'floor', 'In the party'
            elif (row.entry.slot != INCOMING and len(row.entry.dvs) == 5
                  and (row.entry.dex, row.entry.dvs) in inputs.team):
                # Deposited from the party at this visit, as Soak Red's level 43 Weezing was before its release.
                # A copy not held yet is not in the party, whatever its DVs.
                row.status, row.reason = 'floor', 'Team member'
            rows[row.entry] = row
    for entry in entries:
        if entry.egg:
            rows[entry] = Rated(entry, 0, [], 'floor', 'Egg')
    return [rows[entry] for entry in entries]


@dataclass(frozen=True)
class Worth:
    """What a new copy is worth: whether the PC keeps it if it is taken now, why, its rarity and the
    rarest held copy's, its score, the held Pokémon the PC visit it brings would release, cheapest
    first, and the score parts for the journal."""
    keep: bool
    reason: str
    rarity: float | None = None
    best: float | None = None
    score: int = 0
    replaces: tuple = ()
    reasons: tuple = ()


# Floors a new copy earns only by being better than what is held.
BETTER = ('Best copy', 'Rarest copy', HUNT_BEST)
# The reasons a kept copy moves the adventure on, so its catch or receive writes an improve row
# (progress_events). A new entry writes its own dex row.
IMPROVES = frozenset({'Rarer', 'Shiny', FAMILY, 'Needed'})


def locked(row):
    """Whether a Pokémon is invested and never a spare: Keep-locked, trained, named by a running plan,
    or the best candidate of an open hunt. A hatch is not locked by hatching. Family demand and the
    plan's needs keep it, as any other copy."""
    entry = row.entry
    return bool(entry.locked or entry.role or trained(entry) or row.reason == HUNT_BEST)


def gives(row):
    """Whether a trade may give a held Pokémon away: a spare, or a copy kept for a linked adventure that
    lacks the species, and never a locked one. The only copy of a species is the owner's choice
    (the last copy settings) and is not counted here."""
    return (row.status == 'spare' or row.reason == SUPPLY) and not row.entry.egg and not locked(row)


def worth_levels(rated, entry, stages, role, experience):
    """Whether the PC would keep the held ``entry`` once levels made it each species of ``stages``, the
    Pokédex numbers of the evolutions ahead in order, or its own with none left. ``rated`` is the PC as the
    next release rates it (rate). At the last stage the copy counts as level 100, with the ``experience`` its
    species has there.

    Training asks this before it picks a copy. An only copy of an early stage is a floor, but it evolves into
    a species with a better copy and is a spare there. The PC let such copies go, the empty early stage was
    caught again and the levels were spent again. A training project ends every ten levels, so each stage
    counts, not only the last. A copy kept only as 'Trained' still goes once the spares are gone, so it
    counts as leaving.

    A training project's own role ends with it. ``role`` says whether another plan relies on the copy."""
    if rated.unrated:
        return True
    for dex in stages:
        moved = replace(entry, slot=INCOMING, group=group(dex, entry.dvs), role=role)
        needed = copies_needed(rated.held - Counter([entry.dex]) + Counter([dex]), rated.inputs)
        peers = [row.entry for row in rated if row.entry is not entry and row.entry.group == moved.group]
        if dex == stages[-1]:
            moved = replace(moved, level=100, experience=experience)
        # Last, so a full tie goes to the copy that is there already.
        row = _rate([*peers, moved], rated.inputs, needed)[-1]
        if row.status == 'spare' or row.status == 'kept' and row.reason == 'Trained':
            return False
    return True


def worth(rows, *, missing=False, headroom=None, active_box=None, room=None, story=False):
    """The one worth call for a new copy, the last of ``rows``: the PC rated as the next release rates
    it. The copy may be a phantom whose DVs are not rolled yet, as a return or a gift is before it
    arrives. Then it beats held copies only through a plan, its family or by being the first.

    A missing Pokédex entry and a shiny are kept. Otherwise the copy is kept when it is not a spare: a
    plan or its evolution family needs it, or it is at least RARITY_STEP times rarer than
    the rarest copy of its species held. ``headroom`` is the free box slots before it, or None when the
    snapshot does not show them, and the copy is not kept when the PC visit it brings would release it
    or a rarer copy (pushes_out). ``room`` is the free party and box slots a catch may fill, and the
    last UPGRADE_RESERVE of them take only an upgrade (reserve_allows). With no slot free and nothing
    that may go, the PC is full of locked Pokémon and the answer is FULL_LOCKED, so the producer parks.
    Rarity has no level term, so a higher level copy is no better.

    ``story`` is True for a catch before the Champion. A copy only its family would keep is not caught
    then (STORY_FIRST), nor one kept only as 'Needed' unless it is rarer, as it would have to be if the
    PC held what it needs. The Pokédex waits for the story and each extra catch battle costs the walk
    HP and PP. The PC still keeps a family copy it holds, so a gift or a return is unchanged."""
    row = rows[-1]
    held = rows[:-1]
    reasons = tuple(label for label, points in row.parts if points) + ((row.reason,) if row.reason else ())
    extra = dict(score=row.score, reasons=reasons)
    if room is not None and deadlocked(held, room):
        return Worth(False, FULL_LOCKED, row.rarity, **extra)
    needed = 0 if headroom is None else catch_visit(headroom, len(requested(rows)))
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
    """Whether training is worth its frames where the trainee's next level takes ``battles`` wild
    battles: no more than TRAINING_BATTLES. None, when the cartridge's tables are not known, trains."""
    return battles is None or battles <= TRAINING_BATTLES


def full_alert(box_counts, waiting=()):
    """The journal text once the PC fills with locked Pokémon: DEADLOCK, the box counts and the goals
    ``waiting`` for room."""
    counts = list(box_counts or ())
    text = f'{DEADLOCK} {len(counts)} boxes hold {sum(counts)} Pokémon.'
    waiting = [goal for goal in waiting if goal]
    return text + (f" Waiting for room: {', '.join(waiting)}." if waiting else '')


def catch_visit(headroom, requests=0):
    """The ``needed`` the release path passes to ``releases`` once one more Pokémon is boxed, or 0
    while the boxes still keep their reserve. ``headroom`` is the free box slots before it and
    ``requests`` the owner's release requests, which the visit takes too."""
    from .planning.ledger import box_wanted
    after = headroom - 1
    return max(box_wanted(after, True), requests, 1) if box_wanted(after, False) else 0


class VisitTeam:
    """The (dex, DVs) of every party member seen since the player entered the current map, for
    Inputs.team. A PC visit happens on one map, so a member deposited there is no spare until a later
    visit, however the menus open and close between the deposit and the release."""

    def __init__(self):
        self.where, self.keys, self.errands = None, frozenset(), frozenset()

    def observe(self, where, keys):
        same = where == self.where
        self.errands = self.errands if same else frozenset()
        self.keys = (frozenset(keys) - self.errands) | (self.keys if same else frozenset())
        self.where = where
        return self.keys

    def errand(self, key):
        """A boxed spare withdrawn at this visit only for one PC step, as the Gen II item route takes its
        item off, is no team member unless it already was one. A trainee, a League partner or any other
        Pokémon withdrawn for a role is never an errand, so it stays a team member."""
        self.errands |= {key}


# Free slots, across the party and every box, that only an upgrade may fill. When the boxes fill with
# only copies, as Silver's did, the last slot still lets a better copy in, and the copy it replaces
# goes at the next release.
UPGRADE_RESERVE = 1


def upgrade(rows):
    """Whether the new copy, the last of ``rows``, is a strictly better copy of its species: a kept shiny,
    or one at least RARITY_STEP times rarer than the rarest copy held, and a copy it replaces may now go
    (may_go). Its rarity decides and not its reason, since a copy the PC still needs is 'Needed'
    whatever its rank (_rate)."""
    same, _ = held_copies(rows)
    return (shiny(rows[-1].entry) or rarer(rows)) and verdict(rows).keep and any(may_go(row) for row in same)


def rarer(rows):
    """Whether the new copy, the last of ``rows``, is at least RARITY_STEP times rarer than the rarest
    held copy of its species, or the first with DVs to rate."""
    new = rows[-1]
    _, best = held_copies(rows)
    return new.rarity is not None and (best is None or new.rarity * RARITY_STEP <= best)


def held_copies(rows):
    """The held copies of the new copy's species, the new copy being the last of ``rows``, and the
    rarest one's rarity, or None when none has DVs to rate."""
    candidate = rows[-1].entry
    same = [other for other in rows[:-1] if other.entry.group == candidate.group and not other.entry.egg]
    return same, min((other.rarity for other in same if other.rarity is not None), default=None)


def reserve_allows(rows, room, *, missing=False):
    """Whether a catch of the new copy, the last of ``rows``, may take a slot when ``room``, the free
    party and box slots, is down to UPGRADE_RESERVE. Only an upgrade may. A missing entry, and any
    catch with its own rule, may also when a release can follow it, so the slot comes back. None for
    ``room`` allows every catch."""
    if room is None or room > UPGRADE_RESERVE or upgrade(rows):
        return True
    return (missing or rows[-1].entry.role) and any(row is not rows[-1] for row in releases(rows, 1))


# The help request both gens raise when a missing entry is left uncaught for want of a slot.
BOXES_FULL = 'Boxes full'


def boxes_full(refused, room):
    """Whether to ask the owner for help: a missing entry was ``refused`` its catch by reserve_allows and
    ``room``, the free party and box slots, is still down to UPGRADE_RESERVE."""
    return bool(refused) and room is not None and room <= UPGRADE_RESERVE


def verdict(rows, *, missing=False, needed=0, active_box=None):
    """Whether the PC keeps the new copy, the last of ``rows``, at a visit that releases ``needed``
    Pokémon (worth, before its reserve rule)."""
    row = rows[-1]
    if missing:
        return Worth(True, 'New entry', row.rarity)
    if shiny(row.entry):
        return Worth(True, 'Shiny', row.rarity)
    if row.entry.group == (UNOWN, 0):
        # An Unown without DVs names no letter (group), so it is neither a held letter's copy nor a new one.
        return Worth(False, 'DVs not known')
    if row.reason == UNRATED:
        return Worth(False, UNRATED)
    _, best = held_copies(rows)
    if row.status == 'spare':
        return Worth(False, SPARE, row.rarity, best)
    if row.entry.role:
        # A ready trade's give, caught because no held copy may go (collection.catch_worth). Its role
        # ranks it first, but the trade takes any copy, so it need not be rarer than the held ones.
        found = Worth(True, 'Plan role', row.rarity, best)
    elif row.reason in BETTER:
        # A held copy without DV data, as in a compact snapshot, is not counted.
        if best is None:
            found = Worth(row.rarity is not None, 'Rarer' if row.rarity is not None else 'DVs not known', row.rarity)
        elif row.rarity is None:
            return Worth(False, 'DVs not known', None, best)
        else:
            rarer = row.rarity * RARITY_STEP <= best
            found = Worth(rarer, 'Rarer' if rarer else 'Not rare enough', row.rarity, best)
    else:
        found = Worth(True, row.reason or 'Needed', row.rarity, best)
    if found.keep and pushes_out(rows, needed, active_box):
        return Worth(False, PUSHES_OUT, row.rarity, best)
    return found


def may_go_for(row, rarity):
    """Whether the PC visit a catch brings may release ``row``, of any species, for a new copy of
    ``rarity``: an owner's request, which goes whatever is caught, a copy with no DVs to rate, or
    one at least as common as the new copy. The battle asks it with the wild copy's rarity
    (pushes_out), and a hunt for a linked adventure's copy with WORST_WILD before it meets one, so it
    never opens for a copy its battles would run from."""
    return bool(row.entry.requested) or row.rarity is None or rarity is None or row.rarity >= rarity


def added_release(rows, needed, active_box=None):
    """The release the catch of the new copy, last in ``rows``, adds to the visit ``releases`` makes:
    the ``needed``-th lowest in value, or the highest of fewer when the PC holds fewer that may go, and
    None when it holds none. The ones before it go whatever is caught, so a catch is charged with this
    one alone (pushes_out, release_bar)."""
    chosen = releases(rows, needed, active_box) if needed > 0 else []
    before = {id(row) for row in releases(rows, len(chosen) - 1, active_box)}
    return next((row for row in chosen if id(row) not in before), None)


def pushes_out(rows, needed, active_box=None):
    """Whether the visit ``releases`` would make with the new copy last in ``rows`` takes that copy,
    or adds a release (added_release) it may not go for (may_go_for). A ready trade's give, a copy with
    a plan role (collection.catch_worth), is handed over at once, so the release it adds pays for the
    Pokémon the trade brings and its own rarity is not compared."""
    if needed <= 0:
        return False
    new = rows[-1]
    if any(row is new for row in releases(rows, needed, active_box)):
        return True
    added = added_release(rows, needed, active_box)
    return added is not None and not may_go_for(added, None if new.entry.role else new.rarity)


def release_bar(rows, needed, active_box=None):
    """The rarity a new copy, last in ``rows``, must not be above for the visit it brings to release no
    rarer copy (pushes_out): the rarity of the release the catch adds (added_release), or None when the
    visit adds none, or adds the new copy, a request or a copy with no DVs to rate, or the new copy is a
    trade's give."""
    added = added_release(rows, needed, active_box)
    if added is None or added is rows[-1] or rows[-1].entry.role or may_go_for(added, math.inf):
        return None
    return added.rarity


REFUSED = ('Keep', 'In the party', 'Team member', 'Egg')
ORDER = {'spare': 1, 'kept': 2}


def may_go(row):
    """Whether a release may take it. An owner's request may take a best copy, and the last copy of a
    species only when the confirm named it, but never a Keep, party or egg Pokémon."""
    asked = row.entry.requested
    if asked and row.reason not in REFUSED:
        return row.reason != 'Only copy' or asked == LAST_COPY
    return row.status in ORDER


def queue(rated):
    """Pokémon that may go, in release order: owner requests, then spares and then kept copies, each lowest score first."""
    return sorted(filter(may_go, rated), key=lambda row: (not row.entry.requested, ORDER.get(row.status, 0),
                                                          _rank(row), row.entry.slot or ()))


def requested(rated):
    """The owner's release requests a release may take, in release order. Each one starts a PC visit."""
    return queue(row for row in rated if row.entry.requested)


def refill_takes(row, headroom):
    """Whether a PC visit with ``headroom`` free box slots lets ``row`` go next. A visit frees slots up
    to the refill mark, but a copy kept for a plan, its family or a linked adventure goes only while the
    boxes are below their reserve. Past it the visit takes spares and the owner's requests alone, since
    a kept copy let go only for the refill is caught again once the room is there."""
    from .planning.ledger import box_wanted
    return bool(row.entry.requested) or row.status != 'kept' or bool(box_wanted(headroom, False))


def releases(rated, needed, active_box=None, kept=None):
    """The ``needed`` lowest-value releases, ordered for one PC visit.

    The lowest score goes first, of any species and in any box, since a release cannot be undone and
    a box change only costs frames. Only copies with the same score choose by box: the open box first,
    then the box holding the most of them. The visit takes the owner's requests first, then
    the open box, then the box holding the most of the chosen ones. With ``kept`` set, copies kept for
    a plan, its family or a linked adventure fill only what is left of ``kept`` after the spares and
    requests (refill_takes).
    """
    candidates = list(filter(may_go, rated))
    tier = lambda row: (not row.entry.requested, ORDER.get(row.status, 0), row.score)  # noqa: E731
    per_tier = Counter((tier(row), row.entry.slot[0]) for row in candidates)
    order = lambda row: (tier(row), row.entry.slot[0] != active_box, -per_tier[tier(row), row.entry.slot[0]],  # noqa: E731
                         _rank(row), row.entry.slot)
    chosen = sorted(candidates, key=order)[:max(needed, 0)]
    if kept is not None:
        free = [row for row in chosen if row.entry.requested or row.status != 'kept']
        held = [row for row in chosen if not row.entry.requested and row.status == 'kept']
        chosen = free + held[:max(kept - len(free), 0)]
    per_box = Counter(row.entry.slot[0] for row in chosen)
    # Owner requests stay in front, so one never waits past a visit behind spares from another box.
    return sorted(chosen, key=lambda row: (not row.entry.requested, row.entry.slot[0] != active_box,
                                           -per_box[row.entry.slot[0]], row.entry.slot))


SHOWN = 5


def annotate(rated, active_box=None):
    """The PC tab's view of each boxed Pokémon by (box, position): its score, the breakdown, its status
    and its place among the next SHOWN releases."""
    upcoming = {row.entry.slot: index + 1 for index, row in enumerate(releases(rated, SHOWN, active_box))}
    return {row.entry.slot: {'score': row.score, 'text': row.describe(), 'status': row.status,
                             'reason': row.reason, 'next': upcoming.get(row.entry.slot),
                             'requested': row.entry.requested or None}
            for row in rated if row.entry.slot is not None}


MOVED = 'That Pokémon has moved. Refresh the PC and try again.'


def pc_request(rated, slot, key, keyof, named, confirm=''):
    """The request for the boxed Pokémon at ``slot`` whose family key ``keyof`` gives as ``key`` (request_value).

    ``named`` are the slots of every held copy the request's trade key names. It must be this one alone,
    so the request takes one Pokémon. Twins alike in every stat share a key, so neither can be asked for.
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


def full_notice(store, blocked, free):
    """Whether to journal DEADLOCK now: once when the PC fills with nothing that may go, and again only
    after room has come back, ``free`` being the free box slots. The mark is kept in the store, so a
    restart does not repeat it. Only a free slot clears it. A policy restored from a save starts with
    its flag clear until it next looks for room, and a Red that won the League every minute with a
    full PC journaled the notice once for each win."""
    logged = bool(store.read('pc_deadlock_logged'))
    if blocked and not logged:
        store.set('pc_deadlock_logged', True)
        return True
    if logged and free > 0:
        store.set('pc_deadlock_logged', False)
    return False


def deadlocked(rated, free):
    """Whether the PC is full, ``free`` being its free slots, and no Pokémon may go: every one is
    Keep-locked, a plan's, in the party or the last copy of its species."""
    return free <= 0 and not queue(rated)
