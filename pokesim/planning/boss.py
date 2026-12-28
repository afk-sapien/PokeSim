"""Whether the party is ready for a boss battle, and what heals it first."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Mapping

from .readiness import READY_HP, READY_PP, short_slots

# An attack counts as strong when it hits at least this share as hard as the Pokémon's strongest, so
# the PP of a weak move such as Cut does not hide spent strong attacks.
STRONG_SHARE = 0.5
# A move that knocks out its user is the last choice in battle, so it counts for this share.
SELF_KO_SHARE = 0.1
STAB = 1.5
# Boss heal trips one leg may take. After the last one the party goes in unready, so a long cave
# between the Center and the boss cannot loop.
TRIPS = 3

READY, HEAL, UNREADY = 'ready', 'heal', 'unready'


@dataclass(frozen=True)
class Effects:
    """How one generation's move table names the attacks that do not hit for power times STAB.

    ``hits`` gives the hits one use lands, ``self_ko`` the effects that knock out the user, ``level``
    the effects or move names that deal the user's level, and ``fixed`` the effects or names that deal
    a set amount (0 means the move's power).
    """
    hits: Mapping[str, int] = field(default_factory=dict)
    self_ko: frozenset = frozenset()
    level: frozenset = frozenset()
    fixed: Mapping[str, int] = field(default_factory=dict)


def attack_strength(entry, types, level, effects):
    power = entry.get('power', 0)
    if not power:
        return 0
    effect, name = entry.get('effect'), entry.get('name')
    if effect in effects.level or name in effects.level:
        return level
    for key in (effect, name):
        if key in effects.fixed:
            return effects.fixed[key] or power
    stab = STAB if entry.get('type') in types else 1
    return power * stab * effects.hits.get(effect, 1) * (SELF_KO_SHARE if effect in effects.self_ko else 1)


def strong(strengths):
    """The slots of the strong moves."""
    line = max(strengths, default=0) * STRONG_SHARE
    return [index for index, strength in enumerate(strengths) if strength and strength >= line]


def strong_uses(strengths, pp):
    return sum(pp[index] for index in strong(strengths) if index < len(pp))


@dataclass(frozen=True)
class Fighter:
    """One party Pokémon. Strong PP is weighted by each attack's strength."""
    hp: int
    max_hp: int
    strong_pp: float
    strong_max: float


def fighter(hp, max_hp, strengths, pp, max_pp):
    """PP counts by strength, so a spent Flamethrower is not hidden by a full Strength."""
    slots = [index for index in strong(strengths) if index < len(pp)]
    return Fighter(hp, max_hp, sum(strengths[index] * pp[index] for index in slots),
                   sum(strengths[index] * (max_pp[index] if index < len(max_pp) else pp[index]) for index in slots))


def restored(fighters):
    return all(row.hp >= row.max_hp and row.strong_pp >= row.strong_max for row in fighters)


class Gate:
    """The boss check of one policy: TRIPS heal trips and one journal note per leg.

    A leg runs from the last Pokémon Center visited to one boss. Only a different Center starts a new
    leg, so a cave the party cannot cross still stops after TRIPS. A goal with no boss, such as a
    pickup on the way, keeps the count, or each one would give a hurt party its trips again.
    """

    def __init__(self):
        self.key = None
        # The goal a rest was last asked for (league.check).
        self.rested = None
        self.trips = 0
        self.healing = False
        self.noted = False
        self.was_restored = False
        self.memo = None
        self.leg = None
        self.done = False

    def decide(self, key, fighters, reachable: Callable[[], bool], where=None, center=False, supply=False,
               full=False, rest=False):
        """READY, HEAL or UNREADY before the boss goal ``key``, or READY when ``key`` is None.

        ``reachable`` searches the map, so it is only asked when a trip would start. ``center`` says the
        map ``where`` is a Pokémon Center. ``supply`` says the bag can treat a short fighter, as between
        League rooms, which answers HEAL with no trip taken. ``full`` asks for a party restored in full.
        ``rest`` says the party is too worn for this boss, so it heals whatever it has left.
        """
        fighters = tuple(fighters)
        memo = (key, fighters, where, center, supply, full, rest, self.healing, self.trips)
        if self.memo is not None and self.memo[0] == memo:
            return self.memo[1]
        if key is not None and key != self.key:
            self.key, self.trips, self.healing, self.noted = key, 0, False, False
        if center and where != self.leg:
            # A boss trip that ends at a new Center counts as the new leg's first.
            self.leg, self.trips, self.noted = where, int(self.healing), False
        now = restored(fighters)
        if now and not self.was_restored and not self.healing:
            self.trips = 0
            self.noted = False
        self.was_restored = now
        if key is None or not rest and not short_slots(fighters) and (now or not full):
            if self.healing and key is not None:
                self.done = True
            self.healing = False
            answer = READY
        elif self.healing:
            answer = HEAL
        elif supply:
            answer = HEAL
        elif self.trips < TRIPS and reachable():
            self.trips += 1
            self.healing = True
            answer = HEAL
        else:
            answer = UNREADY
        self.memo = ((key, fighters, where, center, supply, full, rest, self.healing, self.trips), answer)
        return answer

    def spent(self, key):
        return self.key == key and self.trips >= TRIPS and not self.healing

    def note(self):
        """True once per unready leg."""
        if self.noted:
            return False
        self.noted = True
        return True

    def healed(self):
        """True once after a boss heal trip ends with the party ready."""
        done, self.done = self.done, False
        return done


# The League has no Pokémon Center between its rooms, so the kit holds one restore per room and
# KIT_REVIVES Revives. A loss halves the purse, so it spends at most KIT_SHARE of the spare money.
ROOMS = 5
KIT_REVIVES = 2
KIT_SHARE = 0.5
# A member under this share of the top level is a filler the items are not spent on.
FIGHTER_SHARE = 0.6

REVIVE, RESTORE, ETHER, ELIXIR = 'revive', 'restore', 'ether', 'elixir'


def kit(restores, revives, spare, restore_price, revive_price):
    """The (restores, Revives) to buy before the League. ``spare`` is the money past the reservations.

    The kit in the bag counts at its price toward the KIT_SHARE, so buying it over several trips stops
    at the same share as buying it all at once."""
    held = min(restores, ROOMS) * restore_price + min(revives, KIT_REVIVES) * revive_price
    budget = (max(0, spare) + held) * KIT_SHARE - held
    buy = max(0, min(ROOMS - restores, int(budget // restore_price))) if restore_price else 0
    budget -= buy * restore_price
    extra = max(0, min(KIT_REVIVES - revives, int(budget // revive_price))) if revive_price else 0
    return buy, extra


def kit_floor(restores, revives, restore_price, revive_price):
    """The spare money with which ``kit`` buys the whole kit. Other League purchases leave this much."""
    held = min(restores, ROOMS) * restore_price + min(revives, KIT_REVIVES) * revive_price
    return max(0, math.ceil((ROOMS * restore_price + KIT_REVIVES * revive_price) / KIT_SHARE) - held)


@dataclass(frozen=True)
class Member:
    level: int
    hp: int
    max_hp: int
    strengths: tuple
    pp: tuple
    max_pp: tuple

    def row(self):
        return fighter(self.hp, self.max_hp, list(self.strengths), list(self.pp), list(self.max_pp))


@dataclass(frozen=True)
class Medicine:
    """An item in the bag. ``amount`` is the HP or PP it restores, 0 for all of it."""
    item: int
    kind: str
    amount: int = 0


def fighting(members):
    """The slots the League items are spent on."""
    top = max((member.level for member in members), default=0)
    return [index for index, member in enumerate(members) if member.level >= top * FIGHTER_SHARE]


def spent_move(member):
    """The strong move slot an Ether restores: the one missing the most PP by its strength."""
    slots = [index for index in strong(member.strengths) if index < len(member.pp) and index < len(member.max_pp)]
    best = max(slots, key=lambda index: (member.strengths[index] * (member.max_pp[index] - member.pp[index]), -index),
               default=None)
    return best if best is not None and member.pp[best] < member.max_pp[best] else None


def treatment(members, bag):
    """The next item to use between League rooms, as (slot, Medicine, move slot or None), or None.

    A fainted fighter is revived first. A short one takes the smallest restore that lifts it past the
    bar, or the largest when none does.
    """
    def by_kind(*kinds):
        return [medicine for medicine in bag if medicine.kind in kinds]
    slots = fighting(members)
    revives = sorted(by_kind(REVIVE), key=lambda medicine: (medicine.amount == 0, medicine.amount))
    for slot in slots:
        if members[slot].hp == 0 and revives:
            return slot, revives[0], None
    for slot in slots:
        member = members[slot]
        row = member.row()
        if member.hp == 0:
            continue
        bar = member.max_hp * READY_HP
        if member.hp < bar:
            restores = sorted(by_kind(RESTORE), key=lambda medicine: (medicine.amount == 0, medicine.amount))
            lifting = [medicine for medicine in restores if member.hp + (medicine.amount or member.max_hp) >= bar]
            if lifting or restores:
                return slot, (lifting or restores)[-1 if not lifting else 0], None
        if row.strong_max and row.strong_pp < row.strong_max * READY_PP:
            move = spent_move(member)
            spent = sum(1 for index in strong(member.strengths)
                        if index < len(member.pp) and index < len(member.max_pp)
                        and member.pp[index] < member.max_pp[index] * READY_PP)
            elixirs, ethers = by_kind(ELIXIR), by_kind(ETHER) if move is not None else []
            choice = (elixirs if spent > 1 else ethers) or elixirs or ethers
            if choice:
                medicine = min(choice, key=lambda medicine: (medicine.amount == 0, medicine.amount))
                return slot, medicine, move if medicine.kind == ETHER else None
    return None


def boss_name(title):
    for verb in ('Challenge ', 'Battle '):
        if title.startswith(verb):
            return title[len(verb):]
    return title


def healed_event(title, full=False):
    """``full`` is a heal in full before a postgame League run."""
    return {'type': 'plan', 'title': f'Healed before {boss_name(title)}',
            'body': ('Nothing restores PP inside the League, so the party healed in full at a Pokémon Center first.'
                     if full else 'The party was too hurt or low on strong PP for this battle, so it healed at a '
                                  'Pokémon Center first.'),
            'priority': 1, 'notable': False, 'tags': 'hospital'}


def pp_heal_event(place):
    return {'type': 'plan', 'title': f'PP heal at {place}',
            'body': 'Strong attacks ran low on PP, so the party restored them at the nurse.',
            'priority': 1, 'notable': False, 'tags': 'hospital'}


def unready_event(title, fighters, names=None):
    slots = short_slots(fighters)
    names = names or [f'Slot {index + 1}' for index in range(len(fighters))]
    detail = ', '.join(names[index] for index in slots)
    # A party held to a full heal or a rest can be unready with none under half.
    lack = f'Under half HP or strong PP: {detail}.' if slots else f'Not restored in full before {boss_name(title)}.'
    return {'type': 'plan', 'title': f'Went in unready: {title}',
            'body': (f'No Pokémon Center was in reach, or this leg already took its heal trips, '
                     f'and the bag held nothing to treat it. {lack}'),
            'priority': 2, 'tags': 'warning'}
