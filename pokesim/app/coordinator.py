"""Durable orchestration of authentic, isolated two-cartridge exchanges."""
from __future__ import annotations

from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, nullcontext
from dataclasses import asdict
from functools import partial
from itertools import combinations
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

import httpx

from ..checkpoints import CheckpointStore
from ..game_data import VARIANT_ENV
from . import inbox, trade_settings
from .assets import portrait_url
from ..state import schema
from .errors import Conflict, NotFound, Refused
from .loops import Loop
from .registry import digest, identifier, validate_id
from pokecore.identity import legacy
from ..trade import LEAGUE_PAUSE, PREPARE_SECONDS
from ..trade.preferences import FIRST, alike, base, find
from ..trade.worth import NEW_ENTRY, Gain, Receiver, gain

log = logging.getLogger(__name__)
TERMINAL = {'completed', 'aborted'}
COOLDOWN_SECONDS = 300
SUMMARY_SECONDS = 300
SUMMARY = ('Automatic trading over %d minutes: %d passes, %d failed, %d rated Red, Blue or Yellow offers, '
           '%d rated Gold, Silver or Crystal offers, %d and %d rated none while such a game rested after a trade')
# The pairs of adventures the summary names for each reason.
PAIRS_LOGGED = 15
# Each attempt keeps about half a megabyte, and every backup copies all of it.
KEEP_INTERACTIONS = 20
RECOVERY_BACKOFF_SECONDS = 30
RECOVERY_BACKOFF_MAX = 600
LINKABLE = {'red', 'blue', 'yellow', 'gold', 'silver', 'crystal'}
# Trades the owner picked by hand wait here, oldest first, ahead of automatic trades.
MANUAL_KEY = 'manual_trades'
MANUAL_WAITING = {'queued', 'starting'}
KEEP_MANUAL = 50
SET_ASIDE = 'Set aside for a trade you chose'
BUSY_NOTE = 'Busy with a trade. Your trade will wait in line.'
# A preparation error carries the adventure that raised it, so the Trading page can name that game.
FAILED_TAG = re.compile(r'\(adventure ([0-9a-f]{32})\)')
PC_FULL = 'Every PC box is full'
# Gen II: a Pokémon in the exchange holds an item the save keeps (preparation.kept_take).
NO_BAG_ROOM = 'the bag has no room to take it off'
# Gen I and Gen II preparation word the same refusal differently.
NO_PARTY_ROOM = ('No safe unprotected reserve can leave the party', 'The party has no safe reserve to deposit')
# A game that cannot reach the Cable Club in time is usually stuck, whichever Pokémon it offers.
TRAVEL_TIMEOUTS = ('Cable Club preparation exceeded its travel deadline',
                   'did not reach the Cable Club before the preparation deadline',
                   'did not reach a safe Cable Club rendezvous in time')
# From the second identical failure of a Pokémon's automatic trades on, doubling up to the maximum.
FAILURE_BACKOFF_AFTER = 2
FAILURE_BACKOFF_SECONDS = 1800
FAILURE_BACKOFF_MAX = 86400
# A stalled game's wait after one of its trades ran out its travel deadline, unless it makes progress first.
STALLED_TRAVEL_SECONDS = 7200
# The wait of a Pokémon whose offer vanished before its exchange began.
INELIGIBLE_SECONDS = 1800
# The key failure_backoff gives a game whose every offer waits.
WHOLE_GAME = '*'
# How long two games leave a species pair alone after trading it. Without it the same two species go back and forth.
PAIR_COOLDOWN_SECONDS = 6 * 3600
# How long two games must have been without a trade with each other before one that brings no new Pokédex entry, and
# before a swap that helps neither.
USEFUL_SECONDS, FRIENDLY_SECONDS = 1800, 3600
# How long a game plays on after any trade before one of those two, whoever it is with. The trip costs play time.
REST_SECONDS = 900
# The extra shinies a game's PC holds back for a trade: what one pair trades in a day at its useful wait. The rest go as
# any extra one does, so they never pile up.
SHINIES_HELD = 86400 // USEFUL_SECONDS
# The spares of each game a friendly swap is picked from.
FRIENDLY_SPARES = 20
# Stored rows of the manual Cable Club sessions older builds had still recover, and fail with one of these.
SESSION_REASONS = {
    'The Cable Club was still finishing another exchange':
        'The Cable Club was still finishing another exchange. Both adventures kept their saves, so try again.',
    'Finished without a trade':
        'The session finished without a trade. Both adventures went back to their Pokémon Center saves.',
    'No buttons were pressed for five minutes':
        'No buttons were pressed for five minutes, so the session ended. Both adventures went back to their Pokémon Center saves.',
    'Cancelled by the owner': 'The session was cancelled. Both adventures went back to their Pokémon Center saves.',
}


def held_pairs(this, inventories, ready):
    """(version, version, why no trade began) of each two linked adventures after a pass. ``inventories`` are those
    it scored and ``ready`` the pairs it found an exchange for."""
    def reason(*pair):
        pause = next(filter(None, (inventories.get(aid, {}).get('trade_pause') for aid in pair)), '')
        checks = (
            ('no answer', lambda: not all(aid in this.settings for aid in pair)),
            ('off', lambda: not this.paired(*pair)),
            ('rest after a trade', lambda: any(aid not in inventories and this.resting(aid) for aid in pair)),
            ('pause after a try', lambda: not all(aid in inventories for aid in pair)),
            ('ready', lambda: frozenset(pair) in ready),
            ('League run' if pause == LEAGUE_PAUSE else pause, lambda: pause),
            ('no offers', lambda: not all(inventories[aid].get('offers') for aid in pair)),
            ('rest after a trade', lambda: not this.rested(*pair)),
            ('first wait', lambda: not this.idle(*pair, USEFUL_SECONDS)),
            ('second wait', lambda: not this.idle(*pair, FRIENDLY_SECONDS)))
        return next((name for name, holds in checks if holds()), 'nothing to swap')
    versions = {game['id']: game['version'] for game in this.games}
    return [(versions[left], versions[right], reason(left, right)) for left, right in combinations(this.linked(), 2)]


class Waiting(Conflict):
    """A chosen trade cannot start yet, only because the Cable Club or an adventure is busy."""


class Missing(Conflict):
    """A chosen Pokémon is no longer in its adventure. ``side`` names which one."""
    side = None


class Ineligible(Conflict):
    """A selected Pokémon left its adventure's offers between scoring and the exchange."""
    def __init__(self, aid, key):
        super().__init__('This Pokémon is no longer eligible. Check its locks and trade preferences.')
        self.aid, self.key = aid, key


class NoLongerUseful(Conflict):
    """An automatic pick fails the cable or last copy rules when its inventories are read again for the exchange."""


def _extra_shinies(participants, offers):
    """What the last step of an exchange needs to ask about each extra shiny again (Coordinator._still_automatic)."""
    found = {aid: {name: offer.get(name) for name in ('trade_key', 'dex', 'extra_shiny')}
             for aid, offer in zip(participants, offers) if offer.get('extra_shiny')}
    return {'extra_shinies': found} if found else {}


def _display_number(value, maximum):
    return value if type(value) is int and 1 <= value <= maximum else None


def _display_text(value):
    return value[:100] if isinstance(value, str) and value else None


def _nickname(raw):
    # Decode the receipt directly without importing a worker's global game data.
    characters = {0x7f: ' ', 0xba: 'é', 0xe0: "'", 0xe3: '-', 0xe6: '?', 0xe7: '!',
                  0xe8: '.', 0xef: '♂', 0xf4: ',', 0xf5: '♀', 0xf2: '.', 0xf1: '×',
                  0xe1: 'PK', 0xe2: 'MN', 0xf0: '$'}
    result = []
    for value in raw:
        if value in (0, 0x50):
            break
        if 0x80 <= value <= 0x99:
            result.append(chr(ord('A') + value - 0x80))
        elif 0xa0 <= value <= 0xb9:
            result.append(chr(ord('a') + value - 0xa0))
        elif 0xf6 <= value <= 0xff:
            result.append(chr(ord('0') + value - 0xf6))
        elif value in characters:
            result.append(characters[value])
        elif value >= 0x60:
            result.append('?')
    return ''.join(result).strip() or None


def together(function, items):
    """``function`` of every item at the same time, in the items' order. A worker answers only between two
    steps of its game, so asking one after another adds up those waits."""
    with ThreadPoolExecutor(max_workers=max(1, len(items))) as pool:
        return list(pool.map(function, items))


SELECTION = {'left_id', 'right_id', 'left_key', 'right_key'}


def selected_sides(data, bad_key):
    """The two adventures and trade keys a request names, or Conflict, with ``bad_key`` for an unusable key."""
    for name in ('left_id', 'right_id'):
        validate_id(data[name])
    for name in ('left_key', 'right_key'):
        if not isinstance(data[name], str) or not 1 <= len(data[name]) <= 256:
            raise Conflict(bad_key)
    if data['left_id'] == data['right_id']:
        raise Conflict('Choose two different adventures')
    return {name: data[name] for name in sorted(SELECTION)}


def pair_key(left_id, right_id, give, take):
    """The same either way round."""
    return frozenset((left_id, right_id)), frozenset((give.get('dex'), take.get('dex')))


def arrived(mon):
    """The species a traded Pokémon is once it arrives, after any trade evolution."""
    return mon.get('arrived_dex', mon.get('dex'))


def recent_pairs(history, now):
    pairs = set()
    for row in history:
        if not _traded(row) or now - row['updated_at'] >= PAIR_COOLDOWN_SECONDS:
            continue
        participants = row['plan']['participants']
        display = (row.get('result') or {}).get('display', {})
        offers = row['plan'].get('display_offers', {})
        first, second = participants[0], participants[-1]
        sent = (display.get(first) or {}).get('sent') or offers.get(first) or {}
        received = (display.get(first) or {}).get('received') or offers.get(second) or {}
        pairs.add(pair_key(first, second, sent, received))
    return pairs


def visited(visits, aid, campaign, key):
    """Older releases recorded a trainer and stats signature as the key, so that form counts too."""
    return bool(key) and ((aid, campaign, base(key)) in visits or (aid, campaign, legacy(key)) in visits)


def _failure_kind(error):
    """An error with its transaction and adventure ids removed, so repeats compare equal."""
    return re.sub(r'[0-9a-f]{32}', '', error or '').strip()


def _newest_first(history):
    return sorted(history, key=lambda row: row['updated_at'], reverse=True)


def _traded(row):
    return row['phase'] == 'completed' and row['decision'] == 'COMMIT'


def _waits(runs, now):
    """{key: until} of each run of failures, a ``count`` and its ``latest`` time, that still keeps its key waiting."""
    out = {}
    for key, run in runs.items():
        if run['count'] >= FAILURE_BACKOFF_AFTER:
            until = run['latest'] + min(FAILURE_BACKOFF_SECONDS * 2 ** (run['count'] - FAILURE_BACKOFF_AFTER),
                                        FAILURE_BACKOFF_MAX)
            if until > now:
                out[key] = until
    return out


def failure_backoff(history, now=None):
    """Pokémon automatic trading leaves out for now, as {(adventure, legacy key): until}.

    Only the latest run of identical failures since the Pokémon last traded counts. A failure the
    owner caused is not counted.
    """
    now = time.time() if now is None else now
    runs, closed = {}, set()
    for row in _newest_first(history):
        plan = row['plan']
        sides = [(plan.get(side + '_id'), legacy(plan.get(side + '_key'))) for side in ('left', 'right')]
        if _traded(row):
            closed.update(sides + [(aid, WHOLE_GAME) for aid, _ in sides])
            continue
        error = row.get('error') or ''
        if row['phase'] != 'aborted' or 'Cancelled by the owner' in error or SET_ASIDE in error:
            continue
        kind = _failure_kind(error)
        tagged = FAILED_TAG.search(error)
        if (PC_FULL in error or any(text in error for text in NO_PARTY_ROOM + TRAVEL_TIMEOUTS)) and tagged:
            # These failures refuse every Pokémon the game offers, so the whole game waits.
            sides = sides + [(tagged.group(1), WHOLE_GAME)]
        for side in sides:
            if side in closed or not all(side):
                continue
            run = runs.setdefault(side, {'kind': kind, 'count': 0, 'latest': row['updated_at']})
            if run['kind'] == kind:
                run['count'] += 1
            else:
                closed.add(side)
    return _waits(runs, now)


