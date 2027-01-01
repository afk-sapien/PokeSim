"""What a trade may give and what an incoming Pokémon is worth to its recipient, both read from the PC
value rows (pcvalue.py), so a trade follows the rules a release follows.

Level is no gain, since any copy can be trained. A copy kept only to pass on gains nothing, so the same
species is not traded on down a chain of adventures.
"""
from collections import Counter
from dataclasses import dataclass, field, fields

from .. import pcvalue
from ..pcvalue import Entry, Inputs
from ..rarity import Families, RatingUnavailable, generic

GEN2 = ('gold', 'silver', 'crystal')
# Points for each new Pokédex entry an incoming Pokémon brings, counting the one it evolves into.
NEW_ENTRY = 100
# Points for the reason the recipient's PC keeps an incoming copy of a registered species.
POINTS = {'Only copy': 20, pcvalue.FAMILY: 10, 'Rarer': 5, 'Shiny': 5, 'Trained': 5, 'Needed': 5}


@dataclass(frozen=True)
class Gain:
    """``reason`` is the PC's, ``new`` the Pokédex numbers it registers and ``covered`` pcvalue.covered_on_arrival."""
    points: int
    reason: str = ''
    new: tuple = ()
    covered: bool = field(default=False, compare=False)


def _gen2(inventory):
    return inventory.get('cartridge_generation') == 2 or inventory.get('version') in GEN2


def arrives_as_gift(mon, inventory):
    """Whether the PC of ``inventory`` holds the offered ``mon`` as a gift (pcvalue.held_origin).

    Crystal's caught data marks a gift, a trade keeps it, and every Gen II PC reads it. Red, Blue and Yellow
    read a gift from the player's own trainer id, so it arrives there as a catch. Gold and Silver payloads
    leave the caught data out, so a Crystal gift passed on through one is rated as a catch and held as a
    gift."""
    return _gen2(inventory) and (mon.get('caught') or {}).get('location') in ('Gift', 'Event')


def inputs(inventory, demand=None):
    """The pcvalue.Inputs for a payload without its PC's own rating (shipped). ``demand`` is by Pokédex
    number. Gen II rates by the DV total here, since its tables load only in their own adventure."""
    demand = {int(dex): count for dex, count in (demand or {}).items() if count}
    if _gen2(inventory):
        return Inputs(demand=demand, rarity=generic)
    from ..investment import dex_rarity
    from ..policies.team import evolutions
    owned = inventory.get('owned')
    return Inputs(demand=demand, rarity=dex_rarity, evolutions=evolutions(),
                  owned=None if owned is None else frozenset(owned))


def experience(mon):
    """A payload record's total experience. Gen II records carry a dict there, and pcvalue.rate keys its rows
    by Entry, which must be hashable."""
    value = mon.get('experience')
    if isinstance(value, dict):
        value = value.get('total')
    return value if type(value) is int else 0


def entries(party, stored, line=None):
    """PC value rows for a payload's party and boxed Pokémon. With ``line``, only the Pokémon whose Pokédex
    number is in it get a row."""
    rows = []
    for index, mon in enumerate([*party, *stored]):
        dex = mon.get('dex') or mon['species']
        if line is not None and dex not in line:
            continue
        preference = mon.get('trade_preference')
        rows.append(Entry(None if index < len(party) else (mon.get('box', 1), mon.get('position', index)),
                          pcvalue.group(dex, tuple(mon.get('dvs') or ())), mon.get('name', ''), mon.get('level', 0),
                          experience(mon), tuple(mon.get('dvs') or ()), tuple(mon.get('stat_exp') or ()),
                          bool(mon.get('egg')), locked=preference in ('locked', 'withdrawn'),
                          stock=preference == 'offered', trade=preference == 'offered',
                          friend=preference == 'friend', record=mon))
    return rows


def spares(party, stored, inventory, demand=None):
    """The boxed records a trade may give (pcvalue.gives), lowest value first."""
    rated = pcvalue.rate(entries(party, stored), inputs(inventory, demand))
    return [row.entry.record for row in pcvalue.queue(rated, pcvalue.gives)]


