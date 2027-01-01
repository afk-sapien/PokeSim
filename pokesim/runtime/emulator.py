"""The half of the application's emulator that Red, Blue, Yellow, Gold, Silver and Crystal share.

``pokesim/emulator.py`` (Gen I) and ``pokesim/gen2/emulator.py`` (Gen II) subclass ``EmulatorBase``. Each keeps
what reads its own cartridge, such as boot, load, observation and the guards.
"""
from __future__ import annotations

import io
import logging
import queue
import threading
import time
import zlib

from pokecore.gen1 import BATTLE_TYPE_SAFARI

from .. import __version__, audio, config, invariants, stalls
from ..build_info import build_info
from ..events import HIGH, LOW, Event
from ..loop_errors import loop_failed
from ..state import tracking
from . import capture, trace
from .game_loop import GameLoop
from .manifest import checkpoint_manifest
from .policy import BUTTONS, Action
from .reload import FRAMES_PER_SECOND, reload_target, settled
from .restart import restart

log = logging.getLogger(__name__)

# Written on the way into the League, the last place before an Elite Four attempt.
LEAGUE_CHECKPOINT = 'league-entry.state'
# What readable_metadata gives for a save whose manifest cannot be read or checked.
DAMAGED = object()


def readable_metadata(emu, path):
    """A save's metadata, or DAMAGED. A kill between a save's two renames can leave the state without its
    manifest, and a reload must pass over such a save."""
    try:
        return emu.store.checkpoint_metadata(path)
    except (ValueError, OSError, EOFError, zlib.error) as error:
        logged = vars(emu).setdefault('damaged_saves', set())
        if path.name not in logged:
            logged.add(path.name)
            log.warning('Passing over damaged save %s: %s', path.name, error)
        return DAMAGED
# Kept by name, so a wrong rewind or restart can be undone from the saves list.
BEFORE_LOAD_CHECKPOINT = 'before-load.state'
BEFORE_RESTART_CHECKPOINT = 'before-restart.state'
NOT_KEPT = {BEFORE_LOAD_CHECKPOINT: 'The game could not be saved before the rewind, so it did not rewind.',
            BEFORE_RESTART_CHECKPOINT: 'The game could not be saved before the restart, so it did not restart.'}
LOAD_REFUSED = 'The game could not load this save, so it did not rewind.'
# Frames a manual press holds its button and then waits.
MANUAL_PRESS = (6, 2)
# Small, so a held key on the page cannot queue up seconds of input.
MANUAL_QUEUE = 2
SNAPSHOT_EVERY = 30       # frames between observations
CHUNK = 4                 # frames per render and pacing step while nobody listens
WATCH_GRACE = 2.0         # seconds a frame request keeps the stream considered live
MAX_SPEED = 16.0
RETAKE_FRAMES = 600       # how long a journal picture waits for a fade or warp to end
HALL_FRAMES = 3600        # Gen II saves a full PC for about 1,860 frames before the Hall of Fame shows anyone
BLANK_SHARE = 0.98        # a frame this much one colour shows nothing worth keeping
# The background palette register, which every fade of the six cartridges steps to and from FULL_PALETTE.
FADE_PALETTE, FULL_PALETTE = 0xFF47, 0xE4
# Written while the screen fades in: an arrival, a won battle, and a League win on the way into the Hall of Fame.
FADES_IN = ('map', 'trainer', 'champion')
EVOLUTION_FRAMES = 1800   # how long the "evolved into" screen may wait for its journal entry
NO_EVOLUTION = 0, None    # (frame, picture) of the last "evolved into" screen
OLD_PLACE_FRAMES = 30     # Gen I shows the old place this long after the map changed
FADED_FRAMES = 120        # every fade is over by now, and a dark cave never reaches FULL_PALETTE
# A save without the latest completed trade or custom reward would undo it, so it never loads.
BARRIERS = (('trade_barrier', 'trade_id'), ('custom-reward-barrier-v1', 'reward_id'))


def blank_frame(image) -> bool:
    """True for a frame caught mid-fade or mid-warp."""
    pixels = image.width * image.height
    colors = image.getcolors(pixels)
    return bool(colors) and max(count for count, _ in colors) >= BLANK_SHARE * pixels


