"""What changes a running game: the controls and their lease, the peer's trade commands and the save export."""
from __future__ import annotations

import hmac
import math
import re
import threading

from fastapi import Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from .. import config, stall_truth
from ..capability import CAPABILITY_ERRORS
from .security import LEASE_HEADER
from .serving import ROLE, VIEWING, view_only
from .state_routes import rewind_refusal

BUTTONS = ('up', 'down', 'left', 'right', 'a', 'b', 'start', 'select')
# What a player may send to api/control. Everything else there needs Can manage, and restart the owner.
PLAYER_CONTROLS = frozenset({'press', 'take_control', 'resume'})


class Control(BaseModel):
    action: str
    value: str | float | None = None


def control_allowed(action):
    role = ROLE.get()
    if config.VIEWER_ONLY or VIEWING.get() or role == 'viewer':
        return False
    if role == 'player':
        return action in PLAYER_CONTROLS
    return role == 'owner' or action != 'restart'


class Controls:
    """Runs the controls of one game, and drops those of a control lease that has ended."""

    def __init__(self, game):
        self.emu, self.store, self.base_path, self.boot = game.emu, game.store, game.base_path, game.boot
        # The newest control lease generation the library sent with take_control, resume or pause.
        # A press from an older one is refused, and take_control drops any queued before it.
        self.lease_lock, self.lease_seen = threading.Lock(), 0

    def under_lease(self, c, lease):
        with self.lease_lock:
            if lease < self.lease_seen:
                raise HTTPException(409, "Control changed hands. Look again and retry.")
            if c.action == "take_control" and lease == self.lease_seen and getattr(self.emu, "manual_mode", False) is True:
                # The library sent this grant again. Running it twice would drop the holder's presses.
                return {"ok": True, "applied": True, "boot": self.boot}
            reply = self.run(c, lease)
            if c.action in ("take_control", "resume", "pause") and reply["applied"]:
                self.lease_seen = max(self.lease_seen, lease)
            return reply

    def fence(self, action, generation):
        """Checked on the game thread right before the control runs. A send of this generation
        that timed out may still run later, so the generation counts from then, and a second
        take_control of it does nothing. Returns '' for done already, a reason, or None to run."""
        def check():
            if generation < self.lease_seen:
                return "Control changed hands"
            if action == "take_control" and generation == self.lease_seen and self.emu.manual_mode is True:
                return ""
            self.lease_seen = generation
            return None
        return check

    def held_back(self, action):
        """Why the game would drop this control now, as the emulator says, or None."""
        check = getattr(type(self.emu), "held_back", None)
        reason = check(self.emu, action) if check else None
        return reason if isinstance(reason, str) else None

    def dropped(self, reason):
        return {"ok": True, "applied": False, "reason": reason, "boot": self.boot}

    def run(self, c, generation=None):
        # Every answer says whether the game ran the control, so the library never takes a
        # dropped Take Control, Resume or Pause for one that worked.
        reason = None
        if c.action == "press":
            reason = self.press(c.value)
        elif c.action in ("pause", "resume", "take_control") and getattr(type(self.emu), "control", None):
            reason = self.hand_over(c.action, generation)
        elif c.action in ("pause", "resume", "take_control", "save"):
            self.emu.command(c.action)
        elif c.action in ("restart", "load_state"):
            reason = self.replace_game(c.action, c.value)
        elif c.action == "speed":
            self.set_speed(c.value)
        elif c.action == "pin_goal":
            return {"ok": True, "pin": self.pin_goal(c.value)}
        elif c.action == "unpin_goal":
            self.ask_about_goal(self.emu.unpin_goal)
        else:
            raise HTTPException(400, "unknown action")
        if isinstance(reason, str):
            return self.dropped(reason)
        return {"ok": True, "applied": True, "boot": self.boot}

    def press(self, button):
        if button not in BUTTONS:
            raise HTTPException(400, "Unknown game button")
        reason = self.held_back("press")
        if reason:
            return reason
        self.emu.press(str(button))

    def hand_over(self, action, generation):
        try:
            return (self.emu.control(action) if generation is None
                    else self.emu.control(action, gate=self.fence(action, generation)))
        except (TimeoutError, RuntimeError) as error:
            raise HTTPException(503, "The adventure is busy. It runs the control once it answers.") from error

    def replace_game(self, action, state):
        emu, store = self.emu, self.store
        if action == "load_state":
            if not isinstance(state, str) or not store.state_path(state):
                raise HTTPException(400, "Save state does not exist")
            refusal = rewind_refusal(store, state)
            if refusal:
                raise HTTPException(409, refusal)
        detail = {"action": "new_game"} if action == "restart" else {"action": "rewind", "state": str(state)}

        def gave_up():
            # Written once the game is kept and before it is replaced, so the frame is where the owner gave up on the run.
            stall_truth.write(store, "restart", source="owner", **detail)
        # A retry after a timeout queues behind the first. Passing the count seen now stops it from
        # replacing the game a second time once the first has run.
        seen = emu.replacements
        try:
            return emu.call(lambda: emu.replace_game(action, state, before=gave_up, since=seen), timeout=20)
        except (TimeoutError, RuntimeError) as error:
            raise HTTPException(503, "The adventure is busy. It runs the control once it answers.") from error

    def set_speed(self, speed):
        if self.base_path:
            raise HTTPException(409, "Set the pace for all adventures in Library Settings")
        try:
            value = float(speed)
        except (TypeError, ValueError):
            raise HTTPException(400, "Speed requires a number")
        if not math.isfinite(value) or not (value == 0 or 0.1 <= value <= 16):
            raise HTTPException(400, "Speed must be 0 for unlimited, or between 0.1 and 16")
        self.emu.command("speed", value)

    def pin_goal(self, key):
        if not isinstance(key, str) or not key.strip():
            raise HTTPException(400, "Choose a goal from the list")
        return self.ask_about_goal(lambda: self.emu.pin_goal(key))

    def ask_about_goal(self, change):
        try:
            return self.emu.call(change, timeout=10)
        except (ValueError, RuntimeError, TimeoutError) as error:
            raise HTTPException(409, str(error) or 'The game is busy. Try again in a moment.') from error


