"""Earn Sun Stones through the native Bug-Catching Contest."""
from dataclasses import replace

from ..shiny import shiny_bytes
from ..stalls import ended
from .ledger import make_room
from .menus import choose
from .release import last_place
from pokecore.gen2.ram import Memory
from pokecore.gen2.state import contest_points as score
from .standdown import stand_down, standing_down


# Tuesday, Thursday and Saturday by the cartridge clock (wCurDay counts from Sunday), which follows game time.
CONTEST_DAYS = (2, 4, 6)
# Decisions the walk to the gate may take before the plan to enter is dropped.
ENTER_DECISIONS = 5000
CONTEST_KEY = 'contest'


# The contest encounter table (pret data/wild/bug_contest_mons.asm), the same in all three games.
CONTEST_SPECIES = (10, 11, 12, 13, 14, 15, 48, 46, 123, 127)


def needs_sun_stone(policy, snapshot):
    """Whether first prize is wanted, for Bellossom, Sunflora, a peer's evolution or one a person asked for."""
    from .item_sources import item_needs
    from .requests import stones
    stone = policy.data.items['SUN_STONE']
    spare = dict(snapshot.items).get(stone, 0) - stones(policy)[stone]
    return len({182, 192} - snapshot.owned) > spare or stone in item_needs(policy, snapshot)


def targets(policy, snapshot):
    """Wanted contest species this cartridge has nowhere else to catch."""
    from .collection import encounter_species, wanted
    wild = encounter_species(policy)
    return {species for species in CONTEST_SPECIES if species not in wild and wanted(policy, snapshot, species)}


def waiting_for_day(policy, snapshot, mem):
    """What the contest work waits for, in words, or None when it is not waiting."""
    if (not needs_sun_stone(policy, snapshot) and not targets(policy, snapshot)
            or policy.collection.get('contest') or policy.collection.get('tower')):
        return None
    day = mem.byte('wCurDay') % 7
    if day in CONTEST_DAYS:
        if not mem.byte('wDailyFlags1') & 2:
            return None
        return f'the Bug-Catching Contest waits for {next_contest_day(day)}, as today\'s was entered'
    return f'the Bug-Catching Contest waits for {next_contest_day(day)}'


WEEKDAYS = ('Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday')


def next_contest_day(day):
    return WEEKDAYS[next((day + step) % 7 for step in range(1, 8) if (day + step) % 7 in CONTEST_DAYS)]


def box_room(policy, snapshot):
    """None with room for the contest catch, the walk to a PC when only the open box is full, False with no place to spare."""
    if last_place(policy, snapshot):
        return False
    if snapshot.can_catch:
        return None
    return replace(policy.storage_goal(snapshot), key='collection_box', label='Make room for the Bug-Catching Contest')


