"""One value for every Pokémon in the PC, and one rule for making room, in all six games.

With fewer than ``planning.ledger.LOW`` places free, the least valuable leave until ``ROOM`` are free again (step).
One Pokémon of each species stays (order), and so do Keep-locked ones, eggs, the party and the copies a plan relies on.
So whatever comes in over thousands of hours, all that stays fits the PC.

``worth`` is the one worth call (docs/design/goal-system.md, section 5). Every producer must ask it
before it takes a Pokémon. It reads the same rows as a release, with the new copy last.
"""
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property

from pokecore.dvs import is_perfect, is_shiny

from .rarity import RatingUnavailable, generic

LEGENDARY_DEX = frozenset({144, 145, 146, 150, 151, 243, 244, 245, 249, 250, 251})


def held_origin(dex, *, reward=False, gift=False, stranger=False):
    """The origin a copy of ``dex`` carries in the PC. ``stranger`` is a trainer not linked.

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
# How many times rarer than the rarest held copy a new copy must be.
RARITY_STEP = 2
# The commonest DVs a hunt can meet, rarity 1 for every species.
WORST_WILD = (0, 0, 0, 0, 0)
LAST_COPY = 'last copy'
UNRATED = 'Not rated'
DEADLOCK = ('The PC is full, and every Pokémon in it is one worth keeping, so none is let go. The game goes on with the '
            'Pokémon in the party.')
# No slot is free and nothing may go, so the producer must park.
FULL_LOCKED = 'PC full'
BEST, FAMILY = 'Best copy', 'Family'
# Kept for a linked adventure that lacks the species. It is the copy a trade gives.
SUPPLY = 'For trade'
LETTER, BESIDE, PERFECT, WINNER = 'Another letter', 'Beside its shiny', 'Perfect DVs', 'Most League wins'
GOES = 'Goes when room is needed'
# Where a Pokémon stands, by its reason (Rated.place).
PLACES = {
    'Keep': 'Stays: never traded or released',
    'Egg': 'Stays: an egg',
    'Plan role': 'Stays: a plan uses it',
    'Needed': 'Stays: more of its species are needed',
    UNRATED: 'Stays: its value is not known',
    FAMILY: 'Goes late: kept for a missing Pokédex entry',
    SUPPLY: 'Goes late: kept for a linked adventure',
    LETTER: 'Goes late: one more Unown letter',
    BESIDE: 'Goes last: its shiny still trains',
    PERFECT: 'Stays: perfect',
    WINNER: 'Stays: most League wins',
}
STORY_FIRST = 'Story first'
SPARE, NOT_RARER = 'Spare', 'Not rare enough'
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
    """What the adventure wants. ``demand`` maps a dex number to the copies linked adventures need.
    ``rarity(dex, dvs)`` gives a rarity or None. ``team`` holds the
    (dex, DVs) of the party as the PC visit began, so a member deposited at this visit is no spare. ``evolutions``
    maps a dex number to those it evolves into, and ``owned`` is the Pokédex, or None to leave family demand out."""
    demand: dict = field(default_factory=dict)
    rarity: object = generic
    team: frozenset = frozenset()
    evolutions: dict = field(default_factory=dict)
    owned: frozenset | None = None
    wanted: frozenset = frozenset()    # The (dex, DVs) of the extra shinies linked adventures would take.
    winner: tuple | None = None    # The (dex, DVs) of the one with the most Elite Four wins (league_partners.champion).


@dataclass
class Rated:
    entry: Entry
    # floor (never released automatically), kept (needed copy, after every spare) or spare
    status: str = 'spare'
    reason: str = ''
    rarity: float | None = None
    wanted: bool = False    # An extra shiny (extra_shiny) a linked adventure would take.
    winner: bool = False    # It is Inputs.winner.

    def describe(self):
        """How rare it is, such as "1 in 512 has DVs at least this rare"."""
        if self.rarity is None:
            return 'Its DVs are not known'
        one_in = round(1 / self.rarity)
        return 'Its DVs are common' if one_in < 2 else f'1 in {one_in:,} has DVs at least this rare'

    def place(self):
        """One line on where it stands, for the PC page."""
        if self.status == 'spare':
            return GOES
        if self.reason == BEST:
            return 'Stays: ' + ('best shiny' if shiny(self.entry) else 'level 100' if self.entry.level >= 100 else 'best of its species')
        return PLACES.get(self.reason) or ('Stays: ' + self.reason.lower() if self.status == 'floor' else 'Goes late: a plan uses it')


def rarity_of(entry, inputs=Inputs()):
    """The share of copies of the family that score at least as well as ``entry``, or None."""
    if len(entry.dvs) != 5 or entry.egg:
        return None
    return inputs.rarity(entry.dex, entry.dvs)


def leaving(entry):
    """Whether a person or a trade is about to take it, so it is no copy that stays."""
    return bool(entry.requested or entry.trade)


# Past it a copy is on its way to level 100 and no rarer one takes its place, or a long run would never finish any.
CLIMBS = 50


def climbed(level):
    return level if level > CLIMBS else 0


def order(row):
    """What makes one copy of a species better than another: the level past CLIMBS, then rarer DVs, then its experience.
    One that is ``leaving`` is behind any that stays."""
    entry = row.entry
    return (not leaving(entry), climbed(entry.level), -(row.rarity or 1), sum(entry.dvs), entry.experience,
            entry.level)


def keeper(rows):
    """The one of ``rows``, one species, that stays whatever comes in: its best shiny, or its best one without any. It is
    the one that trains toward level 100."""
    return max((row for row in rows if not row.entry.egg), default=None,
               key=lambda row: (not leaving(row.entry), shiny(row.entry), *order(row)))


class Rating(list):
    """Rated rows in the order given, with their ``inputs``, which a trade ships to the other adventure
    (trade/worth.py). ``held`` counts by dex number, ``needed`` is copies_needed, and
    ``unrated`` marks a PC no rarity could be read for. ``answers`` holds the last one of each added species (_answer),
    which the next rating takes over."""

    def __init__(self, rows, inputs, needed, held, unrated=False, answers=None):
        super().__init__(rows)
        self.answers = {} if answers is None else answers
        self.inputs, self.needed, self.held, self.unrated = inputs, needed, held, unrated

    @cached_property
    def places(self):
        """{dex number: row indexes}."""
        places = defaultdict(list)
        for place, row in enumerate(self):
            places[row.entry.dex].append(place)
        return places

    def short(self, dex):
        """How many more copies of ``dex`` the PC keeps whatever their rank."""
        return max(0, self.needed(dex) - self.held[dex])

    def adding(self, extra):
        """This rating with the ``extra`` rows last. Must equal a full ``rate``. A copy changes only its own
        species and, through family_need, its earlier stages, so only those are rated again."""
        extra = list(extra)
        held = self.held.copy()
        held.update(entry.dex for entry in extra if not entry.egg)
        needed = copies_needed(held, self.inputs)
        moved = {dex for dex in self.earlier_stages({entry.dex for entry in extra}) if needed(dex) != self.needed(dex)}
        places = sorted(place for dex in moved | {entry.dex for entry in extra} for place in self.places.get(dex, ()))
        try:
            if self.unrated:
                raise RatingUnavailable
            fresh = self._answer([self[place].entry for place in places] + extra, extra, needed)
        except RatingUnavailable:
            return rate([row.entry for row in self] + extra, self.inputs)
        rows = [*self, *fresh[len(places):]]
        for place, row in zip(places, fresh):
            rows[place] = row
        return Rating(rows, self.inputs, needed, held)

    def _answer(self, entries, extra, needed):
        """``_rate`` of ``entries`` with the ``extra`` ones last. Each plan asks this for dozens of species, and most of
        them still stand as at the last one."""
        key, wants = tuple(entry.dex for entry in extra), [needed(entry.dex) for entry in entries]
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
        """{dex number: rows} for the species this rating still holds for."""
        if self.unrated or inputs.rarity != self.inputs.rarity:
            return {}
        before, now = defaultdict(list), defaultdict(list)
        for row in self:
            if not row.entry.egg:
                before[row.entry.dex].append(row)
        for entry in entries:
            if not entry.egg:
                now[entry.dex].append(entry)
        winners = {inputs.winner} ^ {self.inputs.winner}
        moved = {dex for dex, _ in (inputs.team ^ self.inputs.team) | (inputs.wanted ^ self.inputs.wanted) | (winners - {None})}
        return {dex: [row if entry == row.entry and same_record(entry.record, row.entry.record) else replace(row, entry=entry)
                      for entry, row in zip(copies, before[dex])]
                for dex, copies in now.items()
                if len(copies) == len(before[dex]) and dex not in moved and needed(dex) == self.needed(dex)
                and inputs.demand.get(dex) == self.inputs.demand.get(dex)
                and all(alike(entry, row.entry) for entry, row in zip(copies, before[dex]))}


def alike(entry, other):
    """Whether both rate the same. A release moves every copy behind it up a slot, which changes no value."""
    return entry == other or not {entry.slot, other.slot} & {None, INCOMING} and replace(entry, slot=other.slot) == other


def same_record(record, other):
    """Whether one stands for the other. Generation I builds its records anew for each rating, so equal ones do."""
    return record is other or isinstance(record, dict) and record == other


def rate(entries, inputs=Inputs(), last=None):
    """A Rating of ``entries`` in the order given. ``last`` is an earlier Rating to reuse (standing).

    When ``inputs.rarity`` raises RatingUnavailable, every row is a floor marked UNRATED, so only an owner's
    request may release. The only copy of a species keeps its reason, so a request still needs the last-copy
    confirm."""
    held = Counter(entry.dex for entry in entries if not entry.egg)
    needed = copies_needed(held, inputs)
    try:
        last = last or Rating((), inputs, needed, held)
        kept = {dex: iter(rows) for dex, rows in last.standing(entries, inputs, needed).items()}
        new = [entry for entry in entries if not entry.egg and entry.dex not in kept]
        fresh = iter(_rate(new, inputs, needed) if new else ())
        return Rating([egg_row(entry) if entry.egg else next(kept.get(entry.dex, fresh)) for entry in entries],
                      inputs, needed, held, answers=last.answers)
    except RatingUnavailable:
        return Rating([unrated_row(entry, held) for entry in entries], inputs, needed, held, unrated=True)


def unrated_row(entry, held):
    return Rated(entry, 'floor', 'Egg' if entry.egg else 'Keep' if entry.locked else 'In the party' if entry.slot is None
                 else 'Only copy' if held[entry.dex] == 1 else UNRATED)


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


def claimed(entry):
    """Whether a person, a trade or a plan may take it away."""
    return bool(entry.locked or entry.requested or entry.stock or entry.role)


def extra_shiny(row):
    """Whether ``row`` is a boxed shiny that may go, since the best one of its species stays."""
    return row.status == 'spare' and shiny(row.entry) and row.entry.slot not in (None, INCOMING)


def better_shiny_stays(rated, row):
    """Whether another shiny of ``rated`` that stays is better than the shiny ``row``. A trade asks it once the one it
    sends is in the party, where no copy counts as spare."""
    return any(other.entry.dex == row.entry.dex and shiny(other.entry) and not leaving(other.entry)
               and order(other) >= order(row) for other in rated if other is not row)


def may_use_up(rated, row):
    """Whether ``row`` may be gone for good, as by an evolution. Its species keeps another one then: one at level 100 if
    ``row`` is, a shiny at least as good if it is a shiny, and a perfect one if it is perfect. The one with the most
    League wins may not. Whatever uses a Pokémon up must ask this."""
    others = [other.entry for other in rated if other is not row and other.entry.dex == row.entry.dex
              and not other.entry.egg and not leaving(other.entry)]
    return (bool(others) and not row.winner and (row.entry.level < 100 or any(entry.level >= 100 for entry in others))
            and (not shiny(row.entry) or better_shiny_stays(rated, row))
            and (not perfect(row.entry) or any(map(perfect, others))))


def shiny(entry):
    return len(entry.dvs) == 5 and is_shiny({'dvs': list(entry.dvs)})


def perfect(entry):
    return is_perfect({'dvs': list(entry.dvs)})


def prize(entry):
    """'shiny', 'perfect' or ''."""
    return 'shiny' if shiny(entry) else 'perfect' if perfect(entry) else ''


def stays(entry, inputs):
    """Why no value counts and the copy is a floor, or ''."""
    if entry.locked:
        return 'Keep'
    if entry.slot is None:
        return 'In the party'
    # Deposited from the party at this visit.
    team = entry.slot != INCOMING and len(entry.dvs) == 5 and (entry.dex, entry.dvs) in inputs.team
    return 'Team member' if team else ''


def _ranked(copies, inputs):
    """The rows of ``copies`` of one species, the best first."""
    return sorted((Rated(entry, rarity=rarity_of(entry, inputs), winner=(entry.dex, entry.dvs) == inputs.winner)
                   for entry in copies), key=order, reverse=True)


def _standing_out(rated):
    """Of ``rated``, one species: the one that stays, {id: the reason} of those that stay beside it, and the plain level
    100 that goes late while the shiny that stays still trains, or None."""
    best = keeper(rated)
    marked = {id(row): WINNER for row in rated if row.winner and not leaving(row.entry)}
    flawless = next((row for row in rated if perfect(row.entry) and not leaving(row.entry)), None)
    if flawless and not perfect(best.entry):
        marked[id(flawless)] = PERFECT
    marked.pop(id(best), None)
    beside = next((row for row in rated if not shiny(row.entry) and row.entry.level >= 100), None)
    return best, marked, beside if shiny(best.entry) and best.entry.level < 100 else None


def egg_row(entry):
    return Rated(entry, 'floor', 'Egg')


def _rate(entries, inputs, needed):
    species = defaultdict(list)
    for entry in entries:
        if not entry.egg:
            species[entry.dex].append(entry)
    rows = {entry: egg_row(entry) for entry in entries if entry.egg}
    for dex, copies in species.items():
        need, own = needed(dex), needed(dex) - inputs.demand.get(dex, 0)
        rated = _ranked(copies, inputs)
        best, marked, beside = _standing_out(rated)
        # The one that stays comes first, and those beside it last, since no trade gives them and they cover no linked
        # game's wish.
        rated = sorted(rated, key=lambda row: (row is not best, id(row) in marked))
        stock = [row.entry for row in rated if row.entry.stock and not row.entry.role][:ROLE_COPIES]
        letters = set()
        for index, row in enumerate(rated):
            entry = row.entry
            if row is best:
                row.status, row.reason = 'floor', 'Only copy' if len(rated) == 1 else BEST
            elif entry.role or entry in stock and not entry.trade:
                # A trade's stock holds no floor, but the one copy the trade will hand over does.
                row.status, row.reason = 'floor', 'Plan role'
            elif id(row) in marked:
                row.status, row.reason = 'kept', marked[id(row)]
            elif row is beside:
                # Before the supply, or a trade could take the only level 100.
                row.status, row.reason = 'kept', BESIDE
            elif index < need or entry in stock:
                row.status, row.reason = 'kept', '' if entry in stock else FAMILY if index < own else SUPPLY
            elif dex == UNOWN and entry.group not in letters:
                row.status, row.reason = 'kept', LETTER
            if len(rated) <= need and row.reason == BEST:
                # While copies are short, a new one need not be rarer to be kept (verdict), so a hunt for a
                # short species keeps what it meets.
                row.reason = 'Needed'
            letters.add(entry.group)
            row.wanted = extra_shiny(row) and (dex, entry.dvs) in inputs.wanted
            if reason := stays(entry, inputs):
                row.status, row.reason = 'floor', reason
            rows[entry] = row
    return [rows[entry] for entry in entries]


@dataclass(frozen=True)
class Worth:
    """Whether the PC keeps a new copy if it is taken now, and why. The releases are those its PC visit would
    make, cheapest first."""
    keep: bool
    reason: str
    rarity: float | None = None
    best: float | None = None
    replaces: tuple = ()


# The reasons that write an improve row (progress_events), which also counts as progress for the stall alarm. A new entry
# writes its own dex row.
IMPROVES = frozenset({'Rarer', 'Shiny', FAMILY, 'Needed', 'Only copy', PERFECT})


def gives(row):
    """Whether a trade may give a held Pokémon away. The only copy of a species is the owner's choice and is
    not counted here."""
    return (row.status == 'spare' or row.reason == SUPPLY) and not (row.entry.egg or row.entry.locked or row.entry.role)


def worth_levels(rated, entry, stages, role, experience):
    """Whether the PC would keep the held ``entry`` once levels made it each species of ``stages``.

    ``stages`` are the Pokédex numbers of the evolutions ahead in order, or its own with none left. At the
    last one the copy counts as level 100 with that ``experience``, or as it is without one. An only copy of
    an early stage stays but can be a spare once it evolves, and the levels are lost. A training turn can
    end at any stage, so each one counts. Beside a shiny the shiny trains instead. ``role`` says
    whether another plan than the training relies on the copy."""
    if rated.unrated:
        return True
    for dex in stages:
        moved = replace(entry, slot=INCOMING, group=group(dex, entry.dvs), role=role)
        needed = copies_needed(rated.held - Counter([entry.dex]) + Counter([dex]), rated.inputs)
        peers = [row.entry for row in rated if row.entry is not entry and row.entry.dex == dex and not row.entry.egg]
        if dex == stages[-1] and experience is not None:
            moved = replace(moved, level=100, experience=experience)
        # Last, so a full tie goes to the copy that is there already.
        row = _rate([*peers, moved], rated.inputs, needed)[-1]
        if row.status == 'spare' or row.reason in (BESIDE, LETTER):
            return False
    return True


def worth(rows, *, missing=False, headroom=None, room=None, story=False):
    """The one worth call for a new copy, the last of ``rows``. Its DVs may not be rolled yet, as for a
    return or a gift before it arrives.

    ``headroom`` is the free box slots before it, or None when the snapshot does not show them. ``room`` is
    the free party and box slots a catch may fill. While the PC is ``full`` the answer is FULL_LOCKED.

    ``story`` is True for a catch before the Champion. A copy only its family would keep, or a 'Needed' one
    that is not rarer, is then not caught (STORY_FIRST), since each extra catch battle costs the walk HP and
    PP."""
    row = rows[-1]
    if full(room, lambda: rows[:-1], missing or shiny(row.entry)):
        return Worth(False, FULL_LOCKED, row.rarity)
    needed = 0 if headroom is None else visit_takes(rows, headroom)
    found = verdict(rows, missing=missing, needed=needed)
    if story and found.keep and (found.reason in (FAMILY, SUPPLY) or found.reason == 'Needed' and not rarer(rows)):
        found = Worth(False, STORY_FIRST, found.rarity, found.best)
    replaces = tuple(other.entry for other in releases(rows, needed)
                     if other is not row and not other.entry.requested) if found.keep and needed else ()
    return replace(found, replaces=replaces)


def improvement(found):
    """The reason for the improve row a kept copy writes once it arrives, or ''."""
    return found.reason if found.keep and found.reason in IMPROVES else ''


def trains(battles):
    """``battles`` is None when the cartridge's tables are not known, which trains."""
    return battles is None or battles <= TRAINING_BATTLES


