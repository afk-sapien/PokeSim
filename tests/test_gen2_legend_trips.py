"""Each legend trip writes one line when it ends or is set aside, with what it took against the maps its walk was
priced at."""
from dataclasses import dataclass
import logging
from types import SimpleNamespace

from pokesim.gen2 import trips


def goal(key, map_name, trip=None):
    return SimpleNamespace(key=key, label=key, map_name=map_name, x=1, y=1, face=None, trip=trip)


def mon(species, egg=False):
    return SimpleNamespace(species=species, egg=egg)


def policy():
    data = SimpleNamespace(map_ids={'HOME': 1, 'PC': 2, 'WHIRL': 9})
    hops = {(1, 9): [None] * 3, (1, 2): [None], (2, 9): [None] * 4}
    nav = SimpleNamespace(walk=lambda snapshot, target: hops.get((snapshot.map, target), []))
    return SimpleNamespace(data=data, nav=nav, collection={}, clock=1000, decisions=50)


@dataclass(frozen=True)
class Snapshot:
    map: int
    party: tuple
    stored: tuple


def at(place, party=(), stored=()):
    return Snapshot(place, tuple(party), tuple(stored))


@dataclass(frozen=True)
class Flagged(Snapshot):
    flags: frozenset = frozenset()

    def event(self, name):
        return name in self.flags


def fought(place, *flags):
    return Flagged(place, (), (), frozenset(flags))


def test_a_static_trip_logs_its_frames_priced_maps_and_walk_once_it_is_caught(caplog):
    owner = policy()
    lugia = goal('legend_lugia', 'WHIRL')
    caplog.set_level(logging.INFO, logger='pokesim.gen2.trips')
    assert trips.follow(owner, at(1), lugia) is lugia
    assert owner.collection['legend_trip']['maps'] == 3
    owner.clock = 4600
    trips.follow(owner, at(9), lugia)
    owner.clock = 9000
    trips.follow(owner, at(9, [mon(249)]), lugia)
    assert not caplog.records
    trips.follow(owner, at(9, [mon(249)]), goal('collection_box', 'PC'))
    assert [record.getMessage() for record in caplog.records] == [
        'A legend trip ended: static, caught, 8000 frames, 3 priced maps, 3600 frames walked']
    assert 'legend_trip' not in owner.collection


def test_a_setup_step_starts_its_trip_and_prices_both_legs():
    owner = policy()
    lugia = goal('legend_lugia', 'WHIRL')
    setup = goal('collection_lead', 'PC', trip=lugia)
    trips.follow(owner, at(1), setup)
    # One map to the PC, then four on to the trip's map, each priced at MAP_FRAMES.
    assert owner.collection['legend_trip']['maps'] == 5 and owner.collection['legend_trip']['start'] == 1000
    owner.clock = 3000
    trips.follow(owner, at(2), lugia)
    assert owner.collection['legend_trip']['start'] == 1000 and owner.collection['legend_trip']['walked'] is None


def test_a_trip_set_aside_or_given_up_says_so_and_one_never_on_its_map_walked_no(caplog):
    caplog.set_level(logging.INFO, logger='pokesim.gen2.trips')
    owner = policy()
    trips.follow(owner, at(1, stored=[mon(243)]), goal('collection_roam_hunt', 'WHIRL'))
    owner.clock, owner.collection['roam_after'] = 13000, 20000
    trips.follow(owner, at(1, stored=[mon(243)]), None)
    owner.collection.pop('roam_after')
    trips.follow(owner, at(1), goal('legend_suicune', 'PC'))
    trips.follow(owner, at(1, [mon(245, egg=True)]), goal('collection_box', 'PC'))
    assert [record.getMessage() for record in caplog.records] == [
        'A legend trip ended: roamer, given up, 12000 frames, 3 priced maps, no frames walked',
        'A legend trip ended: event, set aside, 0 frames, 1 priced maps, no frames walked']


def test_a_roaming_search_is_one_trip_across_its_shift_and_hunt_steps(caplog):
    caplog.set_level(logging.INFO, logger='pokesim.gen2.trips')
    owner = policy()
    trips.follow(owner, at(1), goal('collection_roam_shift', 'PC'))
    owner.clock = 2000
    trips.follow(owner, at(2), goal('collection_roam_hunt', 'WHIRL'))
    trips.follow(owner, at(9), goal('collection_roam_shift', 'PC'))
    assert not caplog.records and owner.collection['legend_trip']['start'] == 1000


def test_a_static_fought_without_a_catch_is_missed_and_a_refused_return_says_refused(caplog):
    """A legend knocked out or fled from is met again after a wait (legendary.Recovery), and a refused return
    closes until the next milestone, so the lines give the share of trips that are made again."""
    caplog.set_level(logging.INFO, logger='pokesim.gen2.trips')
    owner = policy()
    lugia, ho_oh = goal('legend_lugia', 'WHIRL'), goal('legend_ho_oh', 'WHIRL')
    trips.follow(owner, fought(9), lugia)
    trips.follow(owner, fought(9, 'EVENT_FOUGHT_LUGIA'), None)
    # The battle refused a walking return: it went into policy.declined, and the store closes the claim.
    owner.returned = {250}
    trips.follow(owner, fought(9), ho_oh)
    owner.declined = {250}
    trips.follow(owner, fought(9, 'EVENT_FOUGHT_HO_OH'), None)
    owner.declined, owner.returned = set(), {249}
    trips.follow(owner, fought(9), lugia)
    owner.returned = set()
    trips.follow(owner, fought(9, 'EVENT_FOUGHT_LUGIA'), None)
    # Set aside before its battle.
    trips.follow(owner, fought(9), lugia)
    trips.follow(owner, fought(9), None)
    assert [record.getMessage().split(',')[1].strip() for record in caplog.records] == [
        'missed', 'refused', 'refused', 'set aside']
