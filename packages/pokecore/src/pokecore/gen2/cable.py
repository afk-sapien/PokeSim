"""Virtual cable and Cable Club drivers for Gold, Silver and Crystal.

The caller passes ``walk(side, snapshot, target)``, which returns the next button toward
``target`` (map, x, y), or None.
"""
import time

from ..centers import screen
from ..gen1 import W_CUR_MAP
from ..gen1_cable import CableEndpoint, CableError as CableError, checked
from ..timecapsule import COMMUNICATION, COMMUNICATION_BANK, communication_ok
from .ram import Memory, read_snapshot
from .screens import choose, close_pc

ABNORMAL = 'The Gold, Silver or Crystal game rejected the incoming Pokémon as abnormal'
CLUB_MAP = 239
FACING = {'up': 4, 'left': 8, 'right': 12}
TRADE_ROOMS = frozenset({'TRADE_CENTER', 'TIME_CAPSULE'})


class Transport:
    """The Gen 2 half of a ``CableEndpoint``. Its class sets ``data`` and ``memory``."""
    connect_site = 'WaitForLinkedFriend.loop'
    nybble_site = 'WaitLinkTransfer'
    byte_source = 'hSerialSend'
    nybble_source = 'wPlayerLinkAction'
    byte_result = 'hSerialReceive'
    nybble_results = ('wOtherPlayerLinkAction', 'wOtherPlayerLinkMode')
    counted_sites = ('Gen2ToGen2LinkComms', 'LinkTrade', 'LinkTrade.save', 'SaveAfterLinkTrade', 'CloseLink',
                     'ExitLinkCommunications')

    def get(self, key):
        bank, address = self.sym[key] if key in self.sym else self.data.symbols[key]
        return self.memory.raw(bank, address, 1)[0]

    def put_transport(self, key, value):
        bank, address = self.sym[key]
        if 0xC000 <= address < 0xE000:
            self.pb.memory[bank, address] = value
        else:
            self.pb.memory[address] = value


class CableSide(Transport, CableEndpoint):
    """One Gen 2 cartridge on the virtual cable.

    ``symbols`` are a ``gen2_link_metadata`` build's symbols, ``data`` the game tables
    (``gen2.GameTables`` or the same shape). Check the build's signatures first.
    """

    def __init__(self, emulator, symbols, data, max_queue=4):
        super().__init__(emulator, symbols, max_queue)
        self.data = data
        self.memory = Memory(emulator.memory, data)


def time_capsule_symbols(symbols, rom, game):
    """``symbols`` with Gen2ToGen1LinkComms added, after checking its instructions in ``rom``."""
    checked(communication_ok(rom, game), 'Unsupported Time Capsule instruction signature')
    return {**symbols, 'Gen2ToGen1LinkComms': (COMMUNICATION_BANK, COMMUNICATION[game][0])}


class TimeCapsuleSide(CableSide):
    """A Gen 2 side that also counts Gen2ToGen1LinkComms, after checking its instructions in ``rom``."""
    time_capsule = True
    counted_sites = (*CableSide.counted_sites, 'Gen2ToGen1LinkComms')

    def __init__(self, emulator, symbols, data, rom, max_queue=4):
        super().__init__(emulator, time_capsule_symbols(symbols, rom, data.game), data, max_queue)


def _pace(started, step, speed, cancelled, message, deadline=None):
    delay = (step + 1) * 40 / (60 * speed) - (time.monotonic() - started)
    while delay > 0:
        checked(cancelled is None or not cancelled.is_set(), message)
        if deadline is not None:
            checked(time.monotonic() - started < deadline[0], deadline[1])
        time.sleep(min(delay, 0.1))
        delay = (step + 1) * 40 / (60 * speed) - (time.monotonic() - started)


