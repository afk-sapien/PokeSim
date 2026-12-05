"""Red, Blue and Yellow's part of a run (runtime/adapter.py): booting, reading, options and the run memory."""
from __future__ import annotations

import hashlib

from .runtime.adapter import GEN1

BLUE_SHA1 = 'd7037c83e1ae5b39bde3c30787637ba1d4c48ce2'


def fair_key(seed):
    """A fair wild DV key for a run with no adventure, the same for every run with this seed."""
    return hashlib.sha256(f'fair-wild-dvs {seed}'.encode()).digest()


class Gen1Adapter:
    generation = 1
    settings = GEN1

    def __init__(self, raw, sha1):
        from .game_data import VARIANT_ENV
        from .policies.progression import YELLOW
        from .yellow import YELLOW_SHA1
        self.sha1, self.yellow = sha1, sha1 == YELLOW_SHA1
        # The policy reads its game data once at import, from POKESIM_GEN1_VARIANT. Yellow under
        # Red data reads menus at Red's addresses, so every battle shortcut times out.
        if self.yellow != YELLOW:
            variant = 'yellow' if self.yellow else 'red'
            raise ValueError(f'This cartridge needs {VARIANT_ENV}={variant} before pokesim is imported')
        self.version = 'yellow' if self.yellow else 'blue' if sha1 == BLUE_SHA1 else 'red'
        # The last read's baseline for the journal entries, since the start or the last load, and the
        # entries it left waiting for the next read to confirm.
        self.last, self.pending = None, []

    def boot(self, run, rom, trace=None, fair_wild_dvs=None):
        from pokecore.emulator import Emulator as CoreEmulator

        from .randomized import rom_stream
        from .runtime import trace as runtime_trace
        from .investment import use_cartridge
        from .yellow import open_emulator
        self.rom = rom
        # The PC rates copies with this cartridge's TMs, which ROM_PATH may not name.
        use_cartridge(rom)
        run.game = self.version
        # A randomized run (RANDOMIZER set) plays the patched cartridge, as the managed worker does.
        run.pb = open_emulator(rom_stream(rom), default=CoreEmulator, yellow=self.yellow, window='null',
                               sound_emulated=False, snapshot=True)
        # The bytes booted, which the run's saves name and its loads compare.
        self.rom_sha256 = run.pb.rom_sha256
        # Before the trackers register their hooks, so the trace knows them.
        run.tracer = runtime_trace.for_run(trace, 1, run.pb, run.seed)
        run.pb.set_emulation_speed(0)
        # Fair wild DVs, as an adventure with the setting on plays them. True keys the rerolls from
        # the seed, and bytes are a live adventure's own key.
        key = None
        if fair_wild_dvs:
            from . import fair_dvs
            fair_dvs.verified(self.sha1)
            key = fair_wild_dvs if isinstance(fair_wild_dvs, bytes) else fair_key(run.seed)
        from .events import RunMemory
        run.memory = RunMemory()
        self._open_store(run, key)

    def _open_store(self, run, fair_key=None):
        """A store of the run's own, for the walked steps, the returns, the Champion counter's offers
        and the Pokédex goals the application keeps in its adventure's (store_observe.py). The policy
        is not attached to it, so losses, trades and League marks stay as a run without an adventure
        keeps them. ``fair_key`` rerolls wild DVs, or None leaves the cartridge's."""
        from .catches import CatchTracker
        from .legendary import LegendaryRecovery
        from .legendary_returns import StepTracker
        from .milestones import MilestoneTracker
        from .runtime.achievement import Achievements
        from .shiny import ShinyTracker
        run.open_store()
        # After the trace, which must know every hook.
        run.step_tracker = StepTracker(run.store, self.sha1, clock=lambda: run.frame / 60)
        run.step_tracker.attach(run.pb)
        # Each wild encounter counts for the running goal's rate (progress_events.encounter), as the
        # application's tracker counts it, so a healthy hunt holds its quiet lines here too. Its hook
        # rerolls fair wild DVs first, and only with the run's own key.
        run.shiny_tracker = ShinyTracker(run.store, self.sha1)
        run.shiny_tracker.fair_key = fair_key
        run.shiny_tracker.attach(run.pb)
        # Each catch writes its progress row, as the application's tracker does.
        run.catch_tracker = CatchTracker(run.store, self.sha1)
        run.catch_tracker.attach(run.pb)
        run.milestones = MilestoneTracker(run.store)
        run.legendary_recovery = LegendaryRecovery()
        # The story flags' net rows, as the application's Supervisor writes them (runtime/achievement.py).
        run.achievements = Achievements(run.store)

    def new_policy(self, run, seed):
        from . import invariants
        from .planning.cost import wild_odds
        from .policies.strategic import StrategicPolicy
        from .tm_shop import cartridge_data
        policy = StrategicPolicy(seed)
        policy.collection.version = self.version
        policy.collection.wild = wild_odds(self.rom, self.version)
        # As the application's emulator attaches them. Without them the policy teaches no TM and the
        # Champion counter sells nothing.
        policy.tm_moves, policy.tm_compatible = cartridge_data(self.rom.read_bytes())
        invariants.attach(run, policy)
        return policy

    def start_fresh(self, run):
        pass

    def read(self, run):
        """The snapshot now, observed in the application's order (Emulator._observe_snapshot): the
        journal entries since the last read, the story flags, then the store. The entries go to the run's
        store, as the application journals them, and stay in ``run.events`` until the next read."""
        from . import store_observe
        from .events import diff
        from .ram import end_damaged_nicknames, read_snapshot, start_wild_battle
        from .runtime.achievement import GAP
        last = self.last
        snap = read_snapshot(run.pb.memory, run.frame)
        if end_damaged_nicknames(run.pb.memory, snap.party, last and last.party):
            snap = read_snapshot(run.pb.memory, run.frame)
        start_wild_battle(run.pb.memory, snap, last)
        new = diff(last, snap, run.memory)
        if snap.valid and snap.started:
            run.achievements.flagged(snap.event_flags)
        # A PC transfer briefly leaves the party invalid, so a recent valid read stays the baseline.
        if snap.valid or last is None or not 0 <= snap.frame - last.frame <= GAP:
            self.last = snap
        # Last read's tentative entries hold if this read still shows them, and this read's wait for the next.
        events = [event for event in self.pending if event.still(snap)]
        self.pending = [event for event in new if event.still is not None]
        events += [event for event in new if event.still is None]
        # Before the decision, as the application observes before its next one. The run's frames
        # stand in for the PlayClock, as for the goals' stand-downs.
        found, snap, restored = store_observe.observe(run, snap, run.frame)
        events += found
        if restored:
            self.last = snap
        for event in events:
            run.store.add_event(event, snap, None, None)
        run.events = events
        return snap

    def decided(self, run, snapshot):
        """Count the decision and journal the entries it queued, as the application's worker does."""
        from . import invariants
        for event in invariants.decided(run, snapshot, run.memory):
            run.store.add_event(event, snapshot, None, None)

    def options(self, pb):
        from .runtime.game_loop import write_gen1_options
        write_gen1_options(pb)

    def check(self, metadata):
        from pokecore.emulator_state import validate_runtime

        from .cartridges import check_bytes
        validate_runtime(metadata)
        if metadata['rom_sha1'] != self.sha1:
            raise ValueError('ROM or emulator version does not match the checkpoint')
        check_bytes(metadata, self.rom_sha256)

    def before_load(self, run, first):
        pass

    def after_load(self, run, metadata, first):
        from . import store_observe
        from .events import RunMemory
        from .legendary import LegendaryRecovery
        before = run.memory.championships
        run.memory = RunMemory.from_dict(metadata['run_memory'])
        # A rewind keeps the run's League wins, as the application's load keeps its ledger's (rewards).
        run.memory.championships = max(run.memory.championships, before)
        run.legendary_recovery = LegendaryRecovery.loaded(metadata, run.frame)
        # The run's store starts with the rows its first save carries. An application reload keeps
        # its adventure's rows, so a later load keeps the run's.
        if first and metadata.get('store_rows'):
            store_observe.put_rows(run.store, metadata['store_rows'], 1)
            run.step_tracker.read()
        # The application's load forgets its last snapshot and its tentative entries too.
        self.last, self.pending = None, []

    def manifest_fields(self, run):
        from . import store_observe
        with run.store.reading() as db:
            carried = store_observe.rows(db, 1)
        return {'policy_name': 'strategic', 'run_memory': run.memory, 'legendary_recovery': run.legendary_recovery,
                'store_rows': carried}

    def before_save(self, pb):
        pass

    def after_step(self, run, snapshot):
        """The Champion counter sale the application makes once a trip stands at the counter
        (runtime/tm_purchase.py). The run's own store spends a supply offer, and keeps no ledger,
        journal or recoverable save. The policy takes back the state it had, as after the sale's load."""
        import json

        from . import champion_shop
        from .runtime.tm_purchase import at_counter, credit, sale
        if not at_counter(run.policy, run.pb.memory):
            return
        run.step_tracker.flush(force=True)
        found = sale(run.policy, run.pb.memory, run.frame, champion_shop.ready(run.store))
        if found is None:
            return
        credit(run.pb.memory, *found)
        item = found[1]
        if run.policy.tm_plan.get('supply') and item in champion_shop.OFFERS:
            with run.store.transaction() as db:
                champion_shop.consume(db, item)
        # The application loads the sale from a save whose manifest it wrote as JSON a moment before.
        run.resume(json.loads(json.dumps(run.manifest())))
        run.policy.on_restore()
        # The bag holds the item, so the trip is over, as after the application's sale.
        run.policy.tm_plan = None

    def waiting(self, run, snapshot):
        return False
