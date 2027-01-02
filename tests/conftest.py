from copy import deepcopy

import pytest

from pokesim.app import watchdog
from pokesim.gen2 import collection, sights as gen2_sights
from pokesim.policies import sights
from pokesim.store import Store
from tests.game_data import gen2_game
from tests.shared_reads import SharedReads

_SCALARS = (int, float, complex, str, bytes, bool, type(None))
# Well over the watchdog's 10 GB alert.
ROOMY_DISK_BYTES = 500e9


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    return gen2_game(request.param)


@pytest.fixture(scope='module')
def data(real_data):
    return real_data


@pytest.fixture
def copies_to_spare(monkeypatch):
    """Every held Pokémon may be used up, for a test about what else decides an evolution a linked game asks for."""
    monkeypatch.setattr('pokesim.gen2.training.spendable', lambda policy, snapshot, mon: True)


@pytest.fixture(autouse=True)
def roomy_disk(monkeypatch):
    """This machine's free space must not decide whether the watchdog raises a disk alert."""
    monkeypatch.setattr(watchdog, 'free_bytes', lambda root: ROOMY_DISK_BYTES)


@pytest.fixture(autouse=True)
def only_its_own_tests_visit_places(request, monkeypatch):
    """A finished run would visit a place for fun before the turn a test is about."""
    if request.module.__name__.rpartition('.')[2] not in ('test_sights', 'test_gen2_sights'):
        monkeypatch.setattr(sights, 'ROWS', ())
        monkeypatch.setattr(gen2_sights, 'ROWS', ())


@pytest.fixture(autouse=True)
def shared_store_values_stay_as_stored(monkeypatch):
    """A reader that changes the value ``Store.read`` shares shows it to every later reader while the
    database still holds the old text. ``Store.get`` gives a caller a value of its own."""
    shared = SharedReads(Store.read)
    monkeypatch.setattr(Store, 'read', lambda self, *args, **kwargs: shared.read(self, *args, **kwargs))
    yield
    edited = shared.edited()
    assert not edited, f'a reader edited the shared value of {edited}, where it must take a copy or use Store.get'


def _held(policy):
    """Each object the state holds before a build, beside a copy of it."""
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
    """The draft undoes a Gen II build's writes from a one-level copy, so a build must never edit a held value."""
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