def exporter(game, name):
    """How this generation captures a game and makes its save file from the capture."""
    emu = game.emu
    if game.gen2:
        from ..gen2.save import capture, clock_archive, export_with_clock

        def make(state):
            return clock_archive(*export_with_clock(emu.rom, state, emu.data), name)
    else:
        from ..save_export import capture, export

        def make(state):
            return export(emu.rom, state)
    return capture, make


def exported(game, name):
    emu = game.emu
    try:
        capture, make = exporter(game, name)
        if game.frozen:
            from ..save_export import export_stopped
            return export_stopped(emu, make)
        return make(emu.call(lambda: capture(emu), timeout=5))
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    except CAPABILITY_ERRORS as error:
        raise HTTPException(501, str(error)) from error
    except (TimeoutError, RuntimeError) as error:
        raise HTTPException(503, 'The adventure is busy. Try exporting again in a moment.') from error


def install_export(app, game):
    export_lock = threading.Lock()

    @app.post('/api/export-save')
    def export_save():
        if view_only():
            raise HTTPException(403, 'This instance is view-only')
        if not export_lock.acquire(blocking=False):
            raise HTTPException(409, 'A save export is already being prepared.')
        name = re.sub(r'[^A-Za-z0-9_-]+', '-', game.adventure_name).strip('-')[:64] or 'pokesim'
        try:
            data = exported(game, name)
        finally:
            export_lock.release()
        extension, media_type = ('zip', 'application/zip') if game.gen2 else ('sav', 'application/octet-stream')
        return Response(data, media_type=media_type, headers={
            'Cache-Control': 'no-store',
            'Content-Disposition': 'attachment' + chr(59) + f' filename="{name}.{extension}"',
        })


def install_trade(app, game):
    @app.post('/api/trade')
    def trade(c: Control, authorization: str = Header(default='')):
        if not config.TRADE_TOKEN or not hmac.compare_digest(authorization, 'Bearer ' + config.TRADE_TOKEN):
            raise HTTPException(403, 'Trading is disabled or the peer is not authorized')
        if c.action not in ('prepare', 'load', 'release', 'abort') or not isinstance(c.value, str) or not c.value.isdigit():
            raise HTTPException(400, 'Invalid trade command')
        try:
            return game.emu.trade(c.action, c.value)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error


def install_control(app, game):
    controls = Controls(game)

    @app.post("/api/control")
    def control(c: Control, lease: str = Header(default='', alias=LEASE_HEADER)):
        if game.store.get("trade_hold") and c.action != "speed":
            raise HTTPException(409, "An exchange is holding this adventure")
        if not control_allowed(c.action):
            raise HTTPException(403, "This instance is view-only" if view_only() and ROLE.get() != 'player'
                                else "Your role on this adventure does not allow this")
        if not isinstance(lease, str) or not lease.isdigit():
            return controls.run(c)
        return controls.under_lease(c, int(lease))