def full_event(snapshot, waiting=()):
    from .events import HIGH, Event
    text = full_alert(getattr(snapshot, 'box_counts', ()), waiting)
    return Event('pc_full', 'PC full', f'{text} Release or unlock one from the PC tab.', priority=HIGH, tags='warning')


def full_alert(box_counts, waiting=()):
    counts = list(box_counts or ())
    text = f'{DEADLOCK} {len(counts)} boxes hold {sum(counts)} Pokémon.'
    waiting = [goal for goal in waiting if goal]
    return text + (f" Waiting for room: {', '.join(waiting)}." if waiting else '')


def visit(rated, headroom):
    """What a PC visit with ``headroom`` free box slots lets go, in its order. Every request goes."""
    from .planning.ledger import box_wanted
    return releases(rated, max(box_wanted(headroom), len(requested(rated))))


def visit_takes(rows, headroom):
    """How many of ``rows``, the new copy last, the visit after a catch lets go, or 0 when it brings none."""
    from .planning.ledger import visit_due
    return len(visit(rows, headroom - 1)) if visit_due(headroom - 1) else 0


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


def full(room, rated, takes_last=False):
    """Whether no more than one place of ``room`` (worth) is free and nothing may go, as when a person locked nearly the
    whole PC. Every hunt, gift and egg waits then. Only a missing entry and a shiny (``takes_last``) may take the last
    place. ``rated`` gives the rated PC."""
    return room is not None and room <= (0 if takes_last else 1) and not any(map(may_go, rated()))


