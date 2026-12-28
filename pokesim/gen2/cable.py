"""One side of a Gen II link: Core's serial transport on an emulator built from a session spec."""
from pokecore.gen2.cable import CableSide as CoreSide
from pokecore.gen2.ram import Memory

from ..interactions.cable import CableSide as BaseSide
from .cable_metadata import BUILDS


class CableSide(BaseSide):
    def __init__(self, spec, data):
        super().__init__(spec, builds=BUILDS)
        self.data = data
        self.memory = Memory(self.pb.memory, data)

    get = CoreSide.get
    put_transport = CoreSide.put_transport
    attach = CoreSide.attach
    exchange = CoreSide.exchange