class EmulatorBase(trace.QueueHost):
    generation = 0
    stopping = False
    # (event id, event, place, frame) of entries that wait for a picture, and the frame after which they wait no
    # more. The place is the map of one of FADES_IN, else None.
    _retakes = ()
    _retake_until = 0
    _palette = None
    _evolution = NO_EVOLUTION
    # How many restarts and rewinds have replaced the game. The page passes the count it saw, so a
    # retry queued behind one that ran never replaces the game a second time.
    replacements = 0
    _audio_enabled = False
    # Encoding a frame costs far more than emulating one, so only encode while something asks for frames.
    # Class defaults, so a partially built emulator still ticks.
    _watch_until = 0.0
    _last_publish = 0.0
    frame = 0
    stuck_frame = 0
    last_reload_frame = -10 ** 9
    invalid_frame = None
    battle_frame = None
    # The battle_clock.ThrowClock of this wild battle.
    throws = None
    # Whether a push carries the entry's emoji tags. Gen II sends none.
    PUSH_TAGS = True
    # The sentence a stall entry ends with.
    STALL_NOTE = ''

    def stop(self):
        self.stopping = True
        self.commands.put(('stop', None))
        self.thread.join(timeout=20)
        if self.thread.is_alive():
            raise RuntimeError('The emulator did not stop within 20 seconds')

    def health(self) -> dict:
        alive = self.thread.is_alive()
        age = max(0, time.monotonic() - self.last_activity)
        healthy = alive and not self.fatal_error and age < 30 and not self.stopping
        return {'ok': healthy, 'worker_alive': alive, 'activity_age_seconds': round(age, 1),
                'error': self.fatal_error}

    def _shared_status(self) -> dict:
        from .. import rewards
        from ..randomized import status as randomizer_status
        return {'version': __version__, 'build': build_info(), 'viewer_only': config.VIEWER_ONLY,
                'stopped': self.frozen, 'health': self.health(), 'paused': self.paused,
                'manual_mode': self.manual_mode, 'speed': self.speed, 'policy': self.policy.describe(),
                'frame': self.frame, 'rom': self.rom_note, 'play_clock': self.play_clock.status(),
                'performance': {'frames': self.executed_frames, 'sampled_at': time.monotonic()},
                'uptime': int(time.time() - self.started_at),
                'stuck_seconds': max(0, self.frame - self.stuck_frame) // FRAMES_PER_SECOND,
                'reloads': self.reloads, 'league_rewards': rewards.status(self.store),
                'legendary_recovery': self.legendary_recovery.state_dict(), 'randomizer': randomizer_status()}

    # The controls from here to ``watch`` may be called from any thread.
    def command(self, name: str, arg=None):
        self.commands.put((name, arg))

    def call(self, function, timeout=30):
        """Run ``function`` on the game thread and return its answer."""
        if threading.current_thread() is self.thread:
            return function()
        if not self.thread.is_alive():
            raise RuntimeError('The emulator is not running')
        done, response = threading.Event(), {}
        self.commands.put(('runtime_call', (function, done, response)))
        if not done.wait(timeout):
            raise TimeoutError('The operation is still pending. Retry the same operation ID.')
        if 'error' in response:
            raise response['error']
        return response.get('result')

    def catalogue(self, query=None, limit=None):
        """The goal catalogue (planning/catalogue.py). Runs on the game thread and changes nothing the run does."""
        if limit is None:
            return self.policy.catalogue(self.snapshot, query)
        return self.policy.catalogue(self.snapshot, query, limit)

    def _queue_loaded(self, metadata):
        """Hand the request queue the clock of the save just loaded."""
        requests = getattr(self.policy, 'requests', None)
        if requests is not None:
            requests.loaded(((metadata or {}).get('play_clock') or {}).get('frames'))

    def _queue_events(self):
        """The journal entries of the requests that ended since the last call."""
        requests = getattr(self.policy, 'requests', None)
        return [Event(**row) for row in requests.take_events()] if requests is not None else []

    def _headroom(self, snapshot) -> int:
        """The free storage space a PC value weighs a release against."""

    def _identity(self, mon):
        """The key a release request names a boxed Pokémon by."""

    def pc_values(self):
        """({(box, position): PC value}, what the page says while nothing may go or '')."""
        from ..pcvalue import annotate, deadlocked, full_text

        def view():
            snapshot = self.snapshot
            if snapshot is None or not hasattr(self.policy, 'pc_rated'):
                return {}, ''
            rated = self.policy.pc_rated(snapshot)
            full = deadlocked(rated, self._headroom(snapshot))
            return annotate(rated, snapshot.active_box), full_text(self, snapshot) if full else ''
        return self.call(view, timeout=5)

    def _request_slots(self, snapshot, key):
        """The (box, position) of each held Pokémon a release request's key names, None for a party copy."""

    def request_release(self, box, position, key, confirm=''):
        """Store the owner's Release for the boxed Pokémon at (box, position), or raise ValueError. It is
        saved under the full trade key, which names that one copy, so a release never takes its twin."""
        from ..pcvalue import pc_request
        from ..trade.preferences import base

        def request():
            snapshot = self.snapshot
            if snapshot is None or not hasattr(self.policy, 'pc_rated'):
                raise ValueError('Wait for the adventure to be ready before releasing.')
            value = pc_request(self.policy.pc_rated(snapshot), (box, position), base(key), self._identity,
                               self._request_slots(snapshot, key), confirm)
            self.store.set_release_request(key, value)
            return value
        return self.call(request)

    def press(self, button: str):
        if button in BUTTONS:
            self.command('press', button)

    def control(self, name, timeout=4, gate=None):
        """Run take_control, resume or pause now. Returns why the game held it back, or None.
        `gate` is asked on the game thread first: None runs it, '' counts it as done already."""
        def apply():
            reason = self.held_back(name)
            if reason is None and gate is not None:
                reason = gate()
            if reason is None:
                self._handle_command(name, None)
            return reason or None
        return self.call(apply, timeout)

    def watch(self):
        """Note that something wants frames. Viewers call this as they poll or stream."""
        self._watch_until = time.monotonic() + WATCH_GRACE

    def audio_packet(self, after):
        state = 'paused' if self.paused and not self.manual_mode else 'playing'
        sequence, pcm, measured, dropped = self.audio.read(after, state)
        # The worker catches up in bursts after a stall, so the measured pace jumps around the setting.
        # Unlimited speed has no setting to report, so it keeps the measurement.
        speed = 1 if self.manual_mode else self.speed
        return state, sequence, pcm, speed if speed > 0 else measured, dropped

    def _sync_audio(self, enabled):
        if enabled == self._audio_enabled:
            return
        # The sound hardware keeps running while muted. Only PCM sampling follows listeners, so a browser
        # reconnect cannot restore stale channels.
        self._audio_enabled = enabled
        self.audio.clear()

    def _tick(self, n: int):
        while n > 0 and not self.stopping:
            listening = self.audio.active()
            # Above the audio limit the page mutes. A speed of 0 is unlimited, which counts as above it.
            speed = 1 if self.manual_mode else self.speed
            audible = listening and 0 < speed <= audio.MAX_SPEED
            self._sync_audio(audible)
            k = min(1 if audible else CHUNK, n)
            observing = (self.frame + k) // SNAPSHOT_EVERY != self.frame // SNAPSHOT_EVERY
            publishing = self._due_to_publish(time.monotonic())
            # The policy reads the tilemap, not the picture. Observation frames are rendered for the journal.
            self.pb.tick(k, render=observing or publishing or bool(self._retakes), sound=audible)
            if audible:
                self.audio.publish(self.pb.sound.raw_buffer[:self.pb.sound.raw_buffer_head])
            elif listening:
                # Count the silent frames, so the page still sees the pace and says why the sound is off.
                self.audio.publish(b'', k)
            self.frame += k
            self.executed_frames += k
            self.play_clock.advance(k)
            if self.manual_mode and getattr(self, 'supervisor', None) is not None:
                self.supervisor.stood_aside(k)
            n -= k
            if publishing:
                self._last_publish = time.monotonic()
                self._publish_frame()
            self._retake_shots()
            if observing:
                self._observe()
            self._pace(k)
            self.last_activity = time.monotonic()

    def _due_to_publish(self, now: float) -> bool:
        if now >= self._watch_until:
            return False
        # A tick step is about one stream interval at 1x speed. Without slack, rounding drops every other frame.
        return now - self._last_publish >= 0.8 / max(1, config.STREAM_FPS)

    def _pace(self, k: int):
        speed = 1 if self.manual_mode else self.speed
        if speed <= 0:
            return
        self._target = getattr(self, '_target', time.perf_counter()) + k / 60.0 / speed
        now = time.perf_counter()
        if self._target - now > 1.0 or now - self._target > 1.0:
            self._target = now
        elif self._target > now:
            time.sleep(self._target - now)

    def _frame_png(self) -> bytes:
        raise NotImplementedError

    def _publish_frame(self):
        png = self._frame_png()
        with self.frame_cond:
            self.frame_image = png
            self.frame_seq += 1
            self.frame_cond.notify_all()

    def _before_save(self):
        """Get the emulator ready for its save state to be taken."""

    def _state_bytes(self) -> bytes:
        self._before_save()
        buf = io.BytesIO()
        self.pb.save_state(buf)
        return buf.getvalue()

    def _manifest_fields(self) -> dict:
        """The fields this generation's checkpoint manifest adds."""
        return {}

    def _manifest(self):
        return checkpoint_manifest(self.policy, rom_sha1=self.rom_sha1, rom_sha256=getattr(self.pb, 'rom_sha256', None),
                                   frame=self.frame, play_clock=self.play_clock, store=self.store,
                                   legendary_recovery=self.legendary_recovery,
                                   **self._manifest_fields())

    def _write_autosave(self):
        """Each generation's ``_autosave`` decides first whether this moment may be saved."""
        # The state comes before the manifest, since Gen II's _before_save rebases the clock its manifest reads.
        state, manifest = self._state_bytes(), self._manifest()
        path = self.store.write_checkpoint(state, manifest)
        tracer = getattr(self, 'tracer', None)
        if tracer is not None:
            tracer.begin(path.stem, state, manifest, kept=path, queue=trace.queue_state(self.policy))
        capture.keep_before(self, path, self.snapshot)
        self.store.prune_autosaves(config.KEEP_AUTOSAVES)
        capture.prune_trace(self)
        self.store.prune_events(config.EVENT_RETENTION_DAYS)
        self.store.prune_attachments(config.EVENT_ATTACHMENT_KEEP)
        self.store.prune_milestone_saves(config.EVENT_MILESTONE_SAVE_KEEP)
        self.store.prune_milestone_shots(config.EVENT_MILESTONE_SHOT_KEEP)
        self.store.prune_reward_results()
        # Until the first trade or reward the page offers a rewind to any milestone, back to the first.
        if any(self.store.read(key) for key, _ in BARRIERS):
            with self.store.transaction() as db:
                tracking.trim_activity_receipts(db)
        return path

    def _checkpoint_before(self, name: str):
        """Keep the game as it is now under `name`. Returns why it could not, or None."""
        try:
            # A named checkpoint, not an autosave: as the newest autosave it would undo the rewind on the next start.
            self.store.write_checkpoint(self._state_bytes(), self._manifest(), name)
        except Exception:
            log.exception('cannot keep the save from before %s', name)
            return NOT_KEPT[name]
        return None

    def replace_game(self, name, arg=None, before=None, since=None):
        """Rewind to the checkpoint `arg` ('load_state') or start a new game ('restart'). Returns why the game
        did not, or None. Nothing is replaced without a copy of the game kept first. `before` runs between the
        two. `since` is the count of replacements the asker saw: when another ran after that, this one does
        not, since its copy would write over the undo save of the one that ran."""
        if reason := self.held_back(name):
            return reason
        if since is not None and since != self.replacements:
            return 'Another restart or rewind ran first, so this one did not run.'
        if name == 'restart':
            log.warning('restarting run from power-on')
            # The restart removes every autosave, so the game from before it stays as a named checkpoint.
            if reason := self._checkpoint_before(BEFORE_RESTART_CHECKPOINT):
                return reason
            if before:
                before()
            self._flush_before_restart()
            restart(self, self.generation, self._new_game(), self._start_new_game)
            for kept in (getattr(self.policy, 'requests', None), getattr(self.policy, 'jobs', None)):
                getattr(kept, 'new_game', lambda: None)()
            self.replacements += 1
            return None
        path = self.store.state_path(arg)
        if not path:
            return 'Save state does not exist'
        # Undoing a rewind loads before-load itself, so it is held while the checkpoint replaces it.
        with self.store.held(path, BEFORE_LOAD_CHECKPOINT) as source:
            if reason := self._checkpoint_before(BEFORE_LOAD_CHECKPOINT):
                return reason
            if before:
                before()
            try:
                with trace.reason(self, 'rewind'):
                    self._load_state_file(source)
            except (ValueError, OSError, EOFError) as error:
                # A refused rewind (a barrier, another cartridge, a damaged file) never ends the adventure.
                log.warning('Rewind to %s refused: %s', path.name, error)
                return LOAD_REFUSED
            log.info('loaded %s', path.name)
            self.replacements += 1
        return None

    def _behind_barrier(self, metadata):
        """Whether loading a checkpoint would undo the latest completed trade or custom reward."""
        for key, field in BARRIERS:
            barrier = self.store.get(key)
            if barrier and (metadata or {}).get(field) != barrier:
                return True
        return False

    def _reload_saves(self, since_frame, league, why):
        """``(all_saves, saves, target, entry)``: every autosave, the ones after the latest trade and reward
        barriers, the save to try first, and the League entry save when the attempt restarts from it, else None."""
        paths = self.store.autosaves()
        readable = [(path, metadata) for path in paths
                    if (metadata := readable_metadata(self, path)) is not DAMAGED]
        # With no save to go back to, a power cycle would start a new game on blank battery RAM. So after a
        # completed trade or reward a damaged save still counts, and the run keeps playing.
        all_saves = [path for path, _ in readable]
        if len(all_saves) < len(paths) and any(self.store.get(key) for key, _ in BARRIERS):
            all_saves = list(paths)
        kept = [(path, metadata) for path, metadata in readable if not self._behind_barrier(metadata)]
        saves = [path for path, _ in kept]
        target = reload_target(kept, since_frame)
        # A save part way through the League keeps the PP already spent and can already be lost.
        entry = EmulatorBase._league_entry(self) if league else None
        if entry is not None:
            log.warning('%s inside the League, restarting the attempt', why)
            target, saves = entry, [entry] + saves
        return all_saves, saves, target, entry

    def _league_entry(self):
        """The League entry save when a restart can go to it, else None."""
        entry = self.store.state_path(LEAGUE_CHECKPOINT)
        read = readable_metadata(self, entry) if entry else DAMAGED
        return entry if read is not DAMAGED and not self._behind_barrier(read) else None

    def _event(self, event, snapshot):
        """Journal one event: the generation takes its screenshot and passes it to ``_journal``."""

    def _note_achievement(self, event, eid):
        """Keep the entry as the latest achievement when this generation counts its kind as one."""

    def _journal(self, event, snapshot, shot, state=None, push=True) -> int:
        """Write one journal entry and push it. Returns the entry's id."""
        # Rewinding needs the cartridge identity and the Gen II clock lock in the save's manifest.
        eid = self.store.add_event(event, snapshot, shot, state, self._manifest() if state else None)
        self._note_achievement(event, eid)
        if push:
            self._push(eid, event, shot)
        return eid

    def _event_state(self, event):
        """The save an entry keeps for a rewind, or None."""

    def _journal_pictured(self, events, snapshot):
        """Journal ``events`` with the screen as it is. An entry that fades in, or whose screen shows nothing, gets its
        picture and its push later. Returns the ids."""
        image = self._image()
        blank, png, ids = blank_frame(image), self._shot_png(image), []
        for event in events:
            shown = self._evolution_shot() if event.type == 'evolve' else None
            later = shown is None and (blank or event.type in FADES_IN)
            shot = shown or (None if event.type in FADES_IN else png)
            eid = self._journal(event, snapshot, shot, self._event_state(event), push=not later)
            if later:
                self._picture_later(eid, event, snapshot.map if event.type in FADES_IN else None)
            ids.append(eid)
        return ids

    def _hold_evolution(self, text):
        """Keep the screen that names the new Pokémon. The party changes only after it, when the screen is gone."""
        if 'evolved' in text and not blank_frame(self._image()):
            self._evolution = self.frame, self._shot_png(self._image())

    def _evolution_shot(self):
        (since, png), self._evolution = self._evolution, NO_EVOLUTION
        return png if 0 <= self.frame - since <= EVOLUTION_FRAMES else None

    def _picture_shows(self, event):
        """Whether the screen shows what ``event`` is about, once its fade is over."""
        return True

    def _picture_later(self, eid, event, place=None):
        until = self._retake_until if self._retakes else 0
        self._retakes = (*self._retakes, (eid, event, place, self.frame))
        wait = HALL_FRAMES if event.type == 'champion' else RETAKE_FRAMES
        self._retake_until, self._palette = max(until, self.frame + wait), None

    def _picture_ready(self, place, since):
        """Whether the screen shows ``place`` after its fade. The cartridge is only read."""
        if place != self._loaded_map():
            return False
        # Yellow's screen follows the register a frame later, so it must hold for two looks.
        before, self._palette = self._palette, self.pb.memory[FADE_PALETTE]
        age = self.frame - since
        return age >= FADED_FRAMES or age >= OLD_PLACE_FRAMES and before == self._palette == FULL_PALETTE

    def _retake_shots(self):
        if not self._retakes:
            return
        blank = blank_frame(self._image())
        self._retakes = tuple(row for row in self._retakes if not self._retaken(blank, *row))

    def _retaken(self, blank, eid, event, place, since):
        """Whether the entry waits no more. One whose place is left before its fade ended stays without a picture."""
        ready = not blank and (place is None or self._picture_ready(place, since)) and self._picture_shows(event)
        if not ready and self.frame < self._retake_until and (place is None or place == self._loaded_map()):
            return False
        png = self._shot_png() if ready or place is None else None
        if ready:
            try:
                self.store.replace_shot(eid, png)
            except OSError:
                log.exception("cannot retake the screenshot for event #%d", eid)
        self._push(eid, event, png)
        return True

    def _push(self, eid, event, shot):
        if event.notable and self.ntfy and self.ntfy.wants(event):
            self.ntfy.send(event.title, event.body, tags=event.tags if self.PUSH_TAGS else '', priority=event.priority,
                           image=shot, click=f'{config.PUBLIC_URL}/events/{eid}', event_type=event.type)

    def _shiny_reason(self, snapshot):
        """Why the wild shiny in this battle cannot be caught, or None when it can."""

    def _species_name(self, species):
        """None when the game data has no name."""

    def _catches(self):
        """How many catches the capture hook has seen, or None when this run has no capture hook."""
        return None

    def _runs(self):
        """How many runs the policy has chosen, or None when it does not count them."""
        return getattr(getattr(self, 'policy', None), 'runs', None)

    def _balls(self, snapshot):
        """The bag's balls as (balls other than the Master Ball, Master Balls)."""
        return 0, 0

    def _foe_leaves(self, snapshot):
        """Whether the wild foe often flees or knows a move that ends a wild battle."""
        return False

    def _foe_replaced(self):
        """Whether the cartridge is about to put another wild Pokémon in this one's place."""
        return False

    def _foe_hp(self, snapshot):
        return getattr(snapshot, 'enemy_hp', None)

    def _shiny_watched(self, snapshot):
        """Whether this battle's type can end with the shiny leaving on its own."""
        return getattr(snapshot, 'battle_type', None) in (0, BATTLE_TYPE_SAFARI)

    def _report_missed_shiny(self, snapshot):
        """Say once per battle why a wild shiny was not caught. The battle id is the frame it was first seen.

        A watch that did not see its battle begin writes no row: a worker restart inside a caught shiny's
        closing text starts the watch after the catch, when the bag may already be empty.
        """
        since = getattr(self, '_battle_from', None)
        if not snapshot.in_battle:
            self._battle_from = snapshot.frame
        elif since is not None and snapshot.frame < since:
            # A reload went back past the last decision out of battle.
            self._battle_from = None
        watch = getattr(self, '_shiny_watch', None)
        if not snapshot.enemy_shiny or snapshot.in_battle != 1 or self._foe_replaced():
            reported = getattr(self, '_shiny_reported', False)
            self._shiny_reported, self._shiny_watch = False, None
            if watch is not None and not reported:
                self._report_left_shiny(snapshot, watch)
            self._settle_left_shiny(snapshot)
            return False
        self._settle_left_shiny(snapshot)
        if watch is None:
            watch = self._shiny_watch = {
                'battle': snapshot.frame, 'species': snapshot.enemy_species, 'catches': self._catches(),
                'runs': self._runs(), 'balls': self._balls(snapshot), 'checked': self._shiny_watched(snapshot),
                'leaves': False, 'stood': False, 'ended': False, 'began': getattr(self, '_battle_from', None) is not None}
        self._look_at_shiny(snapshot, watch)
        why = self._shiny_reason(snapshot)
        caught = watch['catches'] is not None and self._catches() != watch['catches']
        if not why or caught or getattr(self, '_shiny_reported', False) or not watch['began']:
            return bool(why)
        self._shiny_reported = True
        met_with = sum(watch['balls'])
        if why == 'no balls' and met_with:
            # The bag was not empty when the shiny was met, so this battle threw every ball.
            why = 'the only ball thrown' if met_with == 1 else f'all {met_with} balls thrown'
        self._write_shiny_miss(snapshot, watch, why, f'It could not be caught: {why}. The adventure ran from it.')
        return True

    def _look_at_shiny(self, snapshot, watch):
        """Note in ``watch`` whether the shiny can leave and whether a knockout ended its battle."""
        hp = self._foe_hp(snapshot)
        watch['leaves'] = watch['leaves'] or self._foe_leaves(snapshot)
        # The first look can come before the cartridge has loaded the foe's HP.
        watch['stood'] = watch['stood'] or bool(hp)
        watch['ended'] = (watch['ended'] or hp is None or hp == 0 and watch['stood']
                          or getattr(snapshot, 'all_fainted', False))

    def _report_left_shiny(self, snapshot, watch):
        """Hold the row for a shiny that left the battle on its own, when nothing else ended it."""
        if not watch['began'] or not watch['checked'] or watch['catches'] is None or self._catches() != watch['catches']:
            return
        if watch['runs'] is None or self._runs() != watch['runs'] or watch['ended'] or snapshot.frame < watch['battle']:
            return
        self._shiny_left = {'watch': watch, 'place': self._place(snapshot), 'out': False}

    def _settle_left_shiny(self, snapshot):
        """Write or drop the held row for a shiny that left, once a blackout and a late catch are ruled out.

        Gen II clears the battle mode before the party's HP show a blackout. A blackout keeps the player in
        place under text that waits for a button, so the player standing somewhere else rules one out.
        A Gen I ball sets wCapturedMonSpecies, which ends the wild shiny read, before the caught text, and the
        capture hook counts the catch only after that text."""
        held = getattr(self, '_shiny_left', None)
        if held is None:
            return
        watch = held['watch']
        if getattr(snapshot, 'all_fainted', False) or snapshot.frame < watch['battle']:
            self._shiny_left = None
            return
        if snapshot.in_battle:
            if not held['out']:
                return
        elif self._place(snapshot) == held['place']:
            held['out'] = True
            return
        self._shiny_left = None
        if self._catches() != watch['catches']:
            return
        if watch['leaves']:
            why = 'it can leave a battle on its own'
            sentence = ('The battle ended with no catch, no knockout of the foe and no run by the player, and it '
                        'often flees or knows a move that ends the battle.')
        else:
            why = 'the battle ended with no catch, no knockout and no run'
            sentence = 'The battle ended with no catch, no knockout of the foe and no run by the player.'
        self._write_shiny_miss(snapshot, watch, why, sentence)

    @staticmethod
    def _place(snapshot):
        return getattr(snapshot, 'map', None), getattr(snapshot, 'x', None), getattr(snapshot, 'y', None)

    def _write_shiny_miss(self, snapshot, watch, why, sentence):
        species = self._species_name(watch['species']) or 'Pokémon'
        balls, master = watch['balls']
        bag = (f'{balls} ball{"" if balls == 1 else "s"} and {master} Master Ball{"" if master == 1 else "s"}')
        self._event(Event('shiny_missed', f'Shiny {species} could not be caught: {why}',
                          f'A shiny {species} appeared. {sentence} Bag when met: {bag}. Battle id {watch["battle"]}.',
                          priority=LOW, tags='star'), snapshot)

    def _check_stall(self, now=None):
        """Report a run that is healthy and moving but has achieved nothing for hours of game time."""
        snapshot, supervisor = self.snapshot, getattr(self, 'supervisor', None)
        # One actor per pass: after the supervisor's try, the capture and the in-place reload wait for the next.
        retried = supervisor is not None and supervisor.retried
        if retried:
            supervisor.retried = False
        if snapshot is None or not snapshot.valid or not snapshot.started:
            return
        now = time.time() if now is None else now
        stall, frames = getattr(self, 'stall', None), self.play_clock.frames
        quiet = stall.check(frames, now) if stall else None
        # ``due`` is true once for each quiet stretch. Each later try is due one stall limit after the last.
        due = stall and not retried and stall.capture_due(frames)
        later = stall and not retried and not due and stall.try_due(frames)
        if due:
            # Kept as soon as game time says it is a stall. The alert waits for real time as well.
            capture.keep(self, 'quiet', f'no progress for {stall.game_minutes(frames)} game minutes', now)
        if quiet is not None:
            details = self.policy.details() if hasattr(self.policy, 'details') else {}
            objective = details.get('objective') or {}
            objective = objective.get('title') or objective.get('label') or 'no objective'
            hours = quiet[0] / 60
            log.warning('no progress for %.1f game hours at %s: %s', hours, snapshot.map_name, objective)
            self._event(Event('stall', f'Stuck? {hours:.0f} game hours without progress',
                              f'Objective: {objective}. On {snapshot.map_name} after {quiet[1]} real minutes '
                              f'and {details.get("recoveries", 0)} recoveries.{self.STALL_NOTE}',
                              priority=HIGH, tags='warning'), snapshot)
        if due:
            self._reload_in_place()
        elif later == stalls.BEFORE_STALL:
            self._load_before_stall()
        elif later == stalls.HOLD:
            self._hold_stall(stall.game_minutes(frames), snapshot)

    def _load_before_stall(self):
        """Load the save kept from before the stall. It is the first autosave of the quiet stretch, so the load
        takes no progress back. A save from before the stretch, behind a trade or a reward, or taken inside a
        menu is never loaded, nor anything while a trade holds the game."""
        path = None if self.store.get('trade_hold') else capture.before(self.store)
        metadata = readable_metadata(self, path) if path is not None else None
        played = (metadata.get('play_clock') or {}).get('frames') if isinstance(metadata, dict) else None
        if (not isinstance(played, int) or played < self.stall.frame or self._behind_barrier(metadata)
                or not settled(metadata)):
            log.warning('the reload in place left the game stalled, and no save from before the stall can load')
            return
        try:
            with trace.reason(self, 'reload'):
                self._load_state_file(path)
        except (ValueError, OSError, EOFError) as error:
            log.warning('cannot load the save from before the stall: %s', error)
            return
        invariants.note_climb(self, invariants.BATTLE_RELOAD)
        log.warning('the reload in place left the game stalled, so it loaded the save from before the stall')

    def _hold_stall(self, minutes, snapshot):
        """Stop trying and ask the owner for help once. The run plays on, shown as stalled until progress."""
        invariants.note_climb(self, invariants.HOLD)
        log.error('no progress for %.1f game hours after two reloads, asking for help', minutes / 60)
        self._event(Event('stall', 'Stuck: reloads did not help',
                          f'No progress for {minutes // 60} game hours on {snapshot.map_name}. A reload in place and '
                          f'a load of the save from before the stall both left the run where it was. It keeps '
                          f'playing and needs a hand.', priority=HIGH, tags='warning'), snapshot)

    def _reload_in_place(self):
        """Save the stalled game as it stands and load that save back. A load runs the repairs, and
        clears the policy's plans and menus, that playing on never does. It takes nothing back."""
        # A save of the stalled game is never the one kept from before the stall.
        self.stall.fresh = False
        path = self._autosave()
        if path is None:
            log.warning('the stalled game cannot be saved now, so it is not reloaded in place')
            return
        try:
            with trace.reason(self, 'reload'):
                self._load_state_file(path)
        except (ValueError, OSError, EOFError) as error:
            log.warning('cannot reload the stalled game in place: %s', error)
            return
        # Only a reload that loaded climbs. An unsaveable game is never tried again in the stretch.
        invariants.note_climb(self, invariants.RELOAD_IN_PLACE)
        log.warning('reloaded the stalled game in place from %s', path.name)

    def held_back(self, name):
        """Why the game drops this command now, or None when it runs it."""
        return None

    def _side_command(self, name, arg) -> bool:
        """Run a command only this generation has. True when it was one."""
        return False

    def _take_control(self, name):
        """Hand the game to a person: what the policy drops before manual presses."""

    def _resume(self):
        """Give the game back to the policy."""

    def _flush_before_restart(self):
        """Write what the trackers hold before a restart empties them."""

    def _handle_command(self, name, arg) -> bool:
        """Run one queued command. False stops the run loop. A command can leave a fatal error without raising,
        since a restart run for the page hands its error back to the page."""
        return self._run_command(name, arg) and not getattr(self, 'fatal_error', None)

    def _run_command(self, name, arg) -> bool:
        if name == 'runtime_call':
            function, done, response = arg
            try:
                response['result'] = function()
            except Exception as error:
                response['error'] = error
            finally:
                done.set()
            return True
        if self._side_command(name, arg) or self.held_back(name):
            return True
        if name == 'stop':
            return False
        if name == 'pause':
            self.paused = True
            self.manual_mode = False
        elif name in ('take_control', 'press'):
            if name == 'take_control':
                # A new holder of the control lease never inherits presses someone else queued.
                while not self.manual.empty():
                    self.manual.get_nowait()
            self._take_control(name)
            self.manual_mode = True
            self.paused = True
            if name == 'press' and arg in BUTTONS:
                try:
                    self.manual.put_nowait(Action(arg, *MANUAL_PRESS))
                except queue.Full:
                    pass
        elif name == 'resume':
            self.paused = False
            self.manual_mode = False
            self._resume()
        elif name == 'speed':
            self.speed = max(0.0, min(float(arg), MAX_SPEED))
        elif name == 'save':
            self._autosave()
        elif name in ('load_state', 'restart'):
            if reason := self.replace_game(name, arg):
                log.warning('%s did not run: %s', name, reason)
        return True

    def _game_loop(self) -> GameLoop:
        raise NotImplementedError

    def _next_action(self, loop) -> bool:
        """Queue the next action, asking the policy when nobody else has one. False when there is none to play."""
        raise NotImplementedError

    def _play(self, loop):
        loop.act()

    def _run(self):
        # The autosave counts game time, so a replay saves on the same frames at any pace.
        loop = self._game_loop()
        self.consecutive_errors = 0
        tracer = getattr(self, 'tracer', None)
        try:
            while not self.stopping:
                try:
                    if tracer is not None:
                        # A run that has not saved since power-on or a reboot begins a start segment.
                        tracer.ensure(self._manifest, self.policy)
                    if not self._run_commands():
                        break
                    if self._next_action(loop):
                        self._play(loop)
                        self.last_activity = time.monotonic()
                        self.consecutive_errors = 0
                except Exception:
                    if loop_failed(self, log):
                        break
        finally:
            self._last_save()
            if tracer is not None:
                tracer.close()
            self.pb.stop(save=False)
            self.stopping = True

    def _run_commands(self) -> bool:
        """False stops the run loop."""
        while not self.commands.empty():
            name, arg = self.commands.get_nowait()
            trace.note(self, 'command', trace.command(name, arg))
            if not self._handle_command(name, arg):
                return False
        return True

    def _by_hand(self, loop) -> bool:
        """Queue a person's next press, or a frame of waiting for one while they have the game."""
        if not self.manual.empty():
            loop.pending = [self.manual.get_nowait()]
        elif self.manual_mode:
            # One frame at a time, so a press waits at most a frame for the loop to pick it up.
            loop.pending = [Action(None, 0, 1)]
        else:
            return False
        return True

    def _rest(self, seconds):
        """Wait while the game is paused, which counts as healthy."""
        self.last_activity = time.monotonic()
        self.consecutive_errors = 0
        time.sleep(seconds)

    def _last_save(self):
        if getattr(self, 'fatal_error', None):
            return
        try:
            self._autosave()
        except Exception:
            self.fatal_error = 'The final save failed. Check disk space and the logs before relaunching.'
            log.exception('The final save failed')