def rarer(rows):
    """About the new copy, the last of ``rows``. True too when it is the first with DVs to rate."""
    new, best = rows[-1], rarest(rows)
    return new.rarity is not None and (best is None or new.rarity * RARITY_STEP <= best)


def rarest(rows):
    """The rarity of the rarest copy held of the last row's species, or None."""
    return min((row.rarity for row in rows[:-1] if row.entry.dex == rows[-1].entry.dex and row.rarity is not None), default=None)


BOXES_FULL = 'Boxes full'


def boxes_full(refused, room):
    """Whether to ask the owner for help. ``refused`` is a missing entry left uncaught for want of room."""
    return bool(refused) and room is not None and room <= 0


def only_swaps(rows):
    """Whether the new copy, the last of ``rows``, only turns a held one into a spare. For its family or a linked game any
    copy will do."""
    new = rows[-1]
    return new.reason in (FAMILY, SUPPLY) and any(row.entry.dex == new.entry.dex and row.status == 'spare' for row in rows[:-1])


def verdict(rows, *, missing=False, needed=0):
    """``worth`` before its question about room, at a visit that releases ``needed`` Pokémon."""
    row = rows[-1]
    if missing:
        return Worth(True, 'New entry', row.rarity)
    again = any(other is row for other in lowest(rows, needed))
    if shiny(row.entry):
        return Worth(not again, SPARE if again else 'Shiny', row.rarity)
    if row.entry.group == (UNOWN, 0):
        # An Unown without DVs has no letter.
        return Worth(False, 'DVs not known')
    if row.reason == UNRATED:
        return Worth(False, UNRATED)
    best = rarest(rows)
    if again or only_swaps(rows) or row.status == 'spare' or row.reason in (BESIDE, LETTER):
        return Worth(False, SPARE, row.rarity, best)
    if row.reason == BEST:
        # A held copy without DV data, as in a compact snapshot, is not counted.
        if row.rarity is None:
            return Worth(False, 'DVs not known', None, best)
        better = rarer(rows)
        return Worth(better, 'Rarer' if better else NOT_RARER, row.rarity, best)
    return Worth(True, row.reason or 'Needed', row.rarity, best)


