"""A single owner for emulator, database, and lifetime of an adventure."""
from __future__ import annotations

from pathlib import Path
import threading

from ..platform_io import lock_file


class AdventureLock:
    def __init__(self, data_dir):
        self.path = Path(data_dir).resolve() / 'runtime.lock'
        self.stream = None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open('a+b')
        try:
            lock_file(stream)
        except BaseException:
            stream.close()
            raise
        self.stream = stream
        return self

    def close(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *args):
        self.close()


class SimulationRuntime:
    """Keep the lock until the emulator has exited and storage is closed."""
    def __init__(self, settings, *, managed=True, frozen=False):
        self.settings = settings
        self.managed = managed
        # A frozen runtime shows a stopped adventure's newest save. It never runs or writes, so it
        # takes no ownership lock and the adventure can start while one is open.
        self.frozen = frozen
        self.store = None
        self.emulator = None
        self.lock = AdventureLock(settings.data_dir)
        self._guard = threading.Lock()

    def start(self):
        with self._guard:
            if self.emulator is not None:
                raise RuntimeError('This simulation runtime has already started')
            if not self.frozen:
                self.lock.acquire()
            try:
                self.settings.install(managed=self.managed)
                from ..cartridges import identify
                cartridge = identify(Path(self.settings.rom_path).read_bytes())
                gen2 = cartridge is not None and cartridge.generation == 2
                if gen2:
                    from ..game_data import FILES, load
                    try:
                        for name in FILES:
                            load(name)
                    except RuntimeError as error:
                        raise RuntimeError(
                            'The shared Gen I reference tables are missing from the game data folder, and Gen II '
                            'adventures still read them. Re-run the application setup or the prepare-data command.') from error
                    from ..gen2.data import GameData
                    GameData.load(self.settings.game_data_dir, cartridge.version)
                    from ..gen2.emulator import Emulator
                else:
                    from ..game_data import FILES, load
                    for name in FILES:
                        load(name)
                    from ..emulator import Emulator
                from ..store import Store
                self.store = Store(Path(self.settings.data_dir), read_only=self.frozen)
                if self.managed and not self.frozen:
                    from .participant import recover_storage
                    recover_storage(self.store)
                    from .reward_delivery import recover_storage as recover_rewards
                    recover_rewards(self.store)
                self.emulator = Emulator(self.store, self._sender(), isolated_ram=self.managed)
                if self.frozen:
                    self.emulator.freeze()
                else:
                    self.emulator.start()
            except BaseException:
                self._close()
                raise
        return self

    def _sender(self):
        """What sends this adventure's notifications, or None when nothing does."""
        from ..notify import LiveNtfy, Ntfy
        if self.frozen or not (self.managed or self.settings.ntfy_url):
            return None
        # A managed adventure receives its destination and filters from the Library while it runs.
        sender = (LiveNtfy if self.managed else Ntfy)(
            self.settings.ntfy_url, self.settings.ntfy_token, self.settings.ntfy_min_priority, set(self.settings.ntfy_mute))
        sender.keep_in(self.store)
        return sender

    def call(self, function, timeout=30):
        return self.emulator.call(function, timeout=timeout)

    def create_app(self):
        from ..web.app import create_app
        return create_app(self.emulator, self.store)

    def _close(self):
        emu = self.emulator
        if emu is not None:
            if emu.thread.is_alive():
                # On timeout keep the database and ownership lock open.
                emu.stop()
            elif emu.thread.ident is None:
                emu.pb.stop(save=False)
        if self.store is not None:
            self.store.close()
            self.store = None
        self.lock.close()

    def close(self):
        with self._guard:
            self._close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *args):
        self.close()
