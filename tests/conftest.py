"""Checks every test runs under, and the fixtures many files share."""
from copy import deepcopy
import json

import pytest

from pokesim.app import watchdog
from pokesim.gen2 import collection
from pokesim.store import Store
from tests.game_data import gen2_game

_SCALARS = (int, float, complex, str, bytes, bool, type(None))
# What the watchdog reads as free on the data folder's disk in every test, well over its 10 GB alert.
ROOMY_DISK_BYTES = 500e9


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    """Each Gen II game's data in turn, loaded once per file."""
    return gen2_game(request.param)


@pytest.fixture(scope='module')
def data(real_data):
    """The same data under the short name."""
    return real_data


@pytest.fixture(autouse=True)
def roomy_disk(monkeypatch):
    """No test reads this machine's disk. Its free space would otherwise decide whether the watchdog
    raises a disk alert in every test that ticks it. The disk alert's own test sets its reading."""
    monkeypatch.setattr(watchdog, 'free_bytes', lambda root: ROOMY_DISK_BYTES)


@pytest.fixture(autouse=True)
def shared_store_values_stay_as_stored(monkeypatch):
    """No reader changes the value ``Store.read`` shares. It would show the change to every later reader
    while the database still holds the old text. ``Store.get`` gives a caller a value of its own."""
    stores, read = [], Store.read

    def watched(self, *args, **kwargs):
        if not any(store is self for store in stores):
            stores.append(self)
        return read(self, *args, **kwargs)
    monkeypatch.setattr(Store, 'read', watched)
    yield
    edited = [key for store in stores for key, (text, value) in store._parsed.items() if value != json.loads(text)]
    assert not edited, f'a reader edited the shared value of {edited}, where it must take a copy or use Store.get'


def _held(policy):
    """Each object the state holds before a build, beside a copy of it: the collection's values, the rows
    of each monitor table and the milestones' values."""
    held = [(('collection', key), value) for key, value in policy.collection.items()]
    for name, table in getattr(policy, 'monitor_tables', {}).items():
        if isinstance(table, dict):
            held.extend((('monitor', name, key), value) for key, value in table.items())
    completed = getattr(policy, 'completed', None)
    if isinstance(completed, dict):
        held.extend((('completed', key), value) for key, value in completed.items())
    return [(where, value, deepcopy(value)) for where, value in held if not isinstance(value, _SCALARS)]


@pytest.fixture(autouse=True)
def builds_replace_what_they_change(monkeypatch):
    """A Gen II rung's build replaces a value it changes and never edits one the state held before it.

    The draft that takes a build's writes back then puts the old state back with a one-level copy.
    """
    drafted = collection.draft

    def checked(policy, build, *args, **kwargs):
        def run():
            held = _held(policy)
            result = build()
            edited = [where for where, value, copy in held if value != copy]
            assert not edited, f'a build edited {edited} in place, where it must replace the value'
            return result
        return drafted(policy, run, *args, **kwargs)
    monkeypatch.setattr(collection, 'draft', checked)