REFUSED = ('Keep', 'In the party', 'Team member', 'Egg')
# Where a release takes a copy (step), an owner's request first.
ASKED, SECOND, SHINY, FLAWLESS, LEGEND, NEEDED, LETTERS, BESIDES, LAST = range(9)


def step(row):
    """Where a release takes ``row``. What is left once all of these went is one of each species."""
    if row.entry.requested:
        return ASKED
    if row.status == 'kept':
        return {LETTER: LETTERS, BESIDE: BESIDES, PERFECT: LAST, WINNER: LAST}.get(row.reason, NEEDED)
    return LEGEND if row.entry.dex in LEGENDARY_DEX else {'shiny': SHINY, 'perfect': FLAWLESS}.get(prize(row.entry), SECOND)


def turn(row):
    """The place of ``row`` in the release order: its step, and there the most common one first."""
    return step(row), row.wanted, -(row.rarity or 1)


def may_go(row):
    """Whether a release may take it. An owner's request may take a best copy, and the last copy of a
    species only when the confirm named it, but never a Keep, party or egg Pokémon."""
    asked = row.entry.requested
    if asked and row.reason not in REFUSED:
        return row.reason != 'Only copy' or asked == LAST_COPY
    return row.status in ('spare', 'kept')


def queue(rated, takes=may_go):
    """Pokémon that may go, or those that ``takes`` picks, in release order."""
    return sorted(filter(takes, rated), key=lambda row: (turn(row), row.entry.level, row.entry.slot or ()))


