"""The one game loop step that the application, headless runs and the tools all play.

A host's own pause, manual input, pacing and frame publishing all go through the ``tick`` it passes in, so a
test and the application play the same frames.
This module loads no game code, so a Gen II worker never reads Gen I game data.
"""
from __future__ import annotations

from .. import config
from .policy import Action, PolicyContext, stack_pointer
from .reload import FRAMES_PER_SECOND, Cadence

GUARD_FRAMES = 60
# The wait of a policy that has nothing to do.
IDLE_FRAMES = 12
# The frames each generation waits after a press whose action names no gap of its own.
GEN1_WAIT = 2
GEN2_WAIT = 16
# How often a held press with a stop is asked whether to end, in frames.
HOLD_CHECK = 4


def play(pb, action, tick, wait=GEN1_WAIT, ready=None):
    """Press, hold, release and wait out one action. The button comes up even when a tick fails.

    ``ready`` ends the gap at the first frame it is true, the game waiting for a button again. Each check
    follows a frame, so the game sees the release first. A gap with no press that starts while the game
    already waits is waited out, since a shortcut counts its waits and would spend them in a frame each."""
    if action.button:
        pb.button_press(action.button)
    try:
        stop = getattr(action, 'stop', None)
        if stop is None:
            tick(action.hold)
        else:
            held = 0
            while held < action.hold:
                frames = min(HOLD_CHECK, action.hold - held)
                tick(frames)
                held += frames
                if stop(held):
                    break
    finally:
        if action.button:
            pb.button_release(action.button)
    gap = wait if action.gap is None else action.gap
    if ready is None or not action.button and ready():
        tick(gap)
        return
    for _ in range(gap):
        tick(1)
        if ready():
            break


def gen1_options(value):
    """The low three bits are the text delay, and bit 7 turns battle animations off."""
    if config.FAST_TEXT:
        value = (value & ~7) | 1
    return value & ~128 if config.BATTLE_ANIMATIONS else value | 128


def write_gen1_options(pb):
    """Written before every decision, so a menu press that slowed the text never lasts a decision."""
    from ..screen import W_OPTIONS
    pb.memory[W_OPTIONS] = gen1_options(pb.memory[W_OPTIONS])


class Decider:
    """``clock`` gives the PlayClock frames the policy reads. ``options`` writes the options byte before every
    decision, or is None. ``wait`` is the gap after a press of an action that names none."""

    def __init__(self, clock, options=None, wait=GEN1_WAIT):
        self.clock, self.options, self.wait = clock, options, wait

    def ask(self, policy, snapshot, pb):
        if self.options is not None:
            self.options(pb)
        context = PolicyContext(snapshot, self.clock(), pb.memory, stack_pointer(pb))
        return list(policy.step(context)) or [Action(None, 0, IDLE_FRAMES)]


class GameLoop:
    """One host's decisions and the actions they leave to play.

    ``host`` has ``pb``, ``policy`` and ``frame``. The next guard frame is ``host.guard_frame``, which a host
    may reset. A reload moves the frame back, and the guards and the autosave start again from there.
    """

    def __init__(self, host, decider, tick, guards=None, autosave=None, ready=None):
        # Core's check reads both generations' waits, so the import stays here, where a game is played.
        from pokecore.shortcuts.waits import input_wait
        self.host, self.decider, self.tick = host, decider, tick
        self.guards, self.autosave, self.ready = guards, autosave, ready
        self.pending = []
        self.battle = False
        self.input_wait = input_wait
        self.cadence = Cadence(config.AUTOSAVE_SECONDS * FRAMES_PER_SECOND, host.frame)

    def decide(self, snapshot, policy=None):
        pb = self.host.pb
        policy = policy or self.host.policy
        self.battle = bool(getattr(snapshot, 'in_battle', False))
        self.pending = self.decider.ask(policy, snapshot, pb)
        requests = getattr(policy, 'requests', None)
        if requests is not None:
            requests.tick(self.decider.clock(), self.battle or getattr(policy, 'judging_catch', False))
            if requests.resting and not self.battle and snapshot.valid:
                requests.own(policy.bot_job(snapshot).job, policy.bot_pick(), self.decider.clock())
        jobs = getattr(policy, 'jobs', None)
        if jobs is not None:
            jobs.tick(policy, snapshot)
        tracer = getattr(self.host, 'tracer', None)
        if tracer is not None:
            # After the policy chose, so the record names the goal behind the inputs that follow.
            tracer.decide(policy, snapshot)
        return self.pending

    def act(self):
        action = self.pending.pop(0)
        play(self.host.pb, action, self.tick, self.decider.wait, self.waiting if self.battle else None)
        frame = self.host.frame
        if self.autosave and (self.ready is None or self.ready()) and self.cadence.due(frame):
            self.autosave()
        if self.guards:
            due = getattr(self.host, 'guard_frame', 0)
            if frame >= due or frame < due - GUARD_FRAMES:
                self.host.guard_frame = frame + GUARD_FRAMES
                self.guards()
        return action

    def waiting(self):
        """True while the game waits for a button: a text prompt or a menu's input loop."""
        pb = self.host.pb
        sp = stack_pointer(pb)
        return sp is not None and self.input_wait(pb.memory, sp)

    def step(self, snapshot):
        self.decide(snapshot)
        while self.pending:
            self.act()