def given(rated):
    """The boxed slots a trade may give, as (box, position) counted from 1."""
    return frozenset((row.entry.slot[0] + 1, row.entry.slot[1] + 1) for row in rated
                     if row.entry.slot is not None and pcvalue.gives(row))


def trained_doubles(rated):
    """The boxed slots of the trained copies a friendly swap may give, as (box, position) counted from 1. One that
    stays covers each (pcvalue.covers)."""
    stay = list(filter(pcvalue.staying, rated))
    return frozenset((row.entry.slot[0] + 1, row.entry.slot[1] + 1) for row in rated
                     if row.reason == 'Trained' and row.entry.slot is not None and row.entry.level < 100
                     and not (row.entry.locked or row.entry.role or row.entry.friend or row.entry.requested
                              or pcvalue.held_for_good(row.entry))
                     and any(pcvalue.covers(other, row) for other in stay))


def covered_offers(rated):
    """The boxed slots of the covered copies worth a trade before they are released, at level 100 or one in 100 or
    rarer, as (box, position) counted from 1. They go only where they are better than what is held."""
    return frozenset((row.entry.slot[0] + 1, row.entry.slot[1] + 1) for row in rated
                     if row.covered and (row.entry.level == 100 or row.rarity <= 1 / 100))


def extra_shinies(rated):
    """The boxed slots of the shinies a trade may give, as (box, position) counted from 1. They are those the next
    release may take, less one the owner asked to release."""
    return frozenset((row.entry.slot[0] + 1, row.entry.slot[1] + 1) for row in rated
                     if pcvalue.extra_shiny(row) and not row.entry.requested)


def takes_shiny(rows):
    """Whether a PC gains the new shiny, the last of ``rows``: it has none of the species, or only more common ones."""
    new = rows[-1]
    held = [row for row in rows[:-1] if row.entry.group == new.entry.group and pcvalue.shiny(row.entry)]
    return new.status != 'spare' and all(None not in (row.rarity, new.rarity) and new.rarity < row.rarity for row in held)


# The Entry fields a shipped row carries.
SHIPPED = tuple(field for field in fields(Entry) if field.name not in ('name', 'record'))
SEQUENCES = ('slot', 'group', 'dvs', 'stat_exp')


def shipped(rated, forms):
    """The PC's own rating for the trade inventory: each row's Entry, the Inputs, and the final forms of every
    species held or registered, by Pokédex number. ``forms`` raises RatingUnavailable when the PC cannot
    rate, and then none ship. None for anything but a pcvalue.Rating, such as a test double."""
    if not isinstance(rated, pcvalue.Rating):
        return None
    given = rated.inputs
    rows = [{field.name: getattr(row.entry, field.name) for field in SHIPPED
             if getattr(row.entry, field.name) != field.default} for row in rated]
    numbers = {row.entry.dex for row in rated if not row.entry.egg} | set(given.owned or ())
    try:
        table = {dex: found for dex in sorted(numbers) if (found := forms(dex))}
    except RatingUnavailable:
        table = None
    return {'rows': rows, 'demand': given.demand, 'focus': sorted(given.focus), 'wishes': dict(given.wishes),
            'favor': given.favor, 'team': sorted([dex, list(dvs)] for dex, dvs in given.team),
            'let_go': given.let_go, 'evolutions': given.evolutions, 'owned': None if given.owned is None else sorted(given.owned),
            'forms': table}


def _numbered(table):
    """A shipped table keyed by Pokédex number, whose keys JSON turned into strings."""
    return {int(key): value for key, value in (table or {}).items()}


def boarded(inventory):
    """Rows for the Pokémon in the Day Care: one in Red, Blue and Yellow, the two ``parents`` in Gold, Silver and Crystal."""
    care = inventory.get('daycare') or {}
    return entries((), [mon for mon in care.get('parents', [care]) if mon and not mon.get('egg')])


def _unrated(dex, dvs):
    raise RatingUnavailable('The receiving PC cannot rate')


