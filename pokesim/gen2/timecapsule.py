"""Mixed generation transport. The cartridge's own Time Capsule routines do the conversion."""
from pokecore.gen2.cable import (MixedDriver as CoreMixedDriver, TimeCapsuleSide as CoreTimeCapsuleSide,
                                 time_capsule_symbols)
from pokecore.timecapsule import compatible as core_compatible

from .cable import CableSide
from .cable_driver import CableDriver, walk

ADAPTER_ID = 'english-rbgsc-core-timecapsule-v1'


def compatible(mon, data):
    """Whether a Pokémon may enter the Time Capsule. ``data`` is unused."""
    return core_compatible(mon.species, mon.moves, mon.held_item, egg=mon.egg)


def unlocked(snapshot, mem):
    return bool(snapshot and snapshot.started and not snapshot.event('EVENT_MET_BILL')
                and not mem.byte('wDailyFlags1') & 8)


class TimeCapsuleSide(CableSide):
    time_capsule = True
    counted_sites = CoreTimeCapsuleSide.counted_sites

    def __init__(self, spec, data):
        super().__init__(spec, data)
        self.sym = time_capsule_symbols(self.sym, self.rom_bytes, data.game)


class MixedDriver(CoreMixedDriver):
    def __init__(self, gen1, gen2, plan, progress=None, cancelled=None):
        super().__init__(gen1, gen2, plan, progress, cancelled, walk=walk)
        self.gen2_driver = CableDriver([gen2], plan)
