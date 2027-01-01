"""One instance's Pokédex status, normalised for trade planning."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import cached_property

from ..investment import automatic_trade_protected
from ..shiny import is_shiny
from ..milestones import is_perfect


@dataclass(frozen=True)
class Copy:
    """One boxed Pokémon. Box and position are 1-based, unlike `team.spare_copies`, which counts from zero."""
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
    # Every boxed Pokémon a trade may spend, keepers included: the Pokédex entry stays registered.
    # Party members are never offered, which also keeps HM carriers safe.
    tradeable: tuple[Copy, ...] = ()

    @cached_property
    def spare_slots(self) -> frozenset[tuple[int, int]]:
        return frozenset((copy.box, copy.position) for copy in self.spares)

    @cached_property
    def held(self) -> Counter:
        """Copies of each species in the boxes and the party."""
        return Counter(mon['species'] for mon in self.party) + Counter(copy.species for copy in self.stored)


def placed(stored) -> list[dict]:
    """Stamp each entry with its 1-based box slot. Older payloads have no position, only order."""
    positions, out = {}, []
    for mon in stored:
        slot = mon.get('position', positions.get(mon['box'], 0) + 1)
        positions[mon['box']] = slot
        out.append({**mon, 'position': slot})
    return out


def normalise(instance: str, url: str, payload: dict, protected=(), demand=None, gives=None, shinies=frozenset()) -> Inventory:
    """``gives`` holds the (box, position) slots of the spares, which may go though they are well raised, and ``shinies``
    the shiny ones among them. Without ``gives`` the payload is rated here with the linked adventures' ``demand``
    (trade/worth.py)."""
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
                        if mon['species'] not in off_limits and (mon['box'], mon['position']) not in shinies
                        and (is_shiny(mon) or (mon['box'], mon['position']) not in (gives or ())
                             and automatic_trade_protected(mon, party + boxes))}
    # A trade of a key picks a party copy first, so never offer a boxed twin of a party member.
    party_keys = {mon.get('trade_key') for mon in party} - {None}
    available = [mon for mon in boxes if not is_perfect(mon) and mon.get('trade_preference') not in ('withdrawn', 'locked', 'friend')
                 and not mon.get('trade_ambiguous') and mon.get('trade_key') not in party_keys
                 and (mon.get('trade_preference') == 'offered' and not is_shiny(mon)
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
