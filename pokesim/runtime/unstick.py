"""What a stuck run does, the same steps in every game: give the goal up, wait where it is, go back to an
autosave from before the trouble, or power-cycle a game still in its intro.

``Supervisor.climb`` picks the rung.
"""
from __future__ import annotations

import logging
import time

from .. import invariants, progress_events, seeds
from ..events import HIGH, Event
from ..planning.rotation import TURN
from . import capture, same_battle, trace
from .emulator import EmulatorBase
from .reload import FRAMES_PER_SECOND
from .supervision import CANNOT_END, GIVE_UP, HOLD, PARK, battle_key, hold_report
from .supervision import report as stuck_report

log = logging.getLogger(__name__)


class Unstick:
    """One trip up the ladder. ``since`` is the frame the trouble started on."""

    def __init__(self, game, since, why):
        self.game, self.since, self.why = game, since, why
        self.snapshot = getattr(game, 'snapshot', None)
        self.rung = self.target = self.entry = None
        self.every, self.saves = [], []

    # Each generation fills in the methods down to ``loaded``.

    def event(self, event):
        raise NotImplementedError

    def reset(self):
        """Restart the stuck clocks from the current frame."""
        raise NotImplementedError

    def give_up(self):
        """Set the stuck goal aside. False when it cannot be."""
        raise NotImplementedError

    def in_league(self):
        raise NotImplementedError

    def restore(self, paths):
        """Load the first of ``paths`` that loads and return it, or put the game in progress back and return None."""
        raise NotImplementedError

    def booted(self):
        raise NotImplementedError

    def rules(self):
        """The arguments of ``Supervisor.climb`` only this generation gives."""
        return {}

    def begin(self):
        """Anything the generation does before the rung is picked."""

    def league_over(self):
        """Whether the League attempt was given up in place of a restart from its entry save."""
        return False

    def before_load(self):
        """Read what the reload is about to take away."""

    def turn(self):
        """The rotation (planning/rotation.py) while the run works on the turn under way, else None."""

    def loaded(self, at_entry, repeats):
        """Carry over what the reload took away. True when that called the League run off, so the owner is not
        asked for help. ``repeats`` counts the loads of this one save with no durable progress between."""
        return False

    def run(self):
        game = self.game
        self.begin()
        # A reload out of a boss attempt loses it, so the progress it made does not start the ladder again.
        game.supervisor.lost(getattr(game, 'stall', None), getattr(game, 'loop_guard', None))
        self.rung = self.climb()
        invariants.note_climb(game, self.rung.kind)
        if self.rung.kind in (GIVE_UP, PARK):
            return
        if self.rung.kind == HOLD:
            self.hold()
        elif self.choose():
            self.go_back()

    def climb(self):
        game = self.game
        guard = getattr(game, 'loop_guard', None)
        return game.supervisor.climb(
            self.why, self.give_up, in_league=lambda: self.snapshot is not None and self.in_league(),
            looping=lambda: guard.reason if guard else None,
            battle=lambda: battle_key(self.snapshot), entry=lambda: EmulatorBase._league_entry(game) is not None,
            place=lambda: self.snapshot.map_name, played=lambda: game.play_clock.frames,
            target=lambda: getattr(self.reload_saves(False)[2], 'name', None), **self.rules())

    def reload_saves(self, league):
        return EmulatorBase._reload_saves(self.game, self.since, league, self.why)

    def note_lost_boss(self):
        """A boss battle the reload leaves is lost, though not everyone fainted, so the team trains before it
        goes back in. note_boss_loss ignores trainers outside a boss room."""
        note = getattr(getattr(self.game, 'policy', None), 'note_boss_loss', None)
        if note is not None and self.snapshot is not None and (
                self.why == CANNOT_END or getattr(self.snapshot, 'in_battle', 0) == 2):
            note(self.snapshot)

    def hold(self):
        rung, why = self.rung, self.why
        if rung.first and rung.repeat:
            log.error('%s in the battle the last reload left, not reloading again', why)
            capture.keep(self.game, 'repeat', why)
        elif rung.first:
            log.error('%s and %d reloads did not help, not reloading again', why, rung.reloads)
        if rung.row:
            # The battle is marked in the row's own transaction, so a raise after the write, as in the push,
            # writes no second row at the next trip.
            supervisor = self.game.supervisor
            self.event(Event('stall', *hold_report(supervisor.hold), priority=HIGH, on_write=lambda: supervisor.wrote(rung)))
        self.reset()

    def choose(self):
        """Pick the save to go back to. False when the run stays where it is after all."""
        if self.rung.call_off:
            log.error('%s in the battle the last reload left, restarting once more to call the League run off', self.why)
            capture.keep(self.game, 'repeat', self.why)
        self.every, self.saves, self.target, self.entry = self.reload_saves(self.rung.league)
        if self.entry is not None:
            return not self.league_over()
        same = same_battle.of(self.game)
        if not same.spent(self.snapshot):
            return True
        before, refused = same.save_before(self.game)
        if before is None:
            same.refuse(refused)
            self.reset()
            return False
        self.target, self.saves = before, [before]
        return True

    def go_back(self):
        game, stuck = self.game, self.snapshot
        report = self.rung.report and stuck is not None and stuck.valid and stuck.started
        # A restart from the League entry save reports after the load, which may call the League run off.
        if report and self.entry is None:
            self.report()
            report = False
        self.before_load()
        capture.reload_row(game, self.why, self.target)
        progress_events.reload(game.store, self.why)
        if not (self.load(report) if self.target else self.power_cycle()):
            self.reset()
            return
        game.reloads += 1
        game.last_reload = time.time()
        self.reset()

    def report(self):
        self.event(Event('stall', *stuck_report(self.why, self.snapshot.map_name), priority=HIGH))

    def load(self, report):
        """Go back to the target, or to the newest other save that loads. False when none does."""
        game, rung = self.game, self.rung
        log.warning('%s for %.1f game minutes, reloading %s', self.why,
                    max(0, game.frame - self.since) / FRAMES_PER_SECOND / 60, self.target.name)
        clock, counts = game.play_clock.frames, rung.battle is None and self.entry is None
        turn = self.turn() if counts else None
        with trace.reason(game, 'reload'):
            restored = self.restore([self.target] + [path for path in reversed(self.saves) if path != self.target])
        called_off = False
        if restored:
            at_entry = self.entry is not None and restored == self.entry
            game.supervisor.loaded(rung, at_entry)
            same_battle.of(game).loading()
            again = self.turn() if turn is not None else None
            if again is not None and again.turns == turn.turns:
                # The save gives back the time the turn spent, and the run would stall in it for ever.
                again.charge(TURN)
            called_off = self.loaded(at_entry, game.supervisor.reloaded(restored.name, self.target.name) if counts else 0)
        if report and not called_off:
            self.report()
        if not restored:
            log.error('%s and no save could be restored, playing on from here', self.why)
            return False
        # The emulator is deterministic, so the same save and choices would replay the same trouble. Idling a
        # seeded moment moves the game's random numbers along, the same way in a replay.
        game._tick(seeds.reload_idle(game.adventure_seed, clock))
        return True

    def power_cycle(self):
        """Start a game still in its intro again. A power-cycle begins a new game on blank battery RAM, so any
        other run plays on from where it is. False when it does."""
        game, stuck = self.game, self.snapshot
        if self.every and not self.saves:
            log.error('%s and every save predates a completed trade or reward or is damaged, playing on from here', self.why)
            return False
        if stuck is None or not stuck.valid or stuck.started:
            log.error('%s and no save state to go back to, playing on from here', self.why)
            return False
        log.warning('%s and no save state to go back to in the intro, power-cycling', self.why)
        game.pb.stop(save=False)
        game.pb = game._boot(tracer=getattr(game, 'tracer', None))
        self.booted()
        return True
