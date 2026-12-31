"""Gen II's part of a run (runtime/adapter.py)."""
from __future__ import annotations

from .. import config
from ..runtime.adapter import GEN2

# A screen that has not changed for half a game minute is a loop, not a pause.
SCREEN_FRAMES = 1800


def new_history():
    return {'maps': [], 'owned': [], 'badges': 0, 'league': 0}


def cartridge_game_data(rom, game, data_root):
    """The game data, with encounter rows, boss parties and often fleeing species read from the cartridge."""
    from ..planning.cost import game_data, gen2_cartridge_rows, gen2_swarms
    from .data import GameData
    from .readiness import boss_parties
    data = GameData.load(data_root, game)
    data.encounters = gen2_cartridge_rows(rom, game, data.encounters)
    data.boss_parties = boss_parties(rom, game)
    tables = game_data(rom, game)
    if tables is not None:
        data.often_flees = frozenset(tables.often_flees)
        data.swarms = gen2_swarms(tables)
    return data


def write_options(pb, data):
    """In wOptions the low three bits are the text speed (1 is fast), and bit 7 turns battle animations off."""
    bank, address = data.symbols['wOptions']
    value = pb.memory[bank, address]
    if config.FAST_TEXT:
        value = value & ~7 | 1
    pb.memory[bank, address] = value & ~128 if config.BATTLE_ANIMATIONS else value | 128


class Gen2Adapter:
    generation = 2
    settings = GEN2

    def __init__(self, raw, sha1, data_root=None):
        from ..experimental.gen2 import identify
        profile = identify(raw)
        self.sha1, self.game, self.data_root = profile.sha1, profile.game, data_root
        self.screen_key, self.screen_frame = None, 0

    def boot(self, run, rom, trace=None, fair_wild_dvs=None):
        if fair_wild_dvs:
            raise ValueError('Fair wild DVs is only for Red, Blue and Yellow')
        from pokecore.gen2.clock import boot, follow_game_time

        from ..randomized import rom_stream
        from ..runtime import trace as trace_module
        from . import store_observe
        from .store_stock import StoreStock
        run.game = self.game
        run.data = self.data = cartridge_game_data(rom, self.game, self.data_root)
        run.pb = boot(rom_stream(rom), sound=False)
        # Saves name these bytes, and loads compare them.
        self.rom_sha256 = run.pb.rom_sha256
        # Before the step count and the Mart stock register their hooks, so the trace knows them.
        run.tracer = trace_module.for_run(trace, 2, run.pb, run.seed)
        run.pb.set_emulation_speed(0)
        follow_game_time(run.pb)
        self._open_store(run)
        self.hear_wild_battles(run)
        # Without ``champion`` the clerk does not list the planned Champion counter item.
        run.store_stock = StoreStock(self.data, champion=lambda: store_observe.catalogue(run))
        run.store_stock.attach(run.pb)
        run.history = new_history()
        run.clock = None

    def _open_store(self, run):
        """A store of the run's own (store_observe.py). The policy is not attached to it, so losses, trades
        and League marks stay as a run without an adventure keeps them."""
        from .legendary import Recovery
        from .steps import StepTracker
        run.open_store()
        run.steps = StepTracker(run.store, self.data, clock=lambda: run.frame / 60)
        run.steps.attach(run.pb)
        run.legendary_recovery = Recovery()

    def hear_wild_battles(self, run):
        """The goal watch judges a hunt's health by its battles (progress_events.GoalWatch.healthy)."""
        from .tracking import hear_wild_battles
        hear_wild_battles(run.pb, run.store, self.data)

    def new_policy(self, run, seed):
        from .. import invariants
        from .policy import Policy
        policy = Policy(self.data, seed=seed)
        invariants.attach_gen2(run, policy)
        return policy

    def start_fresh(self, run):
        # The clock follows game time from the host clock's reading now.
        from pokecore.gen2.clock import follow_game_time, host_elapsed
        run.clock = follow_game_time(run.pb, host_elapsed(run.pb))

    def read(self, run):
        from pokecore.gen2.ram import read_snapshot

        from . import store_observe
        from .emulator import count_league
        snapshot = count_league(run.history, self.data, read_snapshot(run.pb.memory, self.data, run.frame), observe=True)
        if snapshot.valid and snapshot.started:
            # The run's frames stand in for the PlayClock.
            store_observe.shop(run, snapshot)
            if store_observe.observe(run, snapshot, run.frame)[1]:
                snapshot = count_league(run.history, self.data, read_snapshot(run.pb.memory, self.data, run.frame))
        return snapshot

    def decided(self, run, snapshot):
        from .. import invariants
        invariants.count(run, snapshot)
        invariants.reported(run, snapshot, lambda event: run.store.add_event(event, snapshot, None, None))

    def options(self, pb):
        write_options(pb, self.data)

    def check(self, metadata):
        from pokecore.emulator_state import validate_runtime

        from ..cartridges import check_bytes
        if metadata.get('rom_sha1') != self.sha1 or metadata.get('generation') != 2:
            raise ValueError('This checkpoint belongs to a different cartridge')
        validate_runtime(metadata)
        check_bytes(metadata, self.rom_sha256)

    def before_load(self, run, first):
        # A reload resumes at the furthest clock reading, so the one before it is kept.
        if not first:
            from pokecore.gen2.clock import clock_elapsed
            run.clock = clock_elapsed(run.pb)

    def after_load(self, run, metadata, first):
        from pokecore.gen2.clock import follow_game_time

        from ..store_observe import put_rows
        from .legendary import Recovery
        run.legendary_recovery = Recovery.loaded(metadata, run.frame)
        # Only the first load brings the save's store rows. A later one keeps the run's own.
        if first and metadata.get('store_rows'):
            put_rows(run.store, metadata['store_rows'], 2)
            run.steps.read()
        # Gen II reads a clock earlier than its saved time as a reset, so a load resumes at the
        # furthest reading.
        readings = [value for value in (metadata.get('rtc_elapsed'), run.clock) if isinstance(value, (int, float))]
        run.clock = follow_game_time(run.pb, max(readings) if readings else None)
        self.screen_frame, self.screen_key = run.frame, None
        run.history = metadata.get('gen2_history') or run.history
        self.options(run.pb)
        if not first:
            from .menus import drop_menu
            drop_menu(run.policy)

    def manifest_fields(self, run):
        from ..store_observe import rows
        with run.store.reading() as db:
            carried = rows(db, 2)
        return {'generation': 2, 'pb': run.pb, 'history': run.history, 'legendary_recovery': run.legendary_recovery,
                'store_rows': carried}

    def before_save(self, pb):
        # Without this a copy opened with an unlocked clock could read it running backward.
        from pokecore.gen2.clock import rebase_to_host
        rebase_to_host(pb)

    def after_step(self, run, snapshot):
        screen = hash((snapshot.tiles, snapshot.map, snapshot.x, snapshot.y, snapshot.in_battle))
        if run.policy.idle(snapshot):
            self.screen_key, self.screen_frame = screen, run.frame
        elif screen != self.screen_key:
            self.screen_key, self.screen_frame = screen, run.frame
        elif run.frame - self.screen_frame >= SCREEN_FRAMES and not snapshot.in_battle:
            # A battle that stops advancing is the battle backstop's (runtime/battle_still.py).
            from .policy import back_out
            back_out(run.policy)
            self.screen_frame = run.frame

    def waiting(self, run, snapshot):
        """The stall watch does not count a planned wait for the cartridge clock."""
        return bool(run.policy.idle(snapshot) or run.policy.waiting(snapshot))