def farewell(rated, row):
    """What the release event says of ``row``: its rarity, its level and the best level that stays, of a shiny or
    perfect one's own kind."""
    entry, kind = row.entry, prize(row.entry)
    stay = max((other.entry.level for other in rated if other is not row and other.entry.dex == entry.dex
                and not other.entry.egg and not other.entry.trade and (not may_go(other) or step(other) == LAST)
                and kind in ('', prize(other.entry))), default=None)
    of = {'': ('one', 'no other'), 'shiny': ('a shiny one', 'no other shiny'), 'perfect': ('a perfect one', 'no other perfect one')}
    left = f'{of[kind][1]} is sure to stay' if stay is None else f'{of[kind][0]} at Lv {stay} stays'
    return f'{row.describe()}. It was Lv {entry.level} and {left}'


def requested(rated):
    return queue(row for row in rated if row.entry.requested)


def lowest(rated, needed):
    """The first ``needed`` rows a visit takes, in the order of ``queue`` but for the ordinary second copies. Those go box
    by box, first where the fewest stay, so the free places come together and not each catch needs a box change."""
    rows = queue(rated) if needed > 0 else []
    seconds = {row.entry.slot for row in rows if step(row) == SECOND}
    staying = Counter(row.entry.slot[0] for row in rated if row.entry.slot and row.entry.slot not in seconds)

    def box(row):
        slot = row.entry.slot
        # A new copy lies in no box yet.
        return (staying[slot[0]], slot[0]) if slot in seconds and slot != INCOMING else ()
    return sorted(rows, key=lambda row: (step(row), box(row)))[:needed]


