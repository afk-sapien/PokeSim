"""Outside the worker's Store, ``state.connect`` is the one way to open an adventure's pokesim.sqlite."""
from sqlite3 import Error

from .schema import connect

__all__ = ['Error', 'connect']