def journey(policy, snapshot, Goal, *, force=False):
    mem, data = Memory(policy.memory, policy.data), policy.data
    state = policy.collection.get('contest')
    running = bool(mem.byte('wStatusFlags2') & 4)
    if state is None:
        prize = needs_sun_stone(policy, snapshot)
        if (mem.byte('wCurDay') % 7 not in CONTEST_DAYS
                or mem.byte('wDailyFlags1') & 2 or policy.collection.get('tower')
                or not force and standing_down(policy, CONTEST_KEY)):
            return None
        goal = box_room(policy, snapshot)
        if goal is None and prize:
            # A first prize the Items pocket cannot take waits with the gate officer, and the next contest
            # clears it.
            goal = make_room(policy, snapshot, data.items['SUN_STONE'], CONTEST_KEY)
        if goal is not None:
            return goal or None
        state = policy.collection['contest'] = {'entered': False, 'started': policy.decisions}
    name = data.maps[snapshot.map]['constant']
    if running:
        if not state['entered']:
            state = policy.collection['contest'] = {**state, 'entered': True}
        if name != 'NATIONAL_PARK_BUG_CONTEST':
            return Goal('contest_results', 'Finish the Bug-Catching Contest', name, snapshot.x, snapshot.y)
        wanted = targets(policy, snapshot)
        # A wanted species only counts once the judges see it, and a held shiny is never swapped.
        held = mem.byte('wContestMonSpecies')
        if (held in wanted or held and shiny_bytes(mem.read('wContestMonDVs', 2))
                or score(mem, 'wContestMon') >= 376 and not wanted or not mem.byte('wParkBallsRemaining')
                or policy.decisions - state['started'] > 5000):
            return Goal('contest_finish', 'Take the contest catch to the judges', 'ROUTE_35_NATIONAL_PARK_GATE', 3, 1)
        from .collection import encounter_points
        points = encounter_points(policy, snapshot, snapshot.map, 'grass')
        points = sorted((point for point in points if point[:2] != (snapshot.x, snapshot.y)),
                        key=lambda point: abs(point[0] - snapshot.x) + abs(point[1] - snapshot.y))[:24]
        choices = [(policy.nav.local(snapshot, [point[:2]], policy.memory), point) for point in points]
        choices = [(len(path), policy.nav.visits.get((snapshot.map, *point[:2]), 0), point)
                   for path, point in choices if path]
        if choices:
            point = min(choices)[2]
            return Goal('contest_search', 'Find a strong contest Pokémon', name, *point[:2])
        # No step path reaches the grass nearby.
        point = next((point for point in points
                      if policy.nav.regions.route(snapshot, snapshot.map, [point[:2]]) is not None), (10, 30))
        return Goal('contest_search', 'Enter the contest grass', name, *point[:2])
    if state['entered']:
        if mem.byte('wScriptRunning') or '┌' in snapshot.tiles[12]:
            return Goal('contest_results', 'Hear the contest results', name, snapshot.x, snapshot.y)
        policy.collection['contest_result'] = {'first_place': mem.byte('wBugContestFirstPlaceWinnerID') == 1}
        policy.collection.pop('contest', None)
        policy.completed['contest'] = snapshot.frame
        ended(policy)
        return None
    if policy.decisions - state['started'] > ENTER_DECISIONS:
        stand_down(policy, CONTEST_KEY)
        policy.collection.pop('contest', None)
        return None
    if mem.byte('wCurDay') % 7 not in CONTEST_DAYS or mem.byte('wDailyFlags1') & 2:
        # Midnight passed on the walk, or today's contest is over.
        policy.collection.pop('contest', None)
        return None
    # A catch on the walk can fill the open box, and the officer turns a full team with a full box away.
    goal = box_room(policy, snapshot)
    if goal is False:
        policy.collection.pop('contest', None)
        return None
    return goal or Goal('contest_enter', 'Enter the Bug-Catching Contest', 'ROUTE_35_NATIONAL_PARK_GATE', 2, 2, 'up')


def control(policy, snapshot, mem):
    if not policy.collection.get('contest') or not snapshot.in_battle or not mem.byte('wStatusFlags2') & 4:
        return None
    text = snapshot.text
    wanted = targets(policy, snapshot)
    enemy, held = mem.byte('wEnemyMonSpecies'), mem.byte('wContestMonSpecies')
    # A shiny is kept over any prize, since the contest Pokémon joins the team at the end.
    shiny = shiny_bytes(mem.read('wEnemyMonDVs', 2))
    held_shiny = bool(held) and shiny_bytes(mem.read('wContestMonDVs', 2))
    if 'YES' in text and 'NO' in text:
        if shiny or held_shiny:
            keep = not held_shiny
        elif enemy in wanted or held in wanted:
            keep = held not in wanted
        else:
            keep = score(mem, 'wEnemyMon') >= score(mem, 'wContestMon')
        return choose(snapshot.tiles, 'YES' if keep else 'NO', exact=True) or 'a'
    if 'FIGHT' in text and 'TYPE' not in text:
        catching = ((shiny and not held_shiny or enemy in wanted and held not in wanted and not held_shiny
                     or score(mem, 'wEnemyMon') > max(350, score(mem, 'wContestMon')) and held not in wanted
                     and not held_shiny)
                    and bool(mem.byte('wParkBallsRemaining')))
        x = 1 if catching else 2
        current = mem.byte('wMenuCursorX')
        if current != x:
            return 'left' if current > x else 'right'
        return 'down' if mem.byte('wMenuCursorY') < 2 else 'a'
    return 'a'
