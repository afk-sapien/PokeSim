"""The game's sound and picture: audio packets, one frame, and the open screen stream."""
from __future__ import annotations

import asyncio
import threading

from fastapi import HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from .. import config

# The longest an open screen stream stays silent. The library's proxy gives up on a child after 30.
STREAM_KEEPALIVE_SECONDS = 10


class FrameBell:
    """Wakes each open screen stream as soon as the game publishes a frame.

    One thread waits on the emulator's frame condition while a stream is open and ends after the last
    one closes. An emulator without that condition never rings, and its streams poll as before."""

    def __init__(self, emu):
        cond = getattr(emu, 'frame_cond', None)
        self.emu, self.cond = emu, cond if isinstance(cond, threading.Condition) else None
        self.lock = threading.Lock()
        self.streams = {}
        self.thread = None

    def join(self):
        event = asyncio.Event()
        if self.cond is not None:
            with self.lock:
                self.streams[event] = asyncio.get_running_loop()
                if self.thread is None:
                    self.thread = threading.Thread(target=self._ring, name='pokesim-frame-bell', daemon=True)
                    self.thread.start()
        return event

    def leave(self, event):
        with self.lock:
            self.streams.pop(event, None)

    def _ring(self):
        seq = self.emu.frame_seq
        while True:
            with self.cond:
                fresh = self.cond.wait_for(lambda: self.emu.frame_seq != seq, timeout=1)
                seq = self.emu.frame_seq
            with self.lock:
                if not self.streams:
                    self.thread = None
                    return
                waiting = list(self.streams.items()) if fresh else []
            for event, loop in waiting:
                try:
                    loop.call_soon_threadsafe(event.set)
                except RuntimeError:    # that stream's loop has closed
                    self.leave(event)


async def screen_parts(emu, frame_bell, boundary):
    def part(data):
        return (f"--{boundary}\r\nContent-Type: image/png\r\nContent-Length: {len(data)}\r\n\r\n").encode() + data + b"\r\n"

    delay = 1.0 / max(1, config.STREAM_FPS)
    clock = asyncio.get_running_loop().time
    bell = frame_bell.join()
    try:
        # The first part is the frame a poll would get, so a paused Gold or Silver draws it fresh.
        data = await asyncio.to_thread(emu.current_frame)
        seq, sent = emu.frame_seq, clock()
        if data:
            yield part(data)
        while True:
            emu.watch()     # keep frames being produced for as long as this stream is open
            # A paused game draws nothing new. Sending its frame again now and then keeps the
            # library's proxy and any reverse proxy from closing a quiet stream.
            if emu.frame_seq != seq or clock() - sent >= STREAM_KEEPALIVE_SECONDS:
                seq, sent = emu.frame_seq, clock()
                if emu.frame_image:
                    yield part(emu.frame_image)
            bell.clear()
            if emu.frame_seq == seq:
                # A new frame goes out at once. The poll stays as the fallback and the keepalive.
                try:
                    await asyncio.wait_for(bell.wait(), delay)
                except TimeoutError:
                    pass
    finally:
        frame_bell.leave(bell)


def install(app, game):
    emu = game.emu

    @app.get('/api/audio')
    def audio(after: int = Query(-1, ge=-1)):
        from ..audio import MAX_SPEED, SAMPLE_RATE
        state, sequence, pcm, speed, dropped = emu.audio_packet(after)
        if speed > MAX_SPEED:
            # Too fast to hear. The page mutes and the wire stays quiet, and the cut frames
            # count as dropped so no audio goes missing without a trace.
            pcm = b''
            if after >= 0:
                dropped = max(dropped, sequence - after)
        return Response(pcm, media_type='application/octet-stream', headers={
            'Cache-Control': 'no-store', 'X-Audio-State': state,
            'X-Audio-Mode': 'manual' if getattr(emu, 'manual_mode', False) else 'watch',
            'X-Audio-Dropped': str(dropped),
            'X-Audio-Sequence': str(sequence), 'X-Audio-Rate': str(SAMPLE_RATE),
            'X-Audio-Speed': str(speed),
        })

    @app.get("/frame.jpg")
    def frame():
        # The library thumbnail polls this, so skip blank transition frames where the game keeps them.
        still = getattr(emu, 'still_frame', None)
        try:
            picture = still() if callable(still) else emu.current_frame()
        except (TimeoutError, RuntimeError) as error:
            raise HTTPException(503, 'The game is busy. Try again in a moment.') from error
        return Response(picture, media_type="image/png", headers={"Cache-Control": "no-store"})

    frame_bell = FrameBell(emu)

    @app.get("/stream")
    async def stream():
        boundary = "pokesimframe"
        return StreamingResponse(screen_parts(emu, frame_bell, boundary),
                                 media_type=f"multipart/x-mixed-replace; boundary={boundary}",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
