"""Record everything that changes a running game, one segment per autosave.

A segment lives in ``states/trace/<autosave name>/``, with its start state as ``<sha256>.state``, a link to
the autosave when it can. A run that has not saved yet begins a ``start-<time>`` segment. A failure to write
one is logged and never stops the game. ``pokecore.trace.verify`` plays a segment again.

A manager's pin is an input with source ``pin``. What play does to the pin is a ``pin_outcome`` input after the
step that changed it. The header carries the pin in force when the segment began.
"""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import inspect
import json
import logging
import os
import shutil
import time
from collections import deque
from pathlib import Path

try:
    from pokecore import trace as core
except ImportError:
    # A released pokecore older than its trace module.
    core = None

from .. import config, fair_dvs, rewards, seeds
from ..build_info import build_info

log = logging.getLogger(__name__)
FOLDER = 'trace'
SEGMENT = 'segment.jsonl.gz'
# After a segment cannot begin, wait this long before a start segment tries again.
RETRY_SECONDS = 600
# The most segments kept for the save from before a stall, about two and a half game hours at the
# default autosave pace. A stall is noticed after two.
HELD_SEGMENTS = 30
RECENT_DECISIONS = 8


_TAKES_PIPELINE = {}


def _takes_pipeline(recorder):
    """Whether ``recorder.decide`` takes ``pipeline``, which an older pokecore's does not."""
    kind = type(recorder)
    if kind not in _TAKES_PIPELINE:
        try:
            _TAKES_PIPELINE[kind] = 'pipeline' in inspect.signature(recorder.decide).parameters
        except (TypeError, ValueError):
            _TAKES_PIPELINE[kind] = False
    return _TAKES_PIPELINE[kind]


def stamp(name):
    """The time in a segment's or autosave's name, so old segments sort before new ones."""
    tail = str(name).rsplit('-', 1)[-1]
    return int(tail) if tail.isdecimal() else 0


def segments(folder):
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted((path for path in folder.iterdir() if path.is_dir()), key=lambda path: (stamp(path.name), path.name))


def held_segment(folder, save):
    """The oldest segment under ``folder`` that starts from the save state at ``save``, or None. A segment names
    its start by the unpacked bytes, so a gzipped save is unpacked first."""
    if save is None:
        return None
    try:
        raw = Path(save).read_bytes()
        sha = hashlib.sha256(gzip.decompress(raw) if raw[:2] == b'\x1f\x8b' else raw).hexdigest()
    except (OSError, EOFError, gzip.BadGzipFile):
        return None
    return next((segment for segment in segments(folder) if (segment / f'{sha}.state').exists()), None)