class CableDriver:
    """Plays one Cable Club trade with controller input until both sides leave.

    ``plan`` needs ``max_steps``, ``timeout_seconds`` and ``speed`` (0 runs unpaced).
    Each side offers ``side.party_slot``. ``data.map_ids`` must name ``POKECENTER_2F``
    and ``data.maps`` must give each map's ``constant``.
    """

    def __init__(self, sides, plan, progress=None, cancelled=None, *, walk=None):
        self.sides, self.plan = sides, plan
        self.progress, self.cancelled = progress, cancelled
        self.walk = walk
        self.started = time.monotonic()

    def button(self, side):
        """The next button for ``side``, or None to wait."""
        s = read_snapshot(side.pb.memory, side.data, side.frame)
        m = side.memory
        link = 'Gen2ToGen1LinkComms' if getattr(side, 'time_capsule', False) else 'Gen2ToGen2LinkComms'
        name = side.data.maps.get(s.map, {}).get('constant')
        if side.counts['ExitLinkCommunications']:
            return None
        if side.counts['SaveAfterLinkTrade'] and side.counts[link] >= 2:
            return 'a' if any('▶' in row and 'CANCEL' in row for row in s.tiles) else 'down'
        if side.counts[link]:
            # After this message the game cancels the trade and returns to the party menu.
            checked('appears' not in s.text or 'abnormal' not in s.text, ABNORMAL)
            if 'STATS' in s.text and 'TRADE' in s.text:
                row = next(r for r in s.tiles if 'STATS' in r and 'TRADE' in r)
                cursor = max(row.find('▶'), row.find('▷'))
                return 'right' if cursor < 10 else 'a'
            if 'EXP POINTS' in s.text:
                return 'b'
            if 'CANCEL' in s.text and 'TRADE' in s.text:
                return choose(s.tiles, 'TRADE') or 'a'
            if any(mon.name.upper() in s.text.upper() for mon in s.party) and 'CANCEL' in s.text:
                cursor = m.byte('wMenuCursorY') - 1
                target = side.party_slot
                return 'a' if cursor == target else 'down' if cursor < target else 'up'
            return 'a'
        if 'TURN OFF' in s.text:
            return close_pc(s.tiles, s.text)
        if 'CHANGE BOX' in s.text or 'Choose a' in s.text or 'STATS' in s.text:
            return 'b'
        if '┌' in s.tiles[12] or m.byte('wScriptRunning') and name not in TRADE_ROOMS:
            return 'a'
        if name in TRADE_ROOMS:
            occupied = {(x, y) for _, x, y in s.objects}
            point, face = ((6, 4), 'left') if (3, 4) in occupied else ((3, 4), 'right')
            target = (s.map, *point)
        else:
            point = (13, 4) if getattr(side, 'time_capsule', False) else (5, 3)
            target = (side.data.map_ids['POKECENTER_2F'], *point)
            face = 'up'
        if (s.map, s.x, s.y) == target:
            return face if m.byte('wPlayerDirection') & 12 != FACING[face] else 'a'
        checked(self.walk is not None, 'The Cable Club driver needs a walk callable')
        return self.walk(side, s, target) or None

    def run(self):
        for step in range(self.plan.max_steps):
            checked(self.cancelled is None or not self.cancelled.is_set(), 'Cable session cancelled')
            checked(time.monotonic() - self.started < self.plan.timeout_seconds, 'Cable session deadline exceeded')
            if all(side.counts['ExitLinkCommunications'] for side in self.sides):
                for _ in range(120):
                    for side in self.sides:
                        side.tick()
                for side in self.sides:
                    side.detach()
                return
            for side in self.sides:
                button = self.button(side)
                if button:
                    side.pb.button_press(button)
            for frame in range(40):
                if frame == 8:
                    for side in self.sides:
                        side.release_buttons()
                moved = [side.tick() for side in self.sides]
                checked(any(moved), 'Both cable endpoints are parked')
            if self.progress and step % 25 == 0:
                self.progress({'phase': 'exchanging', 'steps': step,
                               'sides': {side.label: {'frame': side.frame, 'transport': dict(side.counts)}
                                         for side in self.sides}})
            if self.plan.speed:
                _pace(self.started, step, self.plan.speed, self.cancelled, 'Cable session cancelled')
        raise ValueError('Cable session exhausted its controller step budget')


