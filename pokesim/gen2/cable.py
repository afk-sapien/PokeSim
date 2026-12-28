"""One side of a Gen II link: Core's serial transport on an emulator built from a session spec."""
from pokecore.gen2.cable import Transport
from pokecore.gen2.ram import Memory

from ..interactions.cable import CableSide as BaseSide
from .cable_metadata import BUILDS


class CableSide(Transport, BaseSide):
    def __init__(self, spec, data):
        super().__init__(spec, builds=BUILDS)
        self.data = data
        self.memory = Memory(self.pb.memory, data)