SESSION_SILENT = 'Cable Club session stopped responding'
SESSION_FAILURES = ('Cable Club session failed', 'Cable Club session exceeded its deadline', SESSION_SILENT)


def pair_backoff(history, now=None):
    """Pairs of adventures automatic trading keeps apart for now, as {frozenset((left, right)): until}.

    Counts the failed link cable sessions between the two since they last traded, whatever each failure
    was. Each try can pick different Pokémon, so the per-Pokémon backoff alone never starts. A trade the
    owner chooses still runs.
    """
    now = time.time() if now is None else now
    runs, closed = {}, set()
    for row in _newest_first(history):
        plan = row['plan']
        pair = frozenset((plan.get('left_id'), plan.get('right_id')))
        if pair in closed or None in pair:
            continue
        if _traded(row):
            closed.add(pair)
            continue
        error = row.get('error') or ''
        if row['phase'] != 'aborted' or not any(text in error for text in SESSION_FAILURES):
            continue
        run = runs.setdefault(pair, {'count': 0, 'latest': row['updated_at']})
        run['count'] += 1
    return _waits(runs, now)


def stalled(game):
    return bool((game.get('summary') or {}).get('stalled'))


def travel_failures(history, now=None):
    """Adventures whose trade ran out its travel deadline within STALLED_TRAVEL_SECONDS, with none completed
    since.

    A stalled game is left out only after one of these. Red, Blue and Yellow have no waiting state, so a
    game whose next Pokédex entry needs a trade can show as stalled while it can still travel.
    """
    now = time.time() if now is None else now
    out, traded = set(), set()
    for row in _newest_first(history):
        plan = row['plan']
        if _traded(row):
            traded.update((plan.get('left_id'), plan.get('right_id')))
            continue
        error = row.get('error') or ''
        tagged = FAILED_TAG.search(error)
        if (row['phase'] == 'aborted' and tagged and tagged.group(1) not in traded
                and any(text in error for text in TRAVEL_TIMEOUTS)
                and now - row['updated_at'] < STALLED_TRAVEL_SECONDS):
            out.add(tagged.group(1))
    return out