def releases(rated, needed):
    """``lowest`` as one PC visit goes through the boxes. A visit can end early, so what may go first does, whatever box it
    is in. The box with the most room comes last in each step, since the open box takes the next catches."""
    rows = lowest(rated, needed)
    last = {row.entry.slot[0]: -place for place, row in reversed([*enumerate(rows)])}
    return sorted(rows, key=lambda row: (step(row), last[row.entry.slot[0]], row.entry.slot))


def spares(rated, dex):
    """The copies of ``dex`` a returned in-game trade may take, the first to go first."""
    return [row.entry.record for row in queue(rated, gives) if row.entry.dex == dex and row.entry.slot is not None]


# The PlayClock frames the copy caught for a returned in-game trade is held for it, a game hour. The trade is one trip,
# and a person out of reach must not keep a place in the PC for good.
TRADE_HOLD = 216000


def trade_hold(rated, dex):
    """The copy of ``dex`` a catch for a returned in-game trade leaves over, or None. It is the first a release would take,
    or else a plain one in the party that is not the best. Held with a plan role, no release takes it."""
    rows = sorted((row for row in rated if row.entry.dex == dex and not row.entry.egg and not claimed(row.entry)), key=order)
    party = (row.entry.record for row in rows[:-1] if row.entry.slot is None and not prize(row.entry))
    return next(iter(spares(rated, dex)), None) or next(party, None)


SHOWN = 5


def annotate(rated):
    """The PC tab's view by (box, position). ``next`` is the place among the next SHOWN releases."""
    upcoming = {row.entry.slot: index + 1 for index, row in enumerate(releases(rated, SHOWN))}
    return {row.entry.slot: {'text': row.describe(), 'place': row.place(), 'reason': row.reason,
                             'next': upcoming.get(row.entry.slot)}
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
