"""Persistent simulated playtime, independent of cartridge limits and save rewinds."""


class PlayClock:
    def __init__(self, data=None):
        data = data or {}
        self.frames = int(data.get('frames', 0))
        self.initialized = bool(data.get('initialized', False))
        self.lower_bound = bool(data.get('lower_bound', False))
        # The frames a healthy hunt spent from its budget (invariants.spare), which count as no quiet. Every
        # quiet clock reads this one count, and it is kept in the same write as the frames.
        self.exempt = int(data.get('exempt', 0))
        # The last number a hunt took and the frames each of the newest hunts spared (invariants.allowance),
        # so a reload to an older save, which keeps a hunt's number in its record, never refills its cap.
        self.hunts = int(data.get('hunts', 0))
        self.spared = {int(number): int(frames) for number, frames in (data.get('spared') or {}).items()}
        # The frame of the last decision that ran spare, which every quiet threshold reads up to
        # (progress_events.settled). Not kept: the first read after a restart charges nothing.
        self.settled = None

    def seed(self, cartridge_seconds):
        if not self.initialized:
            self.frames = int(cartridge_seconds) * 60
            self.lower_bound = cartridge_seconds >= 255 * 3600
            self.initialized = True

    def advance(self, frames):
        if self.initialized:
            self.frames += frames

    def restore(self, data):
        """Go on from the save ``data`` without taking back a frame played. The exempt count stays the live
        one: on the same game a save's is never above it, and a save from before an owner restart holds the
        old game's count, which would hide that much quiet in the new one. The hunt counts stay live too."""
        if data:
            other = PlayClock(data)
            self.frames = max(self.frames, other.frames)
            self.initialized = self.initialized or other.initialized
            self.lower_bound = self.lower_bound or other.lower_bound

    def state_dict(self):
        return {'frames': self.frames, 'initialized': self.initialized,
                'lower_bound': self.lower_bound, 'exempt': self.exempt, 'hunts': self.hunts,
                'spared': {str(number): frames for number, frames in self.spared.items()}}

    def status(self):
        seconds = self.frames // 60
        hours, remainder = divmod(seconds, 3600)
        minutes, secs = divmod(remainder, 60)
        return {'seconds': seconds, 'display': f'{hours}:{minutes:02d}:{secs:02d}',
                'lower_bound': self.lower_bound, 'source': 'app'}
