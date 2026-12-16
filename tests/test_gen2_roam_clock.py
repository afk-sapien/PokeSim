"""The roaming search's clock (roam_started) runs only while a beast it wants roams.

Rungs.offer lands a rung's writes even when it offers nothing, so a clock that ran while no beast was
wanted stood a beast that came back down for up to 18,000 decisions (roam_after).
"""
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2.data import GameData

RAIKOU = 243


@pytest.fixture(scope='module')
def data():
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, 'gold')


# Every gate before the legends' trips is passed (static_gate is None).
FLAGS = {'EVENT_GOT_MASTER_BALL_FROM_ELM', 'EVENT_RELEASED_THE_BEASTS', 'EVENT_FOUGHT_HO_OH', 'EVENT_FOUGHT_LUGIA'}


def planner(data):
    from pokesim.gen2.policy import Goal
    return SimpleNamespace(data=data, collection={}, returned=set(), decisions=0, monitor_tables={}, menu=None,
                           completed={}, memory=None,
                           person=lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 0, 0))


def plan(data, owned, roaming=False):
    roamers = ({'species': RAIKOU, 'level': 40, 'map': data.map_ids['ROUTE_42'], 'hp': 100},) if roaming else ()
    return SimpleNamespace(owned=set(owned), can_catch=True, items=((data.items['SILVER_WING'], 1),),
                           event=lambda name: name in FLAGS, roamers=roamers, map=data.map_ids['NEW_BARK_TOWN'],
                           party=[], stored=[], pockets={'balls': [(data.items['ULTRA_BALL'], 20)]})


@pytest.fixture(autouse=True)
def search(monkeypatch):
    """The search past roamers()'s clock: no lead to prepare, and a shift goal for whatever is wanted."""
    from pokesim.gen2 import quests
    from pokesim.gen2.policy import Goal
    monkeypatch.setattr(quests, 'prepare_lead', lambda *args, **kwargs: None)
    monkeypatch.setattr(quests, 'roam_search', lambda policy, snapshot, wanted, Goal_: Goal(
        'collection_roam_shift', 'Head where the beast may roam next', 'ROUTE_42', 5, 5))


def ask(policy, snapshot, returned=frozenset()):
    """One decision's ask of the legends rung, as collection.journey asks it: the goal it offered, or None."""
    from pokesim.gen2.collection import Rungs
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import legends
    from pokesim.planning.arbiter import Tier
    rungs = Rungs(policy, snapshot)
    rungs.offer('returned' if returned else 'legends', Tier.PROGRESS, 1.0, 0,
                lambda: legends(policy, snapshot, Goal, returned=returned))
    return rungs.labels and next(iter(rungs.labels.values())) or None


def idle(policy, snapshot, decisions):
    for decision in decisions:
        policy.decisions = decision
        assert ask(policy, snapshot) is None


def test_a_missed_raikou_rearmed_after_12000_idle_decisions_is_searched_for(data):
    # Raikou was knocked out, so the cartridge holds no Raikou until legendary.Recovery rearms it. Lugia
    # was fought and not caught, so its trip waits for its own retry.
    policy, owned = planner(data), {244, 245, 250, 251}
    idle(policy, plan(data, owned), (0, 6000, 12001))
    policy.decisions = 12002
    assert ask(policy, plan(data, owned, roaming=True)) is not None


def test_a_walking_return_after_12000_idle_decisions_is_searched_for(data):
    policy, owned = planner(data), {RAIKOU, 244, 245, 250, 251}
    idle(policy, plan(data, owned), (0, 6000, 12001))
    policy.decisions, policy.returned = 12002, {RAIKOU}
    assert ask(policy, plan(data, owned, roaming=True), returned={RAIKOU}) is not None


def test_a_roamer_back_after_11000_idle_decisions_keeps_its_whole_window(data):
    policy, owned = planner(data), {244, 245, 250, 251}
    idle(policy, plan(data, owned), (0, 11000))
    for decision in (11001, 12001, 13001):
        policy.decisions = decision
        assert ask(policy, plan(data, owned, roaming=True)) is not None, decision - 11001


def test_a_return_after_every_legend_is_caught_starts_a_new_window(data):
    # Raikou's search ran from decision 0 (a picked search lands its clock), then Raikou was caught with
    # every other legend, so the legends rung stops before roamers(). A walking return 13,000 decisions on
    # gets its own window.
    policy = planner(data)
    policy.collection['roam_started'] = 0
    everything = {RAIKOU, 244, 245, 249, 250, 251}
    idle(policy, plan(data, everything), (100, 6000))
    policy.decisions, policy.returned = 13000, {RAIKOU}
    assert ask(policy, plan(data, everything, roaming=True), returned={RAIKOU}) is not None