class MixedDriver:
    """Drive a Time Capsule trade between a Gen 1 ``CableEndpoint`` and a ``TimeCapsuleSide``.

    The Gen 1 side starts in the Cable Club, the Gen 2 side anywhere ``walk`` reaches
    the Pokémon Center 2F from. The Gen 1 side's memory must be Red-layout.
    """

    def __init__(self, gen1, gen2, plan, progress=None, cancelled=None, *, walk=None):
        self.gen1, self.gen2, self.plan = gen1, gen2, plan
        self.progress, self.cancelled = progress, cancelled
        self.gen2_driver = CableDriver([gen2], plan, walk=walk)
        self.started = time.monotonic()

    def gen1_button(self, step):
        side = self.gen1
        if side.counts['ReturnToCableClubRoom']:
            return None
        view = screen(side.pb.memory)
        if side.counts['TradeCenter_SelectMon'] >= 2:
            if view.cursor and 'CANCEL' in view.text:
                return 'a' if side.get('wCurrentMenuItem') == side.get('wPartyCount') else 'down'
            return None
        if 'STATS     TRADE' in view.text:
            return 'right' if view.top_x == 1 else 'a'
        if (side.counts['TradeCenter_SelectMon'] == 1 and not side.counts['TradeCenter_Trade']
                and view.cursor and view.top_y == 1 and view.top_x == 1 and 'CANCEL' in view.text):
            current, target = side.get('wCurrentMenuItem'), side.party_slot
            return 'a' if current == target else 'down' if current < target else 'up'
        if side.counts['TradeCenter_SelectMon'] == 1 and not side.counts['TradeCenter_Trade'] and not view.cursor:
            # Yellow draws the party menu fast enough to take a held A as a choice of the first slot.
            return None
        if side.pb.memory[W_CUR_MAP] == CLUB_MAP and not side.counts['CableClub_DoBattleOrTrade'] and step % 3 == 0:
            return 'right' if side.get('hSerialConnectionStatus') == 2 else 'left'
        return 'a'

    def run(self):
        sides = (self.gen1, self.gen2)
        for step in range(self.plan.max_steps):
            checked(self.cancelled is None or not self.cancelled.is_set(), 'Time Capsule session cancelled')
            checked(time.monotonic() - self.started < self.plan.timeout_seconds, 'Time Capsule deadline exceeded')
            if self.gen1.counts['ReturnToCableClubRoom'] and self.gen2.counts['ExitLinkCommunications']:
                for _ in range(120):
                    for side in sides:
                        side.tick()
                for side in sides:
                    side.detach()
                return
            for side, button in zip(sides, (self.gen1_button(step), self.gen2_driver.button(self.gen2))):
                if button:
                    side.pb.button_press(button)
            for frame in range(40):
                if frame == 8:
                    for side in sides:
                        side.release_buttons()
                moved = [side.tick() for side in sides]
                checked(any(moved), 'Time Capsule transport deadlock')
            if self.progress and step % 25 == 0:
                self.progress({'phase': 'exchanging', 'steps': step,
                               'sides': {side.label: dict(side.counts) for side in sides}})
            if self.plan.speed:
                _pace(self.started, step, self.plan.speed, self.cancelled, 'Time Capsule session cancelled',
                      (self.plan.timeout_seconds, 'Time Capsule deadline exceeded'))
        raise ValueError('Time Capsule exhausted its controller step budget')


__all__ = ['ABNORMAL', 'CableDriver', 'CableError', 'CableSide', 'MixedDriver', 'TimeCapsuleSide', 'Transport',
           'time_capsule_symbols']
