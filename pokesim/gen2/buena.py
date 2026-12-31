"""Buena in the Goldenrod Radio Tower of Crystal. Each evening her radio show names one of three words, and telling it to
her earns a point. A visit hears the show beside her, tells her the word and takes a Rare Candy for three points."""
from pokecore.gen2.state import PC_ITEM_CAPACITY, read_clock, read_items

from ..planning.sights import Stop
from .explore import STACK, roomy
from .menus import asks_yes_no, choose, pick_party

WORD, PRIZE = 'buena', 'buena_prize'
STUDIO = 'RADIO_TOWER_2F'
BUENA, COUNTER = Stop(STUDIO, 'Buena'), Stop(STUDIO, 'RadioTowerBuenaPrizeReceptionist')
# The place of her show on the radio's dial, and the daily bit that says it was heard.
STATION, HEARD = 40, 'wDailyFlags2.7'
# The hour the show starts, and the minute of the last hour after which a visit could run past midnight.
OPENS, LAST = 18, 30
PRICE, MOST = 3, 30


def _fits(snapshot, mem):
    """Whether the bag and then the item storage of the PC take one more Rare Candy."""
    candy, items = mem.data.items['RARE_CANDY'], read_items(mem.memory, mem.data.game)
    bag, stored = dict(items['items']), dict(items['pc'])
    return ((bag[candy] < STACK if candy in bag else roomy(snapshot))
            and (stored[candy] < STACK if candy in stored else len(items['pc']) < PC_ITEM_CAPACITY))


def stop(key, snapshot, mem, starts=False):
    """Where the visit ``key`` goes next, or None when there is nothing to do. ``starts`` leaves time for all of it."""
    if mem.data.game != 'crystal':
        return None
    points = mem.byte('wBlueCardBalance')
    if key == PRIZE:
        return COUNTER if points >= PRICE and _fits(snapshot, mem) else None
    now = read_clock(mem.memory, mem.data.game)
    late = starts and now['hours'] == 23 and now['minutes'] >= LAST
    return BUENA if now['hours'] >= OPENS and not late and points < MOST and not mem.byte('wSwarmFlags') & 1 else None


def unheard(snapshot, mem):
    """Whether the show is to be heard now. Her first talk, which gives the card for the points, comes before it."""
    name, bit = HEARD.split('.')
    return snapshot.event('EVENT_MET_BUENA') and not mem.byte(name) >> int(bit) & 1


def press(key, snapshot, mem):
    """The button for her words, her prizes and her phone number, or None for the rest of the talk."""
    rows, text = snapshot.tiles, snapshot.text
    if 'number' in text and asks_yes_no(rows):
        return choose(rows, 'NO', exact=True)
    if not any('▶' in row for row in rows[:9]) or asks_yes_no(rows):
        return None
    if key == PRIZE:
        return choose(rows, 'RARE CANDY') if mem.byte('wBlueCardBalance') >= PRICE and _fits(snapshot, mem) else 'b'
    return pick_party(mem, mem.byte('wBuenasPassword') & 15) if '┌' not in rows[12] else None