def _entry(row):
    return Entry(name='', **{key: tuple(value) if key in SEQUENCES and value is not None else value
                             for key, value in row.items() if key in {field.name for field in SHIPPED}})


class Receiver:
    """An adventure as the trade score rates offers against it, on its shipped PC rating, or on its payload
    records when it ships none. The coordinator builds one per inventory each pass."""

    def __init__(self, inventory):
        self.inventory = inventory
        self.owned = set(inventory.get('owned') or ())
        pc = inventory.get('pc')
        if pc is None:
            self.party = list(inventory.get('party') or ())
            self.stored = list((inventory.get('storage') or {}).get('pokemon') or ())
            self.rows, self.inputs = None, inputs(inventory)
            return
        forms = pc.get('forms')
        self.rows = [_entry(row) for row in pc.get('rows') or ()]
        self.inputs = Inputs(demand=_numbered(pc.get('demand')), focus=frozenset(pc.get('focus') or ()),
                             wishes=Counter(_numbered(pc.get('wishes'))), favor=pc.get('favor'),
                             rarity=_unrated if forms is None else Families.known(_numbered(forms)).rarity,
                             team=frozenset((dex, tuple(dvs)) for dex, dvs in pc.get('team') or ()),
                             evolutions={dex: tuple(after) for dex, after in _numbered(pc.get('evolutions')).items()},
                             owned=None if pc.get('owned') is None else frozenset(pc['owned']),
                             let_go=pc.get('let_go') or {})

    def rated(self, mon):
        """The PC's rows of ``mon``'s species and later stages rated with ``mon`` held, which comes last.
        The new copy's rating reads only those rows (pcvalue.family_need), so no other row is built.
        ``arrived_dex`` is set when the cable evolves it."""
        dex = mon.get('arrived_dex', mon.get('dex'))
        incoming = pcvalue.incoming(dex, mon.get('name', ''), mon.get('level', 5), dvs=mon.get('dvs'),
                                    stat_exp=mon.get('stat_exp'), gift=arrives_as_gift(mon, self.inventory))
        line = _line(dex, self.inputs.evolutions)
        held = (entries(self.party, self.stored, line) if self.rows is None
                else [entry for entry in self.rows if entry.dex in line])
        return pcvalue.rate([*held, incoming], self.inputs)

    def gain(self, mon):
        """A new entry for each Pokédex number ``mon`` registers, or what the next release would keep it for."""
        dex = mon.get('arrived_dex', mon.get('dex'))
        new = tuple(sorted({mon.get('dex'), dex} - self.owned - {None}))
        if new:
            return Gain(NEW_ENTRY * len(new), 'New entry', new)
        rows = self.rated(mon)
        found = pcvalue.verdict(rows)
        if pcvalue.shiny(rows[-1].entry) and not takes_shiny([*pcvalue.rate(boarded(self.inventory), self.inputs), *rows]):
            return Gain(0, 'A shiny as rare is held', covered=True)
        return Gain(POINTS.get(found.reason, 0) if found.keep else 0, found.reason,
                    covered=pcvalue.covered_on_arrival(rows))


def gain(inventory, mon):
    return Receiver(inventory).gain(mon)


def _line(dex, evolutions):
    """``dex`` and every later stage of its family."""
    seen, todo = set(), [dex]
    while todo:
        here = todo.pop()
        if here not in seen:
            seen.add(here)
            todo.extend(evolutions.get(here, ()))
    return seen


def why(game, species, found):
    """The line a suggested trade shows for what ``game`` gains from ``species``, or '' for no gain."""
    if found.new:
        return f'New Pokédex entry for {game}: {species}'
    if not found.points:
        return ''
    return {'Only copy': f'{game} has no {species} right now',
            pcvalue.FAMILY: f'{game} needs a {species} to evolve for a missing Pokédex entry',
            'Rarer': f'A rarer {species} for {game}',
            'Shiny': f'A shiny {species} for {game}',
            'Trained': f'A trained {species} for {game}'}.get(found.reason, f'{game} needs another {species}')