def digest(value):
    """The SHA-256 of a value's JSON, so a header names a seed without holding it."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def seed_digests(store):
    adventure = config.SEED if config.SEED is not None else store.get(seeds.KEY)
    found = {'adventure': adventure, 'fair_dvs': store.get(fair_dvs.KEY), 'league_ledger': store.get(rewards.KEY)}
    return {name: None if value is None else digest(value) for name, value in found.items()}


def _plain(value, depth=0):
    """A JSON-safe copy of a command argument, with anything else named by its type."""
    if value is None or isinstance(value, (bool, int, float, str, bytes)):
        return value
    if depth < 4 and isinstance(value, (list, tuple)):
        return [_plain(item, depth + 1) for item in value]
    if depth < 4 and isinstance(value, dict):
        return {str(key): _plain(item, depth + 1) for key, item in value.items()}
    return type(value).__qualname__


_NO_PIN = object()


def pin_state(policy):
    held = getattr(policy, 'pin', None)
    return None if held is None else held.to_dict()


def pin_script(trace):
    """The pins a segment's run was given: a list of ``(policy steps logged before it, pin)``. The pin the
    segment began with comes first as a dict, and each manager's set or clear follows as a key or None.
    Outcomes are left out, since play makes them again."""
    script = [] if trace.header.get('pin') is None else [(0, trace.header['pin'])]
    steps = 0
    for record in trace.records:
        if record['kind'] == 'decide':
            steps += 1
        elif record['kind'] == 'input' and record.get('source') == 'pin':
            script.append((steps, (record.get('payload') or {}).get('key')))
    return script


class HeadlessPins:
    """A headless run's pins, set as a manager sets them in the application. The run passes a ``pin_script`` to
    ``take_pins`` once its checkpoint is loaded and calls ``feed_pins`` before each step."""

    _pin_steps = 0
    _pins = ()

    def take_pins(self, pins):
        self._pins, self._pin_steps = list(pins or ()), 0
        while self._pins and self._pins[0][0] == 0 and isinstance(self._pins[0][1], dict):
            self.restore_pin(self._pins.pop(0)[1])

    def feed_pins(self, snapshot):
        while self._pins and self._pins[0][0] <= self._pin_steps:
            pin = self._pins.pop(0)[1]
            if isinstance(pin, dict):
                self.restore_pin(pin)
            elif pin is None:
                self.unpin_goal()
            else:
                # A key the policy refused when it was logged is refused again here.
                with contextlib.suppress(ValueError):
                    self.pin_goal(pin, snapshot)
        self._pin_steps += 1

    def pin_goal(self, key, snapshot):
        """A ValueError says why the policy cannot take ``key``."""
        note(self, 'pin', {'key': key})
        return self.policy.pin_goal(snapshot, key)

    def unpin_goal(self):
        note(self, 'pin', {'key': None})
        self.policy.unpin_goal()

    def restore_pin(self, data):
        from ..planning.pin import Pin
        self.policy.restore_pin(Pin.from_dict(data))


def command(name, arg):
    if name == 'runtime_call' and isinstance(arg, tuple) and arg:
        # The rest of the tuple is the caller's reply slot. A call with inputs of its own logs them.
        return {'command': name, 'call': getattr(arg[0], '__qualname__', type(arg[0]).__qualname__)}
    if name in ('trade', 'trade_preference') and isinstance(arg, tuple):
        return {'command': name, 'args': _plain(arg[:2])}
    return {'command': name, 'arg': _plain(arg)}


class _Segment(object if core is None else core.Segment):
    """A segment that stops writing after a disk error instead of stopping the game."""

    broken = False

    def _guard(self, action, *args):
        if self.broken:
            return None
        try:
            return action(*args)
        except OSError:
            self.broken = True
            log.exception('cannot write the trace segment %s, so it stops here', self.path.parent.name)
            with contextlib.suppress(OSError):
                super().close()
            return None

    def record(self, record, text=None):
        self._guard(super().record, record, text)

    def keep_state(self, data):
        return self._guard(super().keep_state, data) or core.digest(data)

    def flush(self):
        self._guard(super().flush)

    def close(self):
        try:
            super().close()
        except OSError:
            self._file = None
            log.exception('cannot close the trace segment %s', self.path.parent.name)


class Tracer:
    """Keeps one recorder on the game's emulator and begins its segments in ``folder``.

    ``seeds`` is the header's seed digests, or a function that reads them as each segment begins.
    """

    def __init__(self, folder, generation, seeds=None):
        self.folder = Path(folder)
        self.generation = generation
        self.seeds = seeds or {}
        self.recorder = None
        self.name = None
        self._previous = None
        self._failed = None
        # The pin as the segment last logged it, so a step that changes it logs the outcome once.
        self._pin = None
        # (goal key, map, x, y) of the last few decisions, newest last, kept with or without a segment.
        self.recent = deque(maxlen=RECENT_DECISIONS)

    def attach(self, pb):
        """Follow a new emulator. Attach before anything registers a hook, so every hook is known."""
        if self.recorder is not None:
            self._previous = self.recorder.head or self._previous
            self.recorder.detach()
        self.recorder = core.Recorder(pb)
        self.name = None

    @property
    def recording(self):
        return self.recorder is not None and self.recorder.sink is not None

    def begin(self, name, state, manifest, kept=None, pin=None):
        """Begin a segment from ``state``. Returns whether it began. ``kept`` is a file holding those bytes, linked
        in as the start state with the manifest beside it instead of a second copy. The header carries
        ``manifest`` only without such a file, and ``pin`` since no save keeps it."""
        recorder = self.recorder
        if recorder is None:
            return False
        folder = self.folder / name
        previous = recorder.head or self._previous
        try:
            folder.mkdir(parents=True, exist_ok=True)
            sha = core.digest(state)
            start = folder / f'{sha}.state'
            linked = start.exists()
            if not linked and kept is not None:
                with contextlib.suppress(OSError):
                    if Path(kept).stat().st_size == len(state):
                        os.link(kept, start)
                        linked = True
                        os.link(Path(kept).with_suffix('.json'), start.with_suffix('.json'))
            found = self.seeds() if callable(self.seeds) else self.seeds
            held = {} if pin is None else {'pin': pin}
            if not start.with_suffix('.json').exists():
                held['manifest'] = manifest
            recorder.begin(_Segment(folder / SEGMENT, keep_start=not linked), state, previous_head=previous,
                           generation=self.generation, build=build_info(), seeds=found, **held)
        except Exception:
            # A begin that fails part way must not leave records going to a half-made segment.
            recorder.close()
            self._failed = time.monotonic()
            log.exception('cannot begin the trace segment %s', name)
            return False
        self.name, self._failed, self._pin = name, None, pin
        return True

    def ensure(self, manifest, policy=None):
        """Begin a start segment when none is open, as after power-on or a reboot. ``manifest`` is a function that
        builds the header's manifest."""
        if self.recording or self.recorder is None:
            return False
        if self._failed is not None and time.monotonic() - self._failed < RETRY_SECONDS:
            return False
        return self.begin(f'start-{time.time_ns()}', self.recorder.emulator.save(), manifest(),
                          pin=pin_state(policy))

    def decide(self, policy, snapshot):
        """Log one policy step before the inputs it chose."""
        goal = getattr(policy, 'goal', None)
        key = None if goal is None else getattr(goal, 'key', None)
        if goal is not None and not isinstance(key, str):
            key = type(goal).__name__
        where = getattr(snapshot, 'map', None), getattr(snapshot, 'x', None), getattr(snapshot, 'y', None)
        self.recent.append((key, *where))
        if not self.recording:
            return
        pipeline = getattr(policy, 'pipeline_pick', None)
        if pipeline is not None and _takes_pipeline(self.recorder):
            self.recorder.decide(key, *where, pipeline=pipeline)
        else:
            self.recorder.decide(key, *where)
        # A policy with no pin, as a battle's, leaves the pin as it was.
        if getattr(policy, 'pin', _NO_PIN) is not _NO_PIN:
            state = pin_state(policy)
            if state != self._pin:
                self._pin = state
                self.recorder.input('pin_outcome', state)

    def input(self, source, payload=None):
        if self.recording:
            self.recorder.input(source, payload)
            if source == 'pin':
                # On disk before the policy reads the pin, so a crash between the two cannot lose it.
                flush = getattr(self.recorder.sink, 'flush', None)
                if flush is not None:
                    flush()

    def reason(self, why):
        """Name the reason loads inside this block are logged with."""
        return self.recorder.reason(why) if self.recorder is not None else contextlib.nullcontext()

    def close(self):
        if self.recorder is not None:
            self.recorder.close()

    def prune(self, autosaves, hold=None):
        """Remove segments that began before the oldest of ``autosaves``, never the open one.

        The segments from the save ``hold`` on, kept from before a stall, stay too, up to the newest
        HELD_SEGMENTS, so a stall noticed after its autosaves rotate out still has its trace."""
        if not autosaves:
            return
        oldest = min(stamp(Path(path).stem) for path in autosaves)
        found = segments(self.folder)
        held = held_segment(self.folder, hold)
        if held is not None:
            oldest = min(oldest, max(stamp(held.name), stamp(found[-HELD_SEGMENTS:][0].name)))
        for folder in found:
            if stamp(folder.name) < oldest and folder.name != self.name:
                shutil.rmtree(folder, ignore_errors=True)

    def closed(self, hold=None):
        """The closed segments from the one that starts at the save ``hold`` on, or every closed segment
        when none starts there, at most the newest HELD_SEGMENTS."""
        found = [folder for folder in segments(self.folder) if not (self.recording and folder.name == self.name)]
        held = held_segment(self.folder, hold)
        if held is not None:
            found = [folder for folder in found if stamp(folder.name) >= stamp(held.name)]
        return found[-HELD_SEGMENTS:]


def for_store(store, generation):
    states = getattr(store, 'states', None)
    if not config.TRACE or not isinstance(states, (str, os.PathLike)):
        return None
    if core is None:
        log.warning('the installed pokecore has no trace module, so this adventure keeps no trace')
        return None
    return Tracer(Path(states) / FOLDER, generation, lambda: seed_digests(store))


def for_run(folder, generation, pb, seed):
    """A headless run's tracer, attached to ``pb``. Call it before anything registers a hook on ``pb``."""
    if folder is None:
        return None
    if core is None:
        raise RuntimeError('this run asks for a trace, and the installed pokecore has no trace module')
    tracer = Tracer(folder, generation, {'adventure': digest(seed)})
    tracer.attach(pb)
    return tracer


def reason(host, why):
    tracer = getattr(host, 'tracer', None)
    return tracer.reason(why) if tracer is not None else contextlib.nullcontext()


def note(host, source, payload=None):
    tracer = getattr(host, 'tracer', None)
    if tracer is not None:
        tracer.input(source, payload)
