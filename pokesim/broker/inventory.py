"""One instance's Pokédex status, normalised for trade planning.

Spare duplicates come from the same PC value score the player releases by (pcvalue.py).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import cached_property

from ..investment import automatic_trade_protected
from ..shiny import is_shiny
from ..milestones import is_perfect


@dataclass(frozen=True)
class Copy:
    """One boxed Pokémon, addressed the way a save-level trade has to find it.

    Box and position are both 1-BASED — the convention the executor consumes, and the one the API
    already uses (`Snapshot.to_dict` emits `box + 1`, `live_status` emits `slot + 1`). The
    snapshot-level `team.spare_copies` counts positions from zero; the only place the two meet is
    the parity test, which converts explicitly.
    """
    instance: str
    dex: int | None
    species: int
    box: int
    position: int
    level: int
    nick: str
    name: str

    dvs: tuple[int, ...] = ()
    stat_exp: tuple[int, ...] = ()
    trade_key: str | None = None
    trade_preference: str = 'auto'
    trade_ambiguous: bool = False

    @property
    def label(self) -> str:
        return self.nick or self.name

    def as_side(self) -> dict:
        return {'instance': self.instance, 'dex': self.dex, 'species': self.species,
                'box': self.box, 'position': self.position, 'level': self.level,
                'nick': self.nick, 'name': self.name,
                **({'trade_key': self.trade_key} if self.trade_key else {}),
                **({'dvs': self.dvs, 'stat_exp': self.stat_exp} if self.dvs or self.stat_exp else {})}


@dataclass(frozen=True)
class Inventory:
    instance: str
    url: str
    started: bool
    party: tuple[dict, ...] = ()
    stored: tuple[Copy, ...] = ()
    spares: tuple[Copy, ...] = ()
    # Every boxed Pokémon a trade may spend, keepers included. A trade is not a release: giving
    # away the last Nidoking loses the specimen but not the Pokédex entry, which stays registered
    # once it is. Party members are deliberately absent — the party is off limits entirely, and
    # that is also what keeps HM carriers safe, because the policy keeps HM users in the party and
    # never calls on a boxed Pokémon for a field move.
    tradeable: tuple[Copy, ...] = ()

    # The fields never change, so each derived view is built once, on first use.
    @cached_property
    def spare_slots(self) -> frozenset[tuple[int, int]]:
        return frozenset((copy.box, copy.position) for copy in self.spares)

    @cached_property
    def held(self) -> Counter:
        """How many of each species this run has anywhere — the party included."""
        return Counter(mon['species'] for mon in self.party) + Counter(copy.species for copy in self.stored)


def placed(stored) -> list[dict]:
    """Stamp each stored entry with its 1-based slot in its box.

    Use explicit positions when available. Older payloads use order within each box.
    """
    positions, out = {}, []
    for mon in stored:
        slot = mon.get('position', positions.get(mon['box'], 0) + 1)
        positions[mon['box']] = slot
        out.append({**mon, 'position': slot})
    return out


def normalise(instance: str, url: str, payload: dict, protected=(), demand=None, gives=None) -> Inventory:
    """One adventure's copies. Spares are the boxed copies a trade may give (trade/worth.py):
    ``gives`` holds their (box, position) slots from the adventure's own PC rows, or without it the
    payload is rated here with the linked adventures' ``demand``."""
    if not payload.get('started'):
        return Inventory(instance=instance, url=url, started=False)
    party = [{**mon, 'species': mon['species'], 'level': mon['level'], 'dex': mon.get('dex'),
              'nick': mon.get('nick', ''), 'name': mon.get('name', ''), 'slot': mon.get('slot')}
             for mon in payload.get('party') or ()]
    stored = [{**mon, 'species': mon['species'], 'level': mon['level'], 'dex': mon.get('dex'),
               'box': mon.get('box', 1), 'nick': mon.get('nick', ''), 'name': mon.get('name', '')}
              for mon in (payload.get('storage') or {}).get('pokemon') or ()]
    hunting = payload.get('hunting')
    off_limits = frozenset(protected) | frozenset(payload.get('protected_species', ())) | ({hunting} if hunting else frozenset())
    to_copy = lambda mon: Copy(instance=instance, dex=mon.get('dex'), species=mon['species'],
                               box=mon['box'], position=mon['position'], level=mon['level'],
                               nick=mon.get('nick', ''), name=mon.get('name', ''),
                               dvs=tuple(mon.get('dvs', ())), stat_exp=tuple(mon.get('stat_exp', ())),
                               trade_key=mon.get('trade_key'), trade_preference=mon.get('trade_preference', 'auto'),
                               trade_ambiguous=mon.get('trade_ambiguous', False))
    boxes = placed(stored)
    investment_slots = {(mon['box'], mon['position']) for mon in boxes
                        if mon['species'] not in off_limits and automatic_trade_protected(mon, party + boxes)}
    # A boxed twin that shares its key with a party copy is not offered: a trade of that key picks
    # the party copy first, and party members stay home.
    party_keys = {mon.get('trade_key') for mon in party} - {None}
    available = [mon for mon in boxes if not is_perfect(mon) and not is_shiny(mon) and mon.get('trade_preference') not in ('withdrawn', 'locked')
                 and not mon.get('trade_ambiguous') and mon.get('trade_key') not in party_keys
                 and (mon.get('trade_preference') == 'offered'
                      or (mon['box'], mon['position']) not in investment_slots)]
    available_slots = {(mon['box'], mon['position']) for mon in available}
    from ..trade.worth import spares
    given = ([mon for mon in boxes if (mon['box'], mon['position']) in gives] if gives is not None
             else spares(party, boxes, payload, demand))
    return Inventory(
        instance=instance, url=url, started=True,
        party=tuple(party), stored=tuple(to_copy(mon) for mon in boxes),
        spares=tuple(to_copy(mon) for mon in given
                     if mon['species'] not in off_limits and (mon['box'], mon['position']) in available_slots),
        tradeable=tuple(to_copy(mon) for mon in available if mon['species'] not in off_limits))