def end_cable_worker(process):
    """A worker blocked in the kernel outlives even a kill. That must not replace the session's own result
    or keep a shutdown from waiting for the scheduler."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            log.warning('A cable worker is still running after it was killed')


class TradePass:
    """What one pass of the automatic trader knows of the adventures and their past trades."""

    def __init__(self, registry, history):
        self.history = history
        # When each adventure last traded, when each two did with each other, and when each last tried to.
        self.last, self.together, self.tried = {}, {}, {}
        for row in history:
            pair = frozenset(row['plan']['participants'])
            for aid in pair:
                self.tried[aid] = max(self.tried.get(aid, 0), row['updated_at'])
                if _traded(row):
                    self.last[aid] = max(self.last.get(aid, 0), row['updated_at'])
                    self.together[pair] = max(self.together.get(pair, 0), row['updated_at'])
        self.games = sorted(registry.adventures(), key=lambda game: (self.last.get(game['id'], 0), game['id']))
        self.campaigns = {game['id']: game['campaign_id'] for game in self.games}
        self.owners = {game['id']: game.get('owner_id') for game in self.games}
        self.visits = registry.completed_trade_visits()
        self.pairs = recent_pairs(history, time.time())
        self.species_traded = self._species_traded()
        # Each adventure's trading switches, and the pairs whose sessions keep failing.
        self.settings, self.apart = {}, set()
        self.receivers, self.gains = {}, {}

    def gain(self, sender, mon, aid, inventory):
        """The Gain of ``mon`` from ``sender`` to ``aid``. Rating is slow, so a pass does it once for each."""
        key = sender, mon['trade_key'], aid
        if key not in self.gains:
            if aid not in self.receivers:
                self.receivers[aid] = Receiver(inventory)
            self.gains[key] = self.receivers[aid].gain(mon)
        return self.gains[key]

    def _species_traded(self):
        """{(adventure, dex number): when it last sent or got one}."""
        species = {}
        for row in _newest_first(self.history):
            if not _traded(row):
                continue
            plan = row['plan']
            display = (row.get('result') or {}).get('display', {})
            offers = plan.get('display_offers', {})
            for aid in plan['participants']:
                if plan.get('campaign_ids', {}).get(aid) != self.campaigns.get(aid):
                    continue
                peer = next(other for other in plan['participants'] if other != aid)
                details = display.get(aid) or {}
                traded = {(details.get('sent') or offers.get(aid) or {}).get('dex'),
                          (details.get('received') or offers.get(peer) or {}).get('dex')}
                for dex in traded - {None}:
                    species.setdefault((aid, dex), row['updated_at'])
        return species

    def linked(self):
        return [game['id'] for game in self.games
                if game['state'] == 'running' and game['desired_state'] == 'running' and not game['archived']
                and game['version'] in LINKABLE and not (game.get('provenance') or {}).get('trading_blocked')]

    def paired(self, left_id, right_id):
        """Adventures of two different people trade automatically only when both owners opted in."""
        left, right = self.settings[left_id], self.settings[right_id]
        return (frozenset((left_id, right_id)) not in self.apart and left['enabled'] and right['enabled']
                and (self.owners[left_id] == self.owners[right_id]
                     or left['across_owners'] and right['across_owners']))

    def idle(self, left_id, right_id, seconds):
        """Whether the two adventures did not trade with each other for that long, and both rested since any trade."""
        return (time.time() - self.together.get(frozenset((left_id, right_id)), 0) >= seconds
                and self.rested(left_id, right_id))

    def paused(self, aid):
        return time.time() - self.tried.get(aid, 0) < COOLDOWN_SECONDS

    def resting(self, aid, since=0):
        """Whether the adventure pauses because its last try was a trade, finished after ``since``. A failed try is none."""
        return self.paused(aid) and self.last.get(aid, -1) == self.tried[aid] >= since

    def rested(self, left_id, right_id):
        return time.time() - max(self.last.get(left_id, 0), self.last.get(right_id, 0)) >= REST_SECONDS

    def repeats(self, left_id, right_id, give, take, theirs, mine):
        """Whether the exchange only does again what an earlier one did. A newly available Pokédex entry always
        justifies it."""
        if (visited(self.visits, left_id, self.campaigns[left_id], take.get('trade_key')) and mine < NEW_ENTRY
                or visited(self.visits, right_id, self.campaigns[right_id], give.get('trade_key')) and theirs < NEW_ENTRY):
            return True
        return mine < NEW_ENTRY and theirs < NEW_ENTRY and pair_key(left_id, right_id, give, take) in self.pairs

    def rank(self, left_id, right_id, give, take, theirs, mine):
        """The sort key of an exchange, the best one highest. ``theirs`` and ``mine`` are each side's Gain. A side that
        gains nothing rather gets one nothing in its PC covers, and then the species it traded longest ago."""
        traded = sorted((self.species_traded.get(side, -1) for side in (
            (left_id, give.get('dex')), (left_id, arrived(take)), (right_id, take.get('dex')), (right_id, arrived(give)))),
            reverse=True)
        first = sum(mon.get('trade_preference') == FIRST for mon in (give, take))
        return (first, mine.points + theirs.points, bool(mine.points and theirs.points),
                -sum(gain.covered and not gain.points for gain in (mine, theirs)),
                -sum(bool(mon.get('trained')) for mon in (give, take)),
                -sum(mon.get('present', 0) for mon in (give, take)), [-when for when in traded],
                -max(self.last.get(left_id, 0), self.last.get(right_id, 0)),
                -(give.get('level', 0) + take.get('level', 0)),
                give.get('trade_key') or '', take.get('trade_key') or '')


class Coordinator:
    def __init__(self, manager):
        self.manager = manager
        self.registry = manager.registry
        # guard may be held across worker calls. view_guard only covers the in-memory display caches, so
        # the trading page never waits on a worker.
        self.guard = threading.RLock()
        self.view_guard = threading.Lock()
        self.execution = threading.Lock()
        self.closed = threading.Event()
        self.scheduler = None
        self.loop = None
        self.process = None
        self.process_guard = threading.Lock()
        self.previews = {}
        self.last_message = 'Your adventures will trade automatically when a useful exchange is ready.'
        self.next_recovery_at = 0
        self.recovery_failures = {}
        self.ineligible = {}
        # pass_counts are since summary_started. pass_rated is the last pass's rated offers by the receiver's
        # generation, which the smoke's trade pass reads too.
        self.pass_counts = Counter()
        # What the last pass read and the pairs it found an exchange for, or None when it did not get that far.
        self.last_pass = None
        self.pass_rated = Counter()
        # The generations with a game that rests after a trade since ``began``, in the last pass.
        self.pass_resting, self.began = set(), time.time()
        self.summary_started = time.monotonic()
        self.prepare_timeout = PREPARE_SECONDS
        self.prepare_poll = 1
        self.session_timeout = 960
        # The most seconds a session may go without a progress report. Below normal speed it stretches.
        self.session_silence = 120
        self.display_species = None
        self.gen2_species = None
        self.display_cache = {}
        self.manual_guard = threading.Lock()
        self.manual_drain = threading.Lock()
        self.manual_progress = {}
        # The last whole party and PC each adventure showed while free, for when it is busy.
        self.manual_seen = {}
        # Adventures whose last inventory said they cannot take part in a trade, and why.
        self.trade_blocked = {}

    def _species(self, species):
        if self.display_species is None:
            from ..game_data import load
            try:
                data = load('strategy.json', directory=self.manager.assets.game_data_dir)
                names = load('tables.json', directory=self.manager.assets.game_data_dir)['dex']
                self.display_species = {key: {**value, 'name': names.get(str(value['dex']),
                    value['name'].replace('_', ' ').title())} for key, value in data['species'].items()}
            except (RuntimeError, KeyError):
                return {}
        return self.display_species.get(str(species), {})

    def _gen2_species(self):
        """Read once: loading a bundle parses and checksums about 3 MB."""
        if self.gen2_species is None:
            from ..gen2.data import GameData
            root = self.manager.assets.game_data_dir
            game = next((game for game in ('gold', 'silver', 'crystal') if (root / 'gen2' / game).exists()), None)
            if game is None:
                return {}
            self.gen2_species = GameData.load(root, game).species
        return self.gen2_species

    def _mon_display(self, offer):
        if not isinstance(offer, dict):
            return None
        species = _display_number(offer.get('species'), 255)
        gen2 = offer.get('cartridge_generation') == 2
        if gen2 and species:
            data = {**self._gen2_species().get(species, {}), 'dex': species}
        else:
            data = self._species(species) if species else {}
        result = {'species': species, 'dex': _display_number(data.get('dex', offer.get('dex')), 251 if gen2 else 151),
                  'name': _display_text(data.get('name') or offer.get('name')),
                  'nickname': _display_text(offer.get('nickname', offer.get('nick'))),
                  'level': _display_number(offer.get('level'), 100), 'evolved_from': None}
        if gen2:
            result['cartridge_generation'] = 2
            if offer.get('shiny') is True:
                result['shiny'] = True
        return result if any(value is not None for value in result.values()) else None

    def _receipt_display(self, receipt):
        if receipt.get('cartridge_generation') == 2 and receipt.get('outgoing_display'):
            return self._mon_display({**receipt['outgoing_display'], 'cartridge_generation': 2})
        try:
            raw = bytes.fromhex(receipt['outgoing']['struct'])
            nick = bytes.fromhex(receipt['outgoing']['nickname'])
            if len(raw) != 44 or len(nick) != 11:
                return None
            return self._mon_display({'species': raw[0], 'level': raw[33], 'nickname': _nickname(nick)})
        except (KeyError, TypeError, ValueError):
            return None

    def _historical_receipt(self, row, aid):
        path = self.manager.root / 'adventures' / validate_id(aid) / 'pokesim.sqlite'
        if not path.is_file():
            return {}
        try:
            with closing(schema.connect(path, read_only=True, timeout=0.1)) as connection:
                saved = connection.execute('SELECT v FROM kv WHERE k=?',
                                           ('managed_interaction:' + row['id'],)).fetchone()
            receipt = json.loads(saved[0]) if saved else {}
            if (receipt.get('id') == row['id'] and receipt.get('plan_digest') == row['plan']['plan_digest']):
                return receipt
        except (sqlite3.Error, ValueError, TypeError, AttributeError):
            pass
        return {}

    def _trade_display(self, row, receipts=None, manifest=None):
        result = manifest if manifest is not None else row.get('result') or {}
        with self.view_guard:
            cached = self.display_cache.get(row['id'])
        if receipts is None and cached and cached[0] == row['updated_at']:
            return cached[1]
        committed = row['decision'] == 'COMMIT' or manifest is not None
        stored = result.get('display', {}) if committed else {}
        offered = row['plan'].get('display_offers', {})
        participants = row['plan']['participants']
        receipts = receipts if receipts is not None else {
            aid: self._historical_receipt(row, aid) for aid in participants
            if not stored.get(aid) and not offered.get(aid)}
        sent = {aid: self._receipt_display(receipts.get(aid, {})) or self._mon_display(
            (stored.get(aid) or {}).get('sent') or offered.get(aid)) for aid in participants}
        if committed:
            for aid in participants:
                peer = next(other for other in participants if other != aid)
                evidence = (result.get('participants', {}).get(peer, {}).get('evidence')
                            or receipts.get(peer, {}).get('staged', {}).get('evidence') or {})
                source_species = _display_number(evidence.get('incoming_species'), 255)
                if sent[aid] is None and source_species:
                    sent[aid] = self._mon_display({'species': source_species})
        display = {}
        for aid in participants:
            peer = next(other for other in participants if other != aid)
            incoming = sent[peer]
            received = dict(incoming) if incoming else None
            if committed:
                evidence = (result.get('participants', {}).get(aid, {}).get('evidence')
                            or receipts.get(aid, {}).get('staged', {}).get('evidence') or {})
                actual = _display_number(evidence.get('received_species'), 255)
                if actual:
                    saved_received = (stored.get(aid) or {}).get('received') or {}
                    base = saved_received or incoming or {}
                    if evidence.get('time_capsule'):
                        base = {**base, 'cartridge_generation': evidence['cartridge_generation'], 'species': None,
                                'dex': None, 'name': None}
                    same_species = base.get('species') == actual
                    received = self._mon_display({**base, 'species': actual,
                        'name': base.get('name') if same_species else None,
                        'dex': base.get('dex') if same_species else None})
                    before = _display_number(evidence.get('incoming_species'), 255)
                    if before and before != actual:
                        origin = self._mon_display({**(saved_received.get('evolved_from') or incoming or {}),
                                                    'species': before})
                        received['evolved_from'] = {key: origin[key] for key in ('name', 'species', 'dex')}
                    if evidence.get('default_name_evolved'):
                        received['nickname'] = received['name'].upper() if received['name'] else None
                elif (stored.get(aid) or {}).get('received'):
                    received = self._mon_display(stored[aid]['received'])
                    origin = self._mon_display(stored[aid]['received'].get('evolved_from'))
                    if origin:
                        received['evolved_from'] = {key: origin[key] for key in ('name', 'species', 'dex')}
                else:
                    received = None
            display[aid] = {'sent': sent[aid], 'received': received}
        if row['phase'] in TERMINAL:
            with self.view_guard:
                if len(self.display_cache) >= 2048:
                    self.display_cache.pop(next(iter(self.display_cache)))
                self.display_cache[row['id']] = (row['updated_at'], display)
        return display

    def reserved(self, aid):
        return any(aid in row['plan']['participants'] for row in self.registry.transactions(unresolved=True))

    def lock(self, aid, key, save):
        """Run ``save``, which sets the lock of ``key`` in an adventure an exchange holds. The exchange's last step runs
        under the same guard, so it heeds every lock saved here (Participant.better_stays), or the lock is refused."""
        with self.guard:
            for row in self.registry.transactions(unresolved=True):
                plan = row['plan']
                if aid in plan['participants'] and (row['decision'] or row['phase'] == 'staging' or plan.get('manual')):
                    raise Conflict('This Pokémon is being traded right now' if key in (plan['left_key'], plan['right_key'])
                                   else 'A trade holds this adventure. Try again when it is over.')
            return save()

    def _failed_adventure(self, row):
        """The adventure a failed preparation belongs to, or None when the record cannot tell."""
        error = row.get('error') or ''
        participants = row['plan'].get('participants') or []
        tagged = FAILED_TAG.search(error)
        if tagged and tagged.group(1) in participants:
            return tagged.group(1)
        if PC_FULL in error:
            # Older records have no tag. The game that still reports a full PC is the one.
            blocked = [aid for aid in participants if self.trade_blocked.get(aid)]
            if len(blocked) == 1:
                return blocked[0]
        return None

    def _stalled(self, aid):
        try:
            return stalled(self.registry.adventure(aid))
        except KeyError:
            return False

    def _game_label(self, aid):
        try:
            game = self.registry.adventure(aid)
        except KeyError:
            return None
        version = (game.get('version') or '').title()
        return f"{game['name']} ({version})" if version and version != game['name'] else game['name']

    def _failure_reason(self, row):
        reason = self._generic_failure_reason(row)
        aid = self._failed_adventure(row) if reason.startswith('An adventure') else None
        label = aid and self._game_label(aid)
        return label + reason[len('An adventure'):] if label else reason

    @staticmethod
    def _generic_failure_reason(row):
        error = row.get('error') or ''
        if row['plan'].get('kind') == 'cable_session':
            for key, message in SESSION_REASONS.items():
                if key in error:
                    return message
        from ..interactions.cable_metadata import ABNORMAL, FILE_FAILURE
        if FILE_FAILURE in error:
            return ('The link cable session could not read or write its working files, so it stopped. '
                    'Both adventures kept their Pokémon.')
        if SESSION_SILENT in error:
            return 'The trade stopped responding, so PokeSim ended it. Both adventures kept their Pokémon.'
        if ABNORMAL in error:
            return ('Gold, Silver or Crystal rejected the Pokémon from Red, Blue or Yellow as abnormal, '
                    'because its saved types do not match its species. Both adventures kept their Pokémon.')
        if 'No supported walking route to the Cable Club' in error:
            return 'An adventure could not reach the Cable Club from its current location.'
        if 'route to the Cable Club is blocked by an unresolved obstacle' in error:
            return 'An obstacle still blocks an adventure’s route to the Cable Club.'
        if any(text in error for text in TRAVEL_TIMEOUTS):
            return 'An adventure took too long to reach the Cable Club and prepare its Pokémon.'
        if 'Resume autonomous play before preparing a trade' in error:
            return 'An adventure was paused or under manual control, so it could not prepare its Pokémon.'
        if PC_FULL in error:
            return 'An adventure has a full PC and no spare duplicate it can safely release to make room for this trade.'
        if NO_BAG_ROOM in error:
            return ('An adventure has a Pokémon in this exchange holding an item the game keeps, and its bag has no '
                    'room to take the item off. To go on, free a bag slot in that game and try again.')
        if 'route to the Cable Club needs a partner with Strength' in error:
            return 'An adventure needs a partner with Strength to reach the Cable Club.'
        if 'Cable Club preparation stopped making progress' in error:
            return 'An adventure stopped making progress while preparing for the Cable Club.'
        if any(text in error for text in NO_PARTY_ROOM):
            return 'An adventure could not safely make room in its party for the selected Pokémon.'
        if 'cannot be identified uniquely' in error or 'no longer eligible' in error:
            return 'A selected Pokémon was no longer available for this exchange.'
        if 'safe overworld' in error:
            return 'An adventure did not reach a safe stopping point in time.'
        if 'Cancelled by the owner' in error:
            return 'This exchange was cancelled.'
        if SET_ASIDE in error:
            return 'This automatic trade made way for a trade you chose.'
        return 'The exchange could not finish safely. Both adventures kept their Pokémon.'

    def _attention(self, rows):
        failures = []
        for row in rows:
            if _traded(row):
                break
            if row['phase'] == 'aborted':
                failures.append(row)
        if not failures:
            return None
        latest = failures[0]
        count = len(failures)
        lead = 'The last trade attempt did not complete.' if count == 1 else f'{count} recent trade attempts did not complete.'
        reason = self._failure_reason(latest)
        aid = self._failed_adventure(latest)
        plan = latest['plan']
        backed_off = failure_backoff(rows)
        paused = [backed_off.get((plan.get(side + '_id'), legacy(plan.get(side + '_key'))))
                  for side in ('left', 'right')]
        if aid and self.trade_blocked.get(aid):
            after = ('It is left out of automatic trades until its PC has room.' if PC_FULL in (latest.get('error') or '')
                     else 'It is left out of automatic trades until its party has room.')
        elif aid and self._stalled(aid) and aid in travel_failures(rows):
            after = 'It looks stuck, so automatic trading leaves it out until it makes progress again.'
        elif any(paused):
            after = ('The same failure repeated, so automatic trading leaves this Pokémon out until '
                     + time.strftime('%H:%M', time.localtime(max(filter(None, paused)))) + '.')
        else:
            after = 'Automatic trading will try again.'
        return {'recent_failure_count': count, 'updated_at': latest['updated_at'], 'reason': reason,
                'message': f'{lead} {reason} {after}'}

    def status(self):
        games = [game for game in self.registry.adventures() if not game['archived']]
        rows = self.registry.transactions()
        def public(row):
            return {**row, 'left_id': row['plan']['left_id'], 'right_id': row['plan']['right_id'],
                    'display': self._trade_display(row),
                    'failure_reason': self._failure_reason(row) if row['phase'] == 'aborted' else None,
                    'cancellable': row['decision'] is None and row['phase'] not in TERMINAL}
        attention = self._attention(rows)
        # Slice before building each display: the history has up to a thousand rows.
        return {'enabled': True, 'participants': [game['id'] for game in games],
                'active': [public(row) for row in rows if row['phase'] not in TERMINAL],
                'history': [public(row) for row in [row for row in rows if row['phase'] in TERMINAL][:100]],
                'recent_failures': [public(row) for row in [row for row in rows if row['phase'] == 'aborted'][:5]],
                'queued': self._queued_all(),
                'attention': attention,
                'message': attention['message'] if attention else self.last_message}

    def adventure_status(self, aid, watcher=False):
        """A watcher never learns which other adventures it traded with."""
        status = self._adventure_status(aid)
        if not watcher:
            return status
        def hidden(row):
            return {**row, 'peer_id': None, 'peer_name': 'Another adventure',
                    **({'failure_reason': None} if 'failure_reason' in row else {})}
        attention = status['attention'] and {**status['attention'], 'reason': None,
                                             'message': 'A recent trade attempt did not complete.'}
        return {**status, 'attention': attention,
                **{key: [hidden(row) for row in status[key]] for key in ('active', 'queued', 'recent_failures', 'history')}}

    def _adventure_status(self, aid):
        game = self.registry.adventure(aid)
        names = {row['id']: row['name'] for row in self.registry.adventures()}
        rows = self.registry.transactions(adventure_id=aid)
        def public(row):
            peer = next(pid for pid in row['plan']['participants'] if pid != aid)
            detail = self._trade_display(row)[aid]
            def mon(value):
                if value is None:
                    return None
                dex = value['dex']
                return {**value, 'sprite_url': portrait_url(aid, dex, bool(value.get('shiny')))}
            return {'id': row['id'], 'phase': row['phase'], 'decision': row['decision'],
                    'updated_at': row['updated_at'], 'peer_id': peer, 'peer_name': names.get(peer, 'Another adventure'),
                    'sent': mon(detail['sent']), 'received': mon(detail['received']),
                    'failure_reason': self._failure_reason(row) if row['phase'] == 'aborted' else None,
                    'recovering': bool(row['error']) or row['phase'] == 'recovering'}
        return {'adventure': {key: game[key] for key in ('id', 'name', 'version', 'state', 'archived')},
                'active': [public(row) for row in self.registry.transactions(unresolved=True, adventure_id=aid)],
                'queued': self._queued_for(aid, names),
                'attention': self._attention(rows),
                'auto_enabled': trade_settings.get(self.registry, aid)['enabled'],
                'recent_failures': [public(row) for row in [r for r in rows if r['phase'] == 'aborted'][:5]],
                'history': [public(row) for row in [r for r in rows
                            if _traded(r)][:20]]}

    def _queued_for(self, aid, names):
        waiting = [entry for entry in self._manual_entries() if entry['state'] in MANUAL_WAITING]
        busy = self.busy_adventures() if waiting else set()
        rows = []
        for position, entry in enumerate(waiting, 1):
            if aid not in (entry['left_id'], entry['right_id']):
                continue
            peer = entry['right_id'] if entry['left_id'] == aid else entry['left_id']
            rows.append({'id': entry['id'], 'state': entry['state'], 'position': position,
                         'peer_id': peer, 'peer_name': names.get(peer, 'Another adventure'),
                         'created_at': entry['created_at'], 'cancellable': entry['state'] == 'queued',
                         'busy': bool(busy & {entry['left_id'], entry['right_id']})})
        return rows

    def _queued_all(self):
        waiting = [entry for entry in self._manual_entries() if entry['state'] in MANUAL_WAITING]
        if not waiting:
            return []
        busy = self.busy_adventures()
        return [{'id': entry['id'], 'state': entry['state'], 'position': position,
                 'left_id': entry['left_id'], 'right_id': entry['right_id'], 'names': entry.get('names') or {},
                 'created_at': entry['created_at'], 'cancellable': entry['state'] == 'queued',
                 'busy': bool(busy & {entry['left_id'], entry['right_id']})}
                for position, entry in enumerate(waiting, 1)]

    def busy_adventures(self):
        return {aid for row in self.registry.transactions(unresolved=True) for aid in row['plan'].get('participants') or []}

    def _request(self, aid, operation, data=None, recovery=False):
        if self.closed.is_set():
            raise Refused('PokeSim is shutting down. The durable exchange will recover on startup.')
        if recovery:
            self.manager.supervisor.start(aid, recovery=True)
        child = self.manager.supervisor.child(aid)
        try:
            return child.request('GET' if data is None else 'POST', '/internal/participant/' + operation,
                                 data, timeout=55)
        except httpx.HTTPError as error:
            # A worker that hangs or drops the connection gets the callers' refusal handling too.
            raise Refused(f'Adventure worker did not answer: {error}') from error

    def inventory(self, aid):
        return self._request(aid, 'inventory')

    @staticmethod
    def _offer_for(offer, recipient):
        """``offer`` as ``recipient`` holds it once traded: the species it evolves into on the cable."""
        if offer.get('cartridge_generation') == 2 and recipient.get('cartridge_generation', 1) == 1:
            dex = offer.get('dex')
            return {**offer, 'arrived_dex': {64: 65, 67: 68, 75: 76, 93: 94}.get(dex, dex)}
        return offer

    @staticmethod
    def _compatible_pair(left, right, give, take):
        if left.get('cartridge_generation', 1) == right.get('cartridge_generation', 1):
            return True
        modern, offer, classic = (left, give, take) if left.get('cartridge_generation') == 2 else (right, take, give)
        # A classic Pokémon passes unless its own record would be rejected as abnormal.
        return bool(modern.get('time_capsule_ready') and offer.get('time_capsule_compatible')
                    and classic.get('time_capsule_compatible') is not False)

    def propose(self, data, actor=None, owners=None, across=None, still=None):
        """Record an exchange. With `actor`, only while they still own both adventures.

        `owners` maps each adventure to its owner when the trade was chosen, and `across` is whether both
        had automatic trading with other people on then. A change since refuses the exchange. `still` tells
        whether an automatic pick is worth making by the inventories read here (_worth_making).
        """
        from .ownership import owned_by
        if not isinstance(data, dict) or not SELECTION <= set(data) or set(data) - SELECTION - {'request_id', 'manual'}:
            raise Conflict('Choose two adventures and their Pokémon')
        manual = data.get('manual') is True
        tid = validate_id(data.get('request_id') or identifier())
        selection = selected_sides(data, bad_key='Select an eligible individual Pokémon')
        # A worker can take up to 55 seconds to answer, and adventure starts need the maintenance lock, so
        # inventories are read with no lock held. Everything is checked again under the locks before the
        # exchange is recorded.
        with self.manager.maintenance, self.guard:
            existing = self._admit(tid, selection)
        if existing:
            return existing
        participants = [selection['left_id'], selection['right_id']]
        display_offers = {}
        selected_inventories = []
        selected_offers = []
        for side, aid in zip(('left', 'right'), participants):
            inventory = self.manual_inventory(aid) if manual else self.inventory(aid)
            if inventory.get('holding'):
                raise Waiting('An adventure is already held for an exchange')
            if manual:
                # The owner's choice skips every rule except the limits of the cable itself.
                try:
                    selected_offer = self._manual_offer(inventory, selection[side + '_key'])
                except Missing as error:
                    error.side = side
                    raise
                selected_inventories.append(inventory)
                selected_offers.append(selected_offer)
                display_offers[aid] = self._mon_display(selected_offer)
                continue
            selected_offer = find(inventory.get('offers', []), selection[side + '_key'])
            if selected_offer is None:
                raise Ineligible(aid, selection[side + '_key'])
            selected_inventories.append(inventory)
            selected_offers.append(selected_offer)
            display_offers[aid] = self._mon_display(selected_offer)
        left, right = selected_inventories
        self._check_pair(left, right, selected_offers, manual, still)
        # A transfer ends queued trades under `offers.guard`, so the owner is checked again under it.
        with self.manager.maintenance, self._offers_guard(), owned_by(self.manager, actor, participants), self.guard:
            existing = self._admit(tid, selection)
            if existing:
                return existing
            if owners is not None:
                self._still_chosen(owners, across, manual)
            if not manual:
                self._still_free(selection, selected_inventories, selected_offers)
            campaigns = {aid: self.registry.adventure(aid)['campaign_id'] for aid in participants}
            plan = {**selection, 'participants': participants, 'campaign_ids': campaigns,
                    'attempt_id': identifier(), 'kind': 'cable_trade', 'display_offers': display_offers}
            plan.update({'manual': True} if manual else _extra_shinies(participants, selected_offers))
            leases = getattr(self.manager, 'leases', None)
            with ExitStack() as turns:
                if leases is not None:
                    # The turn waits out a lease grant under way and keeps a new one off until the trade
                    # is recorded.
                    for aid in sorted(participants):
                        turns.enter_context(leases.turn(aid))
                    held = [aid for aid in participants if leases.holder(aid)]
                    if held and not manual:
                        raise Waiting('Someone is playing this adventure by hand')
                    for aid in held:
                        # The worker hears in the background, so no send waits under these locks.
                        leases.end(aid, 'trade')
                plan['plan_digest'] = digest(plan)
                return self.registry.create_transaction(tid, plan)

    def _offers_guard(self):
        offers = getattr(self.manager, 'offers', None)
        return offers.guard if offers is not None else nullcontext()

    def _check_pair(self, left, right, offers, manual, still):
        """Refuse an exchange the cable cannot make, and an automatic one that lost its reason."""
        give, take = self._offer_for(offers[0], right), self._offer_for(offers[1], left)
        if not self._compatible_pair(left, right, give, take):
            if manual:
                raise Conflict(self._capsule_reason(left, right, give, take))
            raise NoLongerUseful('The Time Capsule needs an unlocked Gen II adventure and compatible Kanto Pokémon')
        if manual:
            return
        mine, theirs = gain(left, take).points, gain(right, give).points
        if not self._last_copies_useful(give, take, mine, theirs):
            raise NoLongerUseful('A last copy needs a new Pokédex entry for its recipient or its evolution for its owner')
        if still is not None and not still(give, take, theirs, mine):
            raise NoLongerUseful('What the exchange was chosen for is gone')

    def _still_free(self, selection, inventories, offers):
        """Refuse an automatic exchange of a Pokémon that joined a hand-picked trade or an open offer meanwhile, and of
        an extra shiny when one of its species did or its adventure switched such trades off."""
        picked = self.hand_picked_keys()
        if any(aid == selection[side + '_id'] and alike(key, selection[side + '_key'])
               for aid, key in picked for side in ('left', 'right')):
            raise Waiting('One of these Pokémon joined a trade somebody chose')
        for side, inventory, offer in zip(('left', 'right'), inventories, offers):
            aid = selection[side + '_id']
            if offer.get('extra_shiny') and not self._auto_offers(
                    aid, {**inventory, 'offers': [offer]}, picked, trade_settings.get(self.registry, aid)['extra_shinies'])[1]['offers']:
                raise Waiting('The extra shiny Pokémon stays home')

    def _refuse_cancelled(self, tid):
        if self.closed.is_set() or self.registry.transaction(tid)['decision'] == 'ABORT':
            raise Refused('Exchange was cancelled before commitment')

    def _still_automatic(self, plan, leaving):
        """Ask at the last step of an automatic exchange what propose asked: both adventures still trade by themselves, and
        nobody picked a Pokémon it needs. ``leaving`` holds the inventory of each adventure an extra shiny leaves."""
        if plan.get('manual'):
            return
        settings = trade_settings.many(self.registry, plan['participants'])
        if not all(settings[aid]['enabled'] for aid in plan['participants']):
            raise Waiting('Auto trading was turned off')
        shinies = plan.get('extra_shinies', {})
        sides = plan['left_id'], plan['right_id']
        self._still_free(plan, [leaving.get(aid, {}) for aid in sides], [shinies.get(aid, {}) for aid in sides])

    def _still_chosen(self, owners, across, manual):
        for aid, owner in owners.items():
            if self.registry.adventure(aid).get('owner_id') != owner:
                if manual:
                    raise Conflict('Cancelled: an adventure changed hands before the trade started')
                raise Waiting('An adventure changed hands')
        settings = trade_settings.many(self.registry, owners)
        if not manual and not all(settings[aid]['enabled'] for aid in owners):
            raise Waiting('Auto trading was turned off')
        if across is not None and across != all(settings[aid]['across_owners'] for aid in owners):
            raise Waiting('Trading with other people changed')

    def _admit(self, tid, selection):
        """The exchange already recorded under this request ID, or None if a new one may start."""
        try:
            existing = self.registry.transaction(tid)
        except KeyError:
            existing = None
        if existing:
            if any(existing['plan'][name] != value for name, value in selection.items()):
                raise Conflict('This request ID already belongs to another exchange')
            return existing
        if self.closed.is_set() or self.manager.suspended:
            raise Waiting('Trading is paused for application maintenance')
        if self.registry.transactions(unresolved=True):
            raise Waiting('Resolve the current Cable Club exchange before starting another')
        for aid in (selection['left_id'], selection['right_id']):
            game = self.registry.adventure(aid)
            if game['archived'] or game['state'] != 'running' or game['desired_state'] != 'running':
                raise Conflict('Both adventures must be running before an exchange')
            if (game.get('provenance') or {}).get('trading_blocked'):
                raise Conflict(game['provenance'].get('reason') or 'This imported adventure needs its legacy peers reconciled before trading')
            if game['version'] not in LINKABLE:
                raise Conflict('This cartridge has no compatible Cable Club adapter')
        return None

    def _prepare(self, row):
        deadline = time.monotonic() + self.prepare_timeout
        prepared = {}
        plan = row['plan']
        # A full PC releases one spare to make room, never a hand-picked Pokémon.
        hand_picked = self.hand_picked_keys()
        leases = getattr(self.manager, 'leases', None)
        def cancelled():
            return self.closed.is_set() or self.registry.transaction(row['id'])['decision'] == 'ABORT'
        if plan.get('manual') and leases is not None:
            for aid in plan['participants']:
                # The end of the lease may not have reached the worker yet, and a game under manual control
                # cannot prepare. No lock is held here.
                if not leases.settle(aid, deadline, cancelled):
                    if cancelled():
                        raise Refused('Cable Club preparation was cancelled')
                    raise TimeoutError(f'The adventure did not leave manual control in time (adventure {aid})')
        while len(prepared) != 2:
            if cancelled():
                raise Refused('Cable Club preparation was cancelled')
            for side, aid in zip(('left', 'right'), plan['participants']):
                if aid in prepared:
                    continue
                request = {'id': row['id'], 'plan_digest': plan['plan_digest'], 'selected_key': plan[side + '_key'],
                           'time_capsule': len({self.registry.adventure(p)['version'] in {'red', 'blue', 'yellow'}
                                                for p in plan['participants']}) == 2,
                           'protect': sorted(key for owner, key in hand_picked if owner == aid)}
                if plan.get('manual'):
                    request['manual'] = True
                try:
                    receipt = self._request(aid, 'prepare', request)
                except (RuntimeError, ValueError) as error:
                    # Some subclasses, such as JSONDecodeError, cannot be rebuilt from a message alone.
                    kind = Conflict if isinstance(error, ValueError) else Refused
                    raise kind(f'{error} (adventure {aid})') from error
                if plan.get('manual'):
                    with self.view_guard:
                        progress = self.manual_progress.setdefault(row['id'], {})
                        progress[aid] = ('ready' if receipt.get('phase') == 'prepared' else
                                         (receipt.get('preparation') or {}).get('phase') or 'travelling')
                if receipt.get('phase') == 'prepared':
                    if receipt.get('plan_digest') != plan['plan_digest'] or receipt.get('selected_key') != plan[side + '_key']:
                        raise Conflict('Preparation receipt does not match the selected exchange')
                    prepared[aid] = receipt
                elif receipt.get('phase') != 'preparing':
                    raise Conflict('Unexpected participant preparation state')
            if len(prepared) == 2:
                return prepared
            if time.monotonic() >= deadline:
                waiting = [aid for aid in plan['participants'] if aid not in prepared]
                tag = f' (adventure {waiting[0]})' if len(waiting) == 1 else ''
                raise TimeoutError('The adventures did not reach a safe Cable Club rendezvous in time' + tag)
            self.closed.wait(self.prepare_poll)
        return prepared

    def _session_plan(self, row, prepared):
        from ..interactions.link_worker import CableParticipant, CableSessionPlan
        left, right = row['plan']['participants']
        speeds = [self.registry.adventure(aid)['settings'].get('speed', 1) for aid in (left, right)]
        speed = min((value for value in speeds if value > 0), default=0)
        return asdict(CableSessionPlan(interaction_id=row['id'], attempt_id=row['plan']['attempt_id'],
            speed=speed,
            left=CableParticipant(**prepared[left]['source']), right=CableParticipant(**prepared[right]['source'])))

    def _run_cable(self, row, session_plan):
        directory = self.manager.root / 'interactions' / row['id'] / 'attempts' / row['plan']['attempt_id']
        directory.mkdir(parents=True, exist_ok=True)
        plan_path = directory / 'plan.json'
        CheckpointStore.atomic_write(plan_path, json.dumps(session_plan, sort_keys=True).encode())
        output = directory / 'outputs'
        if output.exists():
            raise Conflict('This cable attempt already has output. Recovery cannot run it a second time.')
        command = ([sys.executable, '--link-session'] if getattr(sys, 'frozen', False)
                   else [sys.executable, '-m', 'pokesim.interactions.link_worker'])
        command += ['--plan', str(plan_path), '--out', str(output), '--watch-parent']
        env = os.environ.copy()
        env['GAME_DATA_DIR'] = str(self.manager.assets.game_data_dir)
        # The worker reads one set of Gen I maps for both sides: Yellow's when every Gen I side is Yellow.
        gen1 = [self.registry.adventure(aid)['version'] for aid in row['plan']['participants']]
        gen1 = [version for version in gen1 if version in {'red', 'blue', 'yellow'}]
        env[VARIANT_ENV] = 'yellow' if gen1 and all(version == 'yellow' for version in gen1) else 'red'
        if not getattr(sys, 'frozen', False):
            env['PYTHONPATH'] = str(Path(__file__).parents[2]) + os.pathsep + env.get('PYTHONPATH', '')
        messages = deque(maxlen=100)
        silence = self.session_silence / min(1, session_plan.get('speed') or 1)
        reported = time.monotonic()
        with self.process_guard:
            if self.closed.is_set():
                raise Refused('PokeSim is shutting down')
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
            self.process = process
        def read():
            nonlocal reported
            while line := process.stdout.readline(8193):
                if len(line) > 8192:
                    continue
                messages.append(line.strip())
                try:
                    progress = json.loads(line)
                    phase = progress.get('phase')
                    if isinstance(phase, str):
                        reported = time.monotonic()
                    for aid, preview in (progress.get('sides') or {}).items():
                        if aid not in row['plan']['participants'] or not isinstance(preview, dict) or 'preview_path' not in preview:
                            continue
                        index = row['plan']['participants'].index(aid)
                        expected = output / ('left.jpg' if index == 0 else 'right.jpg')
                        if Path(preview['preview_path']).resolve() == expected.resolve():
                            with self.view_guard:
                                self.previews[aid] = {key: preview.get(key) for key in ('frame', 'map', 'x', 'y', 'side')}
                                self.previews[aid].update(interaction_id=row['id'], attempt_id=row['plan']['attempt_id'],
                                                         phase=phase, preview_path=str(expected), updated_at=time.time())
                    if phase in {'connecting', 'trading', 'saving', 'leaving', 'resuming', 'returning', 'verifying'}:
                        with self.guard:
                            current = self.registry.transaction(row['id'])
                            if current['decision'] is None:
                                self.registry.update_transaction(row['id'], phase=phase)
                except (ValueError, AttributeError):
                    pass
        reader = threading.Thread(target=read, daemon=True, name='cable-progress')
        reader.start()
        deadline = time.monotonic() + self.session_timeout
        try:
            while process.poll() is None:
                if self.closed.is_set() or self.registry.transaction(row['id'])['decision'] == 'ABORT':
                    raise Refused('Cable Club session was cancelled')
                if time.monotonic() >= deadline:
                    raise TimeoutError('Cable Club session exceeded its deadline')
                if time.monotonic() - reported >= silence:
                    raise TimeoutError(SESSION_SILENT)
                self.closed.wait(0.2)
            reader.join(timeout=2)
            if process.returncode:
                raise Refused('Cable Club session failed: ' + (messages[-1] if messages else str(process.returncode)))
            return json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
        finally:
            if process.stdin:
                process.stdin.close()
            end_cable_worker(process)
            reader.join(timeout=2)
            try:
                CheckpointStore.atomic_write(directory / 'diagnostics.json', json.dumps(list(messages)).encode())
            except OSError:
                # Windows can deny the write. The session's own result still decides the exchange.
                log.warning('Could not keep the cable diagnostics of exchange %s', row['id'], exc_info=True)
            with self.process_guard:
                if self.process is process:
                    self.process = None

    def _verify_manifest(self, row, session_plan, manifest):
        generations = {self.registry.adventure(aid)['version'] in {'gold', 'silver', 'crystal'}
                       for aid in row['plan']['participants']}
        if len(generations) == 2:
            from ..gen2.timecapsule import ADAPTER_ID
        elif True in generations:
            from ..gen2.cable_metadata import ADAPTER_ID
        else:
            from ..interactions.cable_metadata import ADAPTER_ID
        expected = hashlib.sha256(json.dumps(session_plan, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        if (manifest.get('adapter_id') != ADAPTER_ID or manifest.get('status') != 'verified' or manifest.get('schema_version') != 1
                or manifest.get('interaction_id') != row['id'] or manifest.get('attempt_id') != row['plan']['attempt_id']
                or manifest.get('plan_sha256') != expected or set(manifest.get('participants', {})) != set(row['plan']['participants'])):
            raise Conflict('Cable output does not match this exact paired attempt')

    def execute(self, tid):
        if not self.execution.acquire(blocking=False):
            return self.registry.transaction(tid)
        try:
            row = self.registry.transaction(tid)
            if row['phase'] in TERMINAL:
                return row
            if row['decision']:
                return self._recover(row)
            try:
                prepared = self._prepare(row)
                session_plan = self._session_plan(row, prepared)
                self.registry.update_transaction(tid, phase='connecting')
                manifest = self._run_cable(row, session_plan)
                self._verify_manifest(row, session_plan, manifest)
                manifest['display'] = self._trade_display(row, prepared, manifest)
                with self.guard:
                    self._refuse_cancelled(tid)
                    self.registry.update_transaction(tid, phase='staging')
                    for aid in row['plan']['participants']:
                        peer = next(other for other in row['plan']['participants'] if other != aid)
                        result = manifest['participants'][aid]
                        receipt = self._request(aid, 'stage', {'id': tid, 'attempt_id': row['plan']['attempt_id'],
                            'plan_digest': row['plan']['plan_digest'], 'result': result, 'incoming': prepared[peer].get('outgoing') or {},
                            'incoming_league_record': prepared[peer].get('outgoing_league_record')})
                        if (receipt.get('phase') != 'staged' or receipt.get('attempt_id') != row['plan']['attempt_id']
                                or receipt.get('plan_digest') != row['plan']['plan_digest']
                                or receipt.get('staged', {}).get('checkpoint_sha256') != result['checkpoint_sha256']):
                            raise Conflict('Participant did not durably stage the negotiated result')
                    leaving = {aid: self.inventory(aid) for aid in row['plan'].get('extra_shinies', {})}
                # No offer, hand-picked trade or switch changes between these questions and the decision, and a lock is
                # refused from staging on. Always take the three in this order, and ask no worker while holding them.
                with self._offers_guard(), self.guard, self.manual_guard:
                    self._refuse_cancelled(tid)
                    self._still_automatic(row['plan'], leaving)
                    row = self.registry.update_transaction(tid, decision='COMMIT', phase='committed', result=manifest, error=None)
                return self._recover(row)
            except Exception as error:
                with self.guard:    # A cancel reads and writes the exchange under it too.
                    row = self.registry.transaction(tid)
                    if row['decision'] is None:
                        row = self.registry.update_transaction(tid, decision='ABORT', phase='aborting', error=str(error))
                    elif row['decision'] == 'ABORT' and row.get('error'):
                        pass    # Keep the reason the exchange was stopped for, such as an owner cancel.
                    else:
                        self.registry.update_transaction(tid, error=str(error))
                try:
                    return self._recover(row)
                except Exception as recovery_error:
                    return self._recovering(tid, recovery_error)
        finally:
            self.execution.release()
            self._kick_manual()

    def _recover(self, row):
        tid, plan = row['id'], row['plan']
        if row['phase'] in TERMINAL:
            return row
        if row['decision'] is None:
            row = self.registry.update_transaction(tid, decision='ABORT', phase='aborting')
        if row['decision'] == 'ABORT':
            for aid in plan['participants']:
                receipt = self._request(aid, 'abort', {'id': tid}, recovery=True)
                if receipt.get('phase') != 'aborted':
                    raise Conflict('Participant did not acknowledge abort')
            row = self.registry.update_transaction(tid, phase='aborted')
        else:
            manifest = row['result']
            if not manifest:
                raise Conflict('Committed result manifest is unavailable')
            for aid in plan['participants']:
                receipt = self._request(aid, 'apply', {'id': tid, 'attempt_id': plan['attempt_id'],
                    'plan_digest': plan['plan_digest'], 'checkpoint_sha256': manifest['participants'][aid]['checkpoint_sha256']}, recovery=True)
                if receipt.get('phase') not in {'applied', 'released'} or receipt.get('decision') != 'COMMIT':
                    raise Conflict('Participant did not acknowledge committed application')
            self.registry.update_transaction(tid, phase='releasing', error=None)
            for aid in plan['participants']:
                receipt = self._request(aid, 'release', {'id': tid})
                if receipt.get('phase') != 'released':
                    raise Conflict('Participant did not acknowledge release')
            row = self.registry.update_transaction(tid, phase='completed', error=None)
            try:
                self.manager.notifications.trade_completed(row, manifest.get('display') or {})
            except Exception:
                log.exception('Could not announce trade %s', tid)
            inbox.trade_completed(self.manager, row, manifest.get('display') or {})
        self._prune_interactions()
        with self.view_guard:
            self.manual_progress.pop(tid, None)
        for aid in plan['participants']:
            self.previews.pop(aid, None)
            if self.registry.adventure(aid)['desired_state'] == 'stopped':
                # The owner stopped it during the trade. The stop reads that again under the lock a Start
                # takes, so a Start since wins.
                leases = getattr(self.manager, 'leases', None)
                try:
                    if leases is not None:
                        leases.stop_worker(aid, only_if_stopped=True)
                    else:
                        self.manager.supervisor.stop(aid, only_if_stopped=True)
                except Exception:
                    # The exchange is final. Raising would mark it recovering and replay it. The supervisor
                    # already recorded the failure on the adventure.
                    log.exception('Could not stop adventure %s after exchange %s', aid, tid)
            else:
                self.registry.transition(aid, 'running', f'exchange {tid} is done', error=None)
        return row

    def _prune_interactions(self, keep=KEEP_INTERACTIONS):
        """Nothing reads a resolved interaction's files. An unresolved one is never touched, whatever its age,
        because recovery still needs it."""
        root = self.manager.root / 'interactions'
        if not root.is_dir():
            return 0
        unresolved = {row['id'] for row in self.registry.transactions(unresolved=True)}
        resolved = [path for path in root.iterdir() if path.is_dir() and path.name not in unresolved]
        resolved.sort(key=lambda path: path.stat().st_mtime)
        removed = 0
        # keep=0 retains everything.
        for path in resolved[:-keep] if keep > 0 else []:
            try:
                shutil.rmtree(path)
                removed += 1
            except OSError:
                log.exception('Cannot remove the finished interaction directory %s', path)
        if removed:
            log.info('removed %d finished interaction directories', removed)
        return removed

    def recover_one(self, tid):
        with self.execution:
            row = self.registry.transaction(tid)
            try:
                result = self._recover(row)
            except Exception as error:
                self.recovery_failures[tid] = self.recovery_failures.get(tid, 0) + 1
                return self._recovering(tid, error)
            self.recovery_failures.pop(tid, None)
            return result

    def _recovering(self, tid, error):
        """Leave the exchange for another recovery pass. The history and both failure backoffs read the first
        reason it stopped for, so a later error is only logged."""
        with self.guard:
            first = self.registry.transaction(tid).get('error')
            if first:
                log.warning('Exchange %s is still recovering: %s', tid, error)
            return self.registry.update_transaction(tid, phase='recovering', error=first or str(error))

    def recovery_delay(self, tid):
        """Seconds. Each pass starts the worker again, so a failing recovery backs off. Retries never stop,
        because a committed exchange has to be finished on both sides."""
        failures = self.recovery_failures.get(tid, 0)
        return min(RECOVERY_BACKOFF_SECONDS * 2 ** max(0, failures - 1), RECOVERY_BACKOFF_MAX)

    def recover(self):
        for row in self.registry.transactions(unresolved=True):
            self.recover_one(row['id'])

    def cancel(self, tid):
        with self.guard:
            row = self.registry.transaction(tid)
            if row['decision'] == 'COMMIT':
                raise Conflict('This exchange is committed and must finish recovery')
            if row['phase'] in TERMINAL:
                return row
            # Both failure backoffs read the first reason.
            first = row['error'] if row['decision'] == 'ABORT' else None
            self.registry.update_transaction(tid, decision='ABORT', phase='aborting',
                                             error=first or 'Cancelled by the owner')
        self._wake_settles()
        with self.process_guard:
            if self.process and self.process.poll() is None:
                self.process.terminate()
        return self.recover_one(tid)

    @staticmethod
    def _last_copies_useful(give, take, mine, theirs):
        def allowed(outgoing, incoming, owner_gain, recipient_gain):
            if not outgoing.get('last_copy') or recipient_gain >= 100:
                return True
            evolved = outgoing.get('arrived_dex')
            # A third game can swap its Kadabra for an already evolved Alakazam.
            # Its partner may know both, while the sender completes its own entry.
            return (owner_gain >= 100 and evolved is not None and evolved != outgoing.get('dex')
                    and incoming.get('arrived_dex', incoming.get('dex')) == evolved)
        return allowed(give, take, mine, theirs) and allowed(take, give, theirs, mine)

    def _wanted_shinies(self, this, inventories, left_out):
        """{adventure: [[dex, *DVs]] of its extra shinies another adventure gains now, at most SHINIES_HELD}, None for
        one that offers nothing only for the moment."""
        def taken(aid, inventory, offer):
            return any(peer != aid and peer not in left_out and this.settings[peer]['enabled'] and this.paired(aid, peer)
                       and (offer.get('time_capsule_compatible') is not False
                            or inventory.get('cartridge_generation', 1) == other.get('cartridge_generation', 1))
                       and this.gain(aid, self._offer_for(offer, other), peer, other).points for peer, other in inventories)
        return {aid: None if inv.get('trade_pause') else
                [[offer['dex'], *offer['dvs']] for offer in inv.get('offers', [])
                 if offer.get('extra_shiny') and taken(aid, inv, offer)][:SHINIES_HELD]
                for aid, inv in inventories}

    def _refresh_collection_demand(self, inventories, left_out=frozenset(), paired=None, shinies=None):
        """Tell each linked game which species the others miss, which missing species they offer and which of its extra
        ``shinies`` they would take (_wanted_shinies).

        A game in ``left_out`` can neither take nor send a Pokémon for now, but is still asked to collect for
        the others. Only the offers of a peer ``paired(aid, peer)`` allows count as supply, and only while
        the game has one of its own to give back: a store purchase waits for supply.
        """
        missing = {aid: set(range(1, inv.get('dex_total', 151) + 1)) - set(inv.get('owned', [])) for aid, inv in inventories}
        payloads = []
        for aid, inventory in inventories:
            requests = {str(dex): count for dex, count in Counter(
                dex for peer, inv in inventories if peer != aid and peer not in left_out
                for dex in missing[peer] if dex <= inventory.get('dex_total', 151)).items()}
            supply = sorted({dex for peer, inv in inventories if peer != aid and peer not in left_out
                             and (paired is None or paired(aid, peer))
                             for offer in inv.get('offers', []) if not (offer.get('trained') or offer.get('covered'))
                             if any(self._compatible_pair(inventory, inv, give, offer) for give in inventory.get('offers', [])
                                    if not give.get('extra_shiny'))
                             and (dex := self._offer_for(offer, inventory).get('arrived_dex', offer.get('dex')))
                             in missing[aid]})
            # The game may release the copies these trainers traded it.
            partners = sorted({inv['player_id'] for peer, inv in inventories
                               if peer != aid and type(inv.get('player_id')) is int})
            payloads.append((aid, {'requests': requests, 'supply': supply,
                                   'peers': sum(peer != aid and (paired is None or paired(aid, peer)) for peer, _ in inventories),
                                   'partners': partners, 'shinies': (shinies or {}).get(aid, [])}))

        def push(item):
            aid, payload = item
            try:
                self._request(aid, 'collection_demand', payload)
            except (RuntimeError, OSError):
                log.debug('Collection requests could not reach adventure %s', aid)
        together(push, payloads)

    def pairs_apart(self, ids):
        """The pairs of the adventures `ids` that pair_backoff keeps apart now. No wait outlasts
        FAILURE_BACKOFF_MAX, so only a pair whose session failed within it is read."""
        now, ids = time.time(), set(ids)
        failed = {frozenset((row['plan'].get('left_id'), row['plan'].get('right_id')))
                  for row in self.registry.aborted_since(now - FAILURE_BACKOFF_MAX)
                  if any(text in (row.get('error') or '') for text in SESSION_FAILURES)}
        return {pair for both in failed if both <= ids and len(both) == 2
                for pair in pair_backoff(self.registry.pair_transactions(*both), now)}

    def schedule_once(self):
        self.pass_rated, self.pass_resting, self.last_pass = Counter(), set(), None
        if self.closed.is_set() or self.manager.suspended or self.execution.locked():
            return None
        pending = self.registry.transactions(unresolved=True)
        if pending:
            return self._retry_recovery(pending[0])
        if self.manual_waiting():
            last = self.drain_manual()
            if last is not None or not self.manual_waiting() or self.execution.locked() or self.registry.transactions(unresolved=True):
                return last
            # The next chosen trade waits for an adventure that is still held. Others may trade meanwhile.
        # A chosen trade that waits comes before any new automatic trade for its two adventures.
        chosen = self._manual_waiting_ids()
        this = TradePass(self.registry, self.registry.transactions())
        inventories = self._read_inventories(this.linked())
        # A game with auto trading off still counts towards what the others are asked to collect.
        this.settings = trade_settings.many(self.registry, [aid for aid, _ in inventories])
        this.apart = self.pairs_apart(aid for aid, _ in inventories)
        reserved = self._held_back(this, time.monotonic())
        # A game whose every offer waits cannot take what the others would collect for it.
        inventories = [self._auto_offers(aid, inv, reserved, this.settings[aid]['enabled'] and this.settings[aid]['extra_shinies'])
                       for aid, inv in inventories]
        left_out = {aid for aid, key in reserved if key == WHOLE_GAME}
        self._refresh_collection_demand(inventories, left_out, this.paired, self._wanted_shinies(this, inventories, left_out))
        waiting = {aid for entry in self._manual_entries() if entry['state'] in MANUAL_WAITING
                   for aid in (entry['left_id'], entry['right_id'])}
        self.pass_resting = {inv.get('cartridge_generation', 1) for aid, inv in inventories if this.resting(aid, self.began)}
        inventories = [(aid, inv) for aid, inv in inventories
                       if this.settings[aid]['enabled'] and not this.paused(aid) and aid not in waiting]
        candidates = self._score_exchanges(this, inventories) or self._friendly_swaps(this, inventories)
        self.last_pass = this, dict(inventories), {frozenset(candidate[1:3]) for candidate in candidates}
        if candidates and self._manual_waiting_ids() - chosen:
            # A trade the owner chose arrived while automatic candidates were scored.
            return self.drain_manual()
        if candidates:
            return self._start_automatic(this, max(candidates, key=lambda item: item[0]))
        self.last_message = 'Your adventures are playing. They will trade when a useful exchange is ready.'
        return None

    def _retry_recovery(self, row):
        if row['phase'] != 'recovering' or time.monotonic() < self.next_recovery_at:
            return None
        tid = row['id']
        self.next_recovery_at = time.monotonic() + self.recovery_delay(tid)
        self.last_message = ('Finishing an interrupted trade. Your progress is saved.'
                             if self.recovery_failures.get(tid, 0) < 3 else
                             'An interrupted trade is not finishing. Both adventures keep their saves, '
                             'and it will keep trying more slowly. Check the logs.')
        return self.recover_one(tid)

    def _read_inventories(self, linked):
        """(adventure, inventory) of each linked adventure that answers and holds no trade already."""
        def read(aid):
            try:
                return self.inventory(aid)
            except (RuntimeError, OSError):
                return None
        found = [(aid, inventory) for aid, inventory in zip(linked, together(read, linked)) if inventory is not None]
        self.trade_blocked = {aid: inventory.get('trade_blocked') or '' for aid, inventory in found}
        return [(aid, inventory) for aid, inventory in found if not inventory.get('holding')]

    def _held_back(self, this, now):
        """(adventure, trade key) of each Pokémon automatic trading leaves alone, WHOLE_GAME for all of a game's."""
        late = travel_failures(this.history)
        # No exchange is recorded when an offer vanishes before it begins, so the history never shows it.
        self.ineligible = {side: until for side, until in self.ineligible.items() if until > now}
        return (self.hand_picked_keys() | set(failure_backoff(this.history)) | set(self.ineligible)
                | {(game['id'], WHOLE_GAME) for game in this.games if stalled(game) and game['id'] in late})

    def _score_exchanges(self, this, inventories):
        """Every exchange worth making between two of the adventures, with its rank first."""
        candidates = []
        for index, (left_id, left) in enumerate(inventories):
            for right_id, right in inventories[index + 1:]:
                if not this.paired(left_id, right_id):
                    continue
                gives, takes = ([self._offer_for(offer, other) for offer in inv.get('offers', [])
                                 if offer.get('covered') or not offer.get('trained')] for inv, other in ((left, right), (right, left)))
                theirs_by_give = [this.gain(left_id, give, right_id, right) for give in gives]
                mine_by_take = [this.gain(right_id, take, left_id, left) for take in takes]
                self.pass_rated.update(side.get('cartridge_generation', 1) for side, offers in
                                       ((right, gives), (left, takes)) for _ in offers)
                candidates += [
                    (this.rank(left_id, right_id, give, take, theirs, mine), left_id, right_id,
                     give['trade_key'], take['trade_key'], (give, theirs.points), (take, mine.points))
                    for give, theirs in zip(gives, theirs_by_give) for take, mine in zip(takes, mine_by_take)
                    if mine.points + theirs.points
                    and (theirs.points or not give.get('covered')) and (mine.points or not take.get('covered'))
                    and self._compatible_pair(left, right, give, take)
                    and self._worth_making(this, left_id, right_id, give, take, theirs.points, mine.points)]
        return candidates

    def _worth_making(self, this, left_id, right_id, give, take, theirs, mine):
        """Whether the exchange helps a game or, once both were quiet for longer, is a friendly swap."""
        # A covered copy goes only where it is better, and a trained one only to a friend, whatever it is worth there.
        rest = [mon for mon, gained in ((give, theirs), (take, mine)) if not (mon.get('covered') and gained)]
        if any(mon.get('covered') and not mon.get('trained') for mon in rest):
            return False
        if any(mon.get('trained') for mon in rest):
            mine = theirs = 0
        if this.repeats(left_id, right_id, give, take, theirs, mine):
            return False
        if mine + theirs:
            return (max(mine, theirs) >= NEW_ENTRY or this.idle(left_id, right_id, USEFUL_SECONDS)) \
                and self._last_copies_useful(give, take, mine, theirs)
        return (this.idle(left_id, right_id, FRIENDLY_SECONDS) and not (give.get('last_copy') or take.get('last_copy'))
                and give.get('dex') != take.get('dex') and arrived(give) != arrived(take))

    def _friendly_swaps(self, this, inventories):
        """Swaps of two spares that help neither game's collection, with their rank first. Each receiver keeps
        what it gets as a friend's (trade/friends.py). Only the best of each side's spares are paired, since a full PC
        offers hundreds: those the other game's PC does not cover, then the untrained ones, then a present by its
        place (trade/presents.py), then the species it got longest ago."""
        def spares(aid, inventory, peer, recipient):
            """[(spare, its Gain without points)]."""
            across = inventory.get('cartridge_generation', 1) != recipient.get('cartridge_generation', 1)
            rows = []
            for offer in inventory.get('offers', []):
                # A last copy would only take the place of a spare that may go.
                if offer.get('last_copy') or across and offer.get('time_capsule_compatible') is False:
                    continue
                if offer.get('covered') and not offer.get('trained'):
                    continue
                mon = self._offer_for(offer, recipient)
                found = this.gain(aid, mon, peer, recipient)
                rows.append((mon, Gain(0, covered=found.covered and not found.points)))
            return sorted(rows, key=lambda row: (
                row[1].covered, bool(row[0].get('trained')), row[0].get('present', 0),
                this.species_traded.get((peer, arrived(row[0])), -1),
                this.species_traded.get((aid, row[0].get('dex')), -1), row[0]['trade_key']))[:FRIENDLY_SPARES]
        return [(this.rank(left_id, right_id, give, take, theirs, mine), left_id, right_id,
                 give['trade_key'], take['trade_key'], (give, 0), (take, 0))
                for index, (left_id, left) in enumerate(inventories) for right_id, right in inventories[index + 1:]
                if this.paired(left_id, right_id) and this.idle(left_id, right_id, FRIENDLY_SECONDS)
                for give, theirs in spares(left_id, left, right_id, right)
                for take, mine in spares(right_id, right, left_id, left)
                if self._compatible_pair(left, right, give, take)
                and self._worth_making(this, left_id, right_id, give, take, 0, 0)]

    def _start_automatic(self, this, candidate):
        """Propose and run the exchange ``candidate`` (_score_exchanges). None when it no longer stands."""
        _, left_id, right_id, left_key, right_key, *_ = candidate
        pair = (left_id, right_id)
        try:
            row = self.propose({'left_id': left_id, 'right_id': right_id,
                                'left_key': left_key, 'right_key': right_key, 'request_id': identifier()},
                               owners={aid: this.owners[aid] for aid in pair},
                               across=all(this.settings[aid]['across_owners'] for aid in pair),
                               still=partial(self._worth_making, this, left_id, right_id))
        except Ineligible as error:
            # Expected now and then: offers change while inventories are read.
            self.ineligible[(error.aid, error.key)] = time.monotonic() + INELIGIBLE_SECONDS
            log.info('Automatic trade skipped: Pokémon %s of adventure %s left its offers before the exchange',
                     error.key, error.aid)
            return None
        except (Waiting, NoLongerUseful) as error:
            # An owner, a trading switch, a Pokédex or a last copy changed during the scan.
            log.info('Automatic trade skipped: %s', error)
            return None
        self.last_message = 'An exchange is preparing at the Cable Club.'
        return self.execute(row['id'])

    def hand_picked_keys(self):
        """(adventure, trade key) of each Pokémon in an unfinished hand-picked trade, or on either side of an
        open offer. Automatic trading never selects them. Without accounts, stored offers hold nothing."""
        keys = set()
        for entry in self._manual_entries():
            if entry['state'] in MANUAL_WAITING:
                keys |= {(entry['left_id'], entry['left_key']), (entry['right_id'], entry['right_key'])}
        if getattr(self.manager, 'auth_mode', 'none') != 'accounts':
            return keys
        for offer in self.registry.trade_offers(statuses=('pending', 'accepted')):
            keys.add((offer['from_id'], offer['from_key']))
            if offer['to_key']:
                keys.add((offer['to_id'], offer['to_key']))
        return keys

    def trading(self, aid, key):
        """Why the Pokémon ``key`` names cannot join the adventure's request queue: a trade has it. '' when
        none does."""
        def has(rows, sides):
            return any(row.get(owner) == aid and alike(row.get(mon), key) for row in rows for owner, mon in sides)
        chosen = ('left_id', 'left_key'), ('right_id', 'right_key')
        if has([row['plan'] for row in self.registry.transactions(unresolved=True)], chosen):
            return 'This Pokémon is in a trade under way. Wait until the trade is over.'
        if has([row for row in self._manual_entries() if row['state'] in MANUAL_WAITING], chosen):
            return 'This Pokémon is in a trade that waits in line. Cancel the trade first.'
        if getattr(self.manager, 'auth_mode', 'none') == 'accounts' and has(
                self.registry.trade_offers(statuses=('pending',)), (('from_id', 'from_key'), ('to_id', 'to_key'))):
            return 'This Pokémon is in an open trade offer. Cancel or decline the offer first.'
        return ''

    @staticmethod
    def _auto_offers(aid, inventory, reserved, shinies=False):
        """The offers automatic trading may use: never a hand-picked Pokémon, and with ``shinies`` also the extra
        shiny ones (worth.extra_shinies), less those of a species with a hand-picked one. That may be the better one."""
        held = [*(inventory.get('party') or ()), *((inventory.get('storage') or {}).get('pokemon') or ())]
        picked = {mon.get('dex') for mon in held if (key := mon.get('trade_key')) and reserved & {(aid, key), (aid, legacy(key))}}
        offers = [offer for offer in inventory.get('offers') or []
                  if (aid, WHOLE_GAME) not in reserved
                  and (shinies and offer.get('dex') not in picked if offer.get('extra_shiny') else not offer.get('shiny'))
                  and (aid, offer.get('trade_key')) not in reserved
                  and (aid, legacy(offer.get('trade_key'))) not in reserved]
        return aid, {**inventory, 'offers': offers}

    def manual_inventory(self, aid):
        """The whole party and PC for a hand-built trade. A game held for another exchange reports busy, not a
        reason, with the Pokémon it showed last when it cannot list them now."""
        try:
            inventory = self._request(aid, 'manual-inventory')
        except (RuntimeError, OSError):
            seen = self.manual_seen.get(aid)
            if seen is None or self.closed.is_set() or aid not in self.busy_adventures():
                raise
            inventory = {**seen, 'holding': True, 'hold_id': None}
        if not inventory.get('holding'):
            if not inventory.get('reason'):
                with self.view_guard:
                    self.manual_seen[aid] = inventory
            return inventory
        with self.view_guard:
            seen = self.manual_seen.get(aid) or {}
        return {**seen, **inventory, 'pokemon': inventory.get('pokemon') or seen.get('pokemon') or [],
                'reason': '', 'busy': BUSY_NOTE, 'busy_with': self._hold_partner(aid, inventory.get('hold_id'))}

    def _hold_partner(self, aid, tid):
        try:
            plan = self.registry.transaction(validate_id(tid))['plan']
        except (KeyError, ValueError, TypeError):
            return ''
        for other in plan.get('participants') or []:
            if other != aid:
                try:
                    return self.registry.adventure(other)['name']
                except KeyError:
                    return ''
        return ''

    @staticmethod
    def _manual_offer(inventory, key):
        if inventory.get('reason'):
            raise Conflict(inventory['reason'])
        row = find(inventory.get('pokemon') or [], key)
        if row is None:
            raise Missing('The selected Pokémon is no longer in that adventure')
        if row.get('blocked'):
            raise Conflict(row['blocked'])
        return dict(row)

    @staticmethod
    def _capsule_reason(left, right, give, take):
        modern, offer, classic = (left, give, take) if left.get('cartridge_generation') == 2 else (right, take, give)
        if not modern.get('time_capsule_ready'):
            return 'The Gold, Silver or Crystal adventure cannot use the Time Capsule yet. It opens the day after meeting Bill'
        # The trade builder passes the one chosen Pokémon as both sides. It comes from the left game.
        rejected = classic.get('time_capsule_compatible') is False
        if rejected and (left.get('cartridge_generation') != 2 if give is take else offer.get('time_capsule_compatible')):
            name = classic.get('nickname') or classic.get('nick') or classic.get('name') or 'This Pokémon'
            return f'{name} cannot go to a Gold, Silver or Crystal game. ' + (
                classic.get('time_capsule_reason') or 'The Time Capsule would reject it')
        name = offer.get('nickname') or offer.get('name') or 'This Pokémon'
        return f'{name} cannot go to a Red, Blue or Yellow game. ' + (offer.get('time_capsule_reason') or 'It cannot go through the Time Capsule')

    def manual_game_reason(self, game):
        """Why an adventure cannot take part in a manual trade right now, or an empty string."""
        if game['archived']:
            return 'This adventure is archived'
        if game['version'] not in LINKABLE:
            return 'This cartridge has no compatible Cable Club adapter'
        if (game.get('provenance') or {}).get('trading_blocked'):
            return game['provenance'].get('reason') or 'This imported adventure needs its legacy peers reconciled before trading'
        if game['state'] != 'running' or game['desired_state'] != 'running':
            return 'Start this adventure to trade from it'
        return ''

    def _manual_entries(self):
        return list(self.registry.setting(MANUAL_KEY, []))

    def _manual_save(self, entries):
        finished = [entry['id'] for entry in entries if entry['state'] not in MANUAL_WAITING]
        dropped = set(finished[:-KEEP_MANUAL]) if len(finished) > KEEP_MANUAL else set()
        self.registry.set_setting(MANUAL_KEY, [entry for entry in entries if entry['id'] not in dropped])

    def _manual_update(self, mid, **fields):
        with self.manual_guard:
            entries = self._manual_entries()
            found = None
            for entry in entries:
                if entry['id'] == mid:
                    entry.update(fields, updated_at=time.time())
                    found = entry
            self._manual_save(entries)
        return found

    def _manual_claim(self, mid):
        with self.manual_guard:
            entries = self._manual_entries()
            entry = next((item for item in entries if item['id'] == mid), None)
            if entry is None or entry['state'] != 'queued':
                return False
            if entry.get('cancel_requested'):
                entry.update(state='cancelled', error='Cancelled by the owner', updated_at=time.time())
                self._manual_save(entries)
                return False
            entry.update(state='starting', updated_at=time.time())
            self._manual_save(entries)
        return True

    def _manual_requeue(self, mid):
        """Put a trade that could not start back in line, unless a cancel was asked for meanwhile."""
        with self.manual_guard:
            entries = self._manual_entries()
            entry = next((item for item in entries if item['id'] == mid), None)
            if entry is None:
                return
            if entry.get('cancel_requested'):
                entry.update(state='cancelled', error='Cancelled by the owner', updated_at=time.time())
            else:
                entry.update(state='queued', updated_at=time.time())
            self._manual_save(entries)

    def manual_waiting(self):
        return any(entry['state'] in MANUAL_WAITING for entry in self._manual_entries())

    def _manual_waiting_ids(self):
        return {entry['id'] for entry in self._manual_entries() if entry['state'] in MANUAL_WAITING}

    def _kick_manual(self):
        if not self.closed.is_set() and not self.manual_drain.locked() and self.manual_waiting():
            threading.Thread(target=self.drain_manual, daemon=True, name='manual-trade').start()

    def enqueue_manual(self, data):
        if not isinstance(data, dict) or not SELECTION <= set(data) or set(data) - SELECTION - {'request_id', 'names'}:
            raise Conflict('Choose two adventures and a Pokémon from each')
        # Kept to say which Pokémon left, if one does.
        chosen = data.get('names') or {}
        names_shown = {side: chosen[side][:64] for side in ('left', 'right')
                       if isinstance(chosen, dict) and isinstance(chosen.get(side), str) and chosen[side]}
        mid = validate_id(data.get('request_id') or identifier())
        selection = selected_sides(data, bad_key='Choose a Pokémon on each side')
        owners = {}
        for aid in (selection['left_id'], selection['right_id']):
            game = self.registry.adventure(aid)
            reason = self.manual_game_reason(game)
            if reason:
                raise Conflict(f'{game["name"]}: {reason}')
            owners[aid] = game.get('owner_id')
        if self.closed.is_set() or self.manager.suspended:
            raise Conflict('Trading is paused for application maintenance')
        with self.manual_guard:
            entries = self._manual_entries()
            existing = next((entry for entry in entries if entry['id'] == mid), None)
            if existing:
                if any(existing[name] != value for name, value in selection.items()):
                    raise Conflict('This request ID already belongs to another trade')
                return existing
            try:
                self.registry.transaction(mid)
                raise Conflict('This request ID already belongs to another trade')
            except KeyError:
                pass
            now = time.time()
            entry = {'id': mid, **selection, 'state': 'queued', 'error': None, 'names': names_shown,
                     'owners': owners, 'cancel_requested': False, 'created_at': now, 'updated_at': now}
            entries.append(entry)
            self._manual_save(entries)
        return entry

    def _set_aside_automatic(self):
        """Stop an automatic trade that is still only travelling, so a chosen trade goes next."""
        with self.guard:
            for row in self.registry.transactions(unresolved=True):
                if row['decision'] is None and row['phase'] == 'preparing' and not row['plan'].get('manual'):
                    self.registry.update_transaction(row['id'], decision='ABORT', phase='aborting', error=SET_ASIDE)

    def drain_manual(self):
        if not self.manual_drain.acquire(blocking=False):
            return None
        last = None
        try:
            # Only this loop moves an entry to starting, so one seen now was cut off by a restart.
            for entry in self._manual_entries():
                if entry['state'] == 'starting':
                    try:
                        self.registry.transaction(entry['id'])
                        self._manual_update(entry['id'], state='started')
                    except KeyError:
                        self._manual_requeue(entry['id'])
            while not self.closed.is_set() and not self.manager.suspended:
                head = next((entry for entry in self._manual_entries() if entry['state'] == 'queued'), None)
                if head is None:
                    break
                if self.execution.locked() or self.registry.transactions(unresolved=True):
                    self._set_aside_automatic()
                    break
                if not self._manual_claim(head['id']):
                    continue    # Cancelled after it was read, so it stays cancelled.
                try:
                    row = self.propose({name: head[name] for name in SELECTION}
                                       | {'request_id': head['id'], 'manual': True}, owners=head.get('owners'))
                except Waiting:
                    self._manual_requeue(head['id'])
                    break
                except Missing as error:
                    # Neither save was touched.
                    side = error.side or 'left'
                    name = (head.get('names') or {}).get(side) or 'The Pokémon you chose'
                    try:
                        game = self.registry.adventure(head[side + '_id'])['name']
                    except KeyError:
                        game = 'its adventure'
                    self._manual_update(head['id'], state='rejected',
                                        error=f'Cancelled: {name} is no longer in {game}’s party or boxes')
                    continue
                except ValueError as error:
                    self._manual_update(head['id'], state='rejected', error=str(error))
                    continue
                except (RuntimeError, OSError, KeyError) as error:
                    self._manual_update(head['id'], state='rejected',
                                        error=f'An adventure could not answer: {error}')
                    continue
                entry = self._manual_update(head['id'], state='started')
                if entry and entry.get('cancel_requested'):
                    last = self.cancel(row['id'])
                    continue
                self.last_message = 'A trade you chose is preparing at the Cable Club.'
                last = self.execute(row['id'])
        finally:
            self.manual_drain.release()
        return last

    def manual_status(self, mid):
        entries = self._manual_entries()
        entry = next((entry for entry in entries if entry['id'] == mid), None)
        if entry is None:
            raise NotFound('Manual trade not found')
        return self._manual_public(entry, entries)

    def manual_statuses(self):
        entries = self._manual_entries()
        return {'trades': [self._manual_public(entry, entries) for entry in reversed(entries)]}

    def _manual_public(self, entry, entries):
        """`entries` is the queue `entry` was read from. A second read could already miss it."""
        result = {key: entry[key] for key in ('id', 'left_id', 'right_id', 'left_key', 'right_key',
                                              'state', 'error', 'created_at', 'updated_at')}
        result.update(position=None, phase=None, decision=None, failure_reason=None, display=None,
                      preparation={}, cancellable=False)
        if entry['state'] == 'queued':
            waiting = [item['id'] for item in entries if item['state'] == 'queued']
            result.update(position=waiting.index(entry['id']) + 1, cancellable=True)
        elif entry['state'] == 'starting':
            result.update(phase='checking', cancellable=not entry.get('cancel_requested'))
        elif entry['state'] == 'started':
            try:
                row = self.registry.transaction(entry['id'])
            except KeyError:
                return result
            with self.view_guard:
                progress = dict(self.manual_progress.get(row['id'], {}))
            result.update(phase=row['phase'], decision=row['decision'], display=self._trade_display(row),
                          preparation=progress if row['phase'] == 'preparing' else {},
                          cancellable=row['decision'] is None and row['phase'] not in TERMINAL,
                          error=row['error'] if row['phase'] == 'aborted' else None,
                          failure_reason=self._failure_reason(row) if row['phase'] == 'aborted' else None)
        return result

    def cancel_queued(self, mid):
        """A trade that has started is left to finish or stop safely."""
        with self.manual_guard:
            entries = self._manual_entries()
            entry = next((item for item in entries if item['id'] == mid), None)
            if entry is None:
                raise NotFound('Manual trade not found')
            if entry['state'] in {'starting', 'started'}:
                raise Conflict('This trade has already started, so it can no longer be cancelled')
            if entry['state'] == 'queued':
                entry.update(state='cancelled', error='Cancelled by the owner', updated_at=time.time())
                self._manual_save(entries)
        return self.manual_status(mid)

    def start_scheduler(self):
        if self.scheduler and self.scheduler.is_alive():
            return
        self.loop = Loop('cable-coordinator', self._schedule, 10, self.closed.wait, logger=log)
        self.summary_started = time.monotonic()
        self.scheduler = self.loop.start()

    def _schedule(self):
        try:
            self.schedule_once()
        except Exception:
            # A shutdown breaks off the exchange under way.
            self.pass_counts['failed'] += not self.closed.is_set()
            self.last_message = 'Trading is waiting and will try again. Your adventures keep their progress.'
            raise
        else:
            self.pass_counts['passes'] += 1
            self.pass_counts.update(self.pass_rated.keys())
            self.pass_counts.update(('rest', generation) for generation in self.pass_resting - self.pass_rated.keys())
        finally:
            if time.monotonic() - self.summary_started >= SUMMARY_SECONDS:
                self._summarize()

    def _summarize(self):
        now = time.monotonic()
        counts, minutes = self.pass_counts, round((now - self.summary_started) / 60)
        self.pass_counts, self.summary_started = Counter(), now
        log.info(SUMMARY, minutes, counts['passes'], counts['failed'], counts[1], counts[2], counts['rest', 1], counts['rest', 2])
        if self.last_pass is not None:
            held = {}
            for left, right, reason in held_pairs(*self.last_pass):
                held.setdefault(reason, []).append(f'{left}-{right}')
            log.info('Pairs without a trade: %s', '; '.join(
                f'{reason} {len(pairs)} ({", ".join(pairs[:PAIRS_LOGGED])})' for reason, pairs in held.items()) or 'none')

    def preview(self, aid):
        with self.view_guard:
            preview = dict(self.previews.get(aid) or {})
        if preview and self.registry.transaction(preview['interaction_id'])['phase'] not in TERMINAL:
            return preview
        return None

    def _wake_settles(self):
        """A trade waiting for a worker to leave manual control rechecks whether it should go on."""
        leases = getattr(self.manager, 'leases', None)
        if leases is not None:
            leases.wake()

    def close(self):
        self.closed.set()
        self._wake_settles()
        with self.process_guard:
            process = self.process
        if process:
            end_cable_worker(process)
        if self.scheduler and self.scheduler is not threading.current_thread():
            self.scheduler.join(timeout=60)
            if self.scheduler.is_alive():
                raise Refused('Trading shutdown exceeded its deadline. Keep the registry open until its worker exits.')
            # The rest of the time since the last summary, for the image trial.
            self._summarize()
