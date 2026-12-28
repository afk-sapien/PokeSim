from ..shiny import is_shiny
from ..milestones import is_perfect
from ..trade.preferences import name as setting_name
from ..policies.collection import EVOS

EVOLVES = {sid: row['species'] for sid, rows in EVOS.items() for row in rows if row['method'] == 'trade'}


def offers(inv, allow_last_copies):
    """Boxed copies this run can trade away. The spares include copies kept for a peer without the species (trade/worth.py)."""
    held = inv.held
    slots = inv.spare_slots
    return inv.spares + tuple(copy for copy in inv.tradeable
                             if (copy.box, copy.position) not in slots
                             and ((held[copy.species] == 1 and allow_last_copies)
                                  or (held[copy.species] > 1 and copy.trade_preference == 'offered')))


def listings(inv, allow_last_copies=False):
    rows = []
    for mon in inv.stored:
        rows.append({**mon.as_side(), 'shiny': is_shiny(mon.as_side()), 'perfect_dvs': is_perfect(mon.as_side()),
                     'preference': mon.trade_preference, 'setting': setting_name(mon.trade_preference),
                     'editable': bool(mon.trade_key) and not mon.trade_ambiguous})
    for mon in inv.party:
        preference = mon.get('trade_preference', 'auto')
        rows.append({**mon, 'box': 0, 'position': mon.get('slot'), 'preference': preference,
                     'setting': setting_name(preference),
                     'editable': bool(mon.get('trade_key')) and not mon.get('trade_ambiguous')})
    return rows
