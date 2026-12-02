"""What a trade may give and what an incoming Pokémon is worth to its recipient, both read from the PC
value rows (pcvalue.py), so a trade keeps and lets go of Pokémon by the rules a release follows.

A trade gives a spare, or a copy the PC keeps for a linked adventure that lacks the species
(pcvalue.gives). An incoming Pokémon gains what the recipient's PC would keep it for: a new Pokédex
entry, the only copy, a copy its evolution family needs, or a rarer, shiny or trained copy. Level is no
gain, since any copy can be trained. A copy kept only to pass on gains nothing, so the same species is
not traded on down a chain of adventures.

Each adventure ships its PC's own rating with its inventory (shipped): the rows, the Inputs with the
plan's demand, the hunt and the trade settings, and its rarity tables for every species it holds or has
registered. The score rates an offer on them (Receiver), so it gains what the recipient's next release
keeps it for.
"""
from collections import Counter
from dataclasses import dataclass, fields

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
    """What one incoming Pokémon is worth to its recipient: ranking ``points``, the PC's ``reason``
    and the Pokédex numbers it registers."""
    points: int
    reason: str = ''
    new: tuple = ()


def _gen2(inventory):
    return inventory.get('cartridge_generation') == 2 or inventory.get('version') in GEN2


def arrives_as_gift(mon, inventory):
    """Whether the PC of ``inventory`` holds the offered ``mon`` as a gift (pcvalue.held_origin).

    Crystal's caught data marks a gift or an event, a trade keeps it, and every Gen II PC reads it
    (gen2/release.py gift), Gold and Silver too. Red, Blue and Yellow read a gift from the player's own
    trainer id, so a gift from another adventure arrives there as a catch. A Gold or Silver payload
    record leaves the caught data out, so a Crystal gift passed on through one is rated here as a catch
    and held as a gift."""
    return _gen2(inventory) and (mon.get('caught') or {}).get('location') in ('Gift', 'Event')


def inputs(inventory, demand=None):
    """The pcvalue.Inputs for a payload without its PC's own rating (shipped): the version's own
    rarity, the linked adventures' ``demand`` by Pokédex number, and in Red, Blue and Yellow the
    evolution families its Pokédex still needs. Gold, Silver and Crystal rate by the DV total here,
    since their tables load only in their own adventure."""
    demand = {int(dex): count for dex, count in (demand or {}).items() if count}
    if _gen2(inventory):
        return Inputs(demand=demand, rarity=generic)
    from ..investment import dex_rarity
    from ..policies.team import evolutions
    owned = inventory.get('owned')
    return Inputs(demand=demand, rarity=dex_rarity, evolutions=evolutions(),
                  owned=None if owned is None else frozenset(owned))


def experience(mon):
    """A payload record's total experience. Gold, Silver and Crystal records carry the progress through
    the level (pokecore's experience_progress) in its place. pcvalue.rate keys its rows by Entry, so a
    row holding that dict cannot be rated."""
    value = mon.get('experience')
    if isinstance(value, dict):
        value = value.get('total')
    return value if type(value) is int else 0


def entries(party, stored, line=None):
    """PC value rows for a payload's party and boxed Pokémon, grouped as the PC groups them (pcvalue.group),
    by Pokédex number and Unown letter. Keep and Never trade lock a Pokémon, and Prefer to trade marks an
    offered partner. With ``line``, only the Pokémon whose Pokédex number is in it get a row."""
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
                          stock=preference == 'offered', trade=preference == 'offered', record=mon))
    return rows


def spares(party, stored, inventory, demand=None):
    """The boxed records a trade may give (pcvalue.gives), lowest value first."""
    rated = pcvalue.rate(entries(party, stored), inputs(inventory, demand))
    return [row.entry.record for row in pcvalue.queue(rated) if pcvalue.gives(row)]


def given(rated):
    """The boxed slots, as (box, position) counted from 1, that a trade may give from the PC's own
    rows (pc_rated), which know the plan, the hunt and the party."""
    return frozenset((row.entry.slot[0] + 1, row.entry.slot[1] + 1) for row in rated
                     if row.entry.slot is not None and pcvalue.gives(row))


# The Entry fields a shipped row carries. The name rates nothing and the record stays with its PC.
SHIPPED = tuple(field for field in fields(Entry) if field.name not in ('name', 'record'))
SEQUENCES = ('slot', 'group', 'dvs', 'stat_exp')


def shipped(rated, forms):
    """The PC's own rating, ``rated`` as pc_rated gives it, for the trade inventory: each row's Entry, the
    Inputs it was rated with, and the final forms (rarity.Families.forms) of every species held or
    registered by Pokédex number, from ``forms``. An offer is of a registered species or a new entry, so
    its rarity is always shipped. ``forms`` raises RatingUnavailable when the PC cannot rate, and then
    none ship. None for anything but a pcvalue.Rating, as a test double rates."""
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
            'evolutions': given.evolutions, 'owned': None if given.owned is None else sorted(given.owned),
            'forms': table}


def _numbered(table):
    """A shipped table keyed by Pokédex number, whose keys JSON turned into strings."""
    return {int(key): value for key, value in (table or {}).items()}


def _unrated(dex, dvs):
    raise RatingUnavailable('The receiving PC cannot rate')


def _entry(row):
    return Entry(name='', **{key: tuple(value) if key in SEQUENCES and value is not None else value
                             for key, value in row.items() if key in {field.name for field in SHIPPED}})


class Receiver:
    """The adventure whose inventory is ``inventory``, as the trade score rates an offer against it. The
    coordinator builds one per inventory each pass and asks it about every offer.

    An inventory that ships its PC's rating (shipped) is rated with those rows and Inputs, its rarity
    from its own tables, or none when its PC cannot rate. One from before rates its payload records."""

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
                             owned=None if pc.get('owned') is None else frozenset(pc['owned']))

    def rated(self, mon):
        """The PC's rows of ``mon``'s species and later stages rated with ``mon`` held, which comes last.
        It arrives as ``arrived_dex`` when the cable evolves it. The new copy's own rating reads only
        those rows (pcvalue.family_need), and the coordinator rates every offer against every linked
        adventure, so no other row is built."""
        dex = mon.get('arrived_dex', mon.get('dex'))
        incoming = pcvalue.incoming(dex, mon.get('name', ''), mon.get('level', 5), dvs=mon.get('dvs'),
                                    stat_exp=mon.get('stat_exp'), gift=arrives_as_gift(mon, self.inventory))
        line = _line(dex, self.inputs.evolutions)
        held = (entries(self.party, self.stored, line) if self.rows is None
                else [entry for entry in self.rows if entry.dex in line])
        return pcvalue.rate([*held, incoming], self.inputs)

    def gain(self, mon):
        """What ``mon``, an offer from another adventure, is worth here: a new entry for each Pokédex
        number it registers, or what the next release would keep it for (pcvalue.verdict)."""
        dex = mon.get('arrived_dex', mon.get('dex'))
        new = tuple(sorted({mon.get('dex'), dex} - self.owned - {None}))
        if new:
            return Gain(NEW_ENTRY * len(new), 'New entry', new)
        found = pcvalue.verdict(self.rated(mon))
        return Gain(POINTS.get(found.reason, 0) if found.keep else 0, found.reason)


def gain(inventory, mon):
    """What ``mon``, an offer from another adventure, is worth to the adventure whose payload is
    ``inventory`` (Receiver.gain)."""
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
