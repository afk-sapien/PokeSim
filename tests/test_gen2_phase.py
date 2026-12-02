"""The collection's phase names the rung the ladder picked, whatever a rung that offered nothing wrote."""
import json
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, ledger, npc_trades
from pokesim.gen2.collection import Rungs, journey
from pokesim.gen2.data import GameData
from pokesim.gen2.policy import Goal

OFFER = Rungs.offer
# No clock bytes, so the decision has no clock wait to weigh.
MEM = SimpleNamespace(memory=None)


@pytest.fixture(scope='module')
def data():
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, 'gold')


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(npc_trades, 'requests', lambda *args: set())
    monkeypatch.setattr(collection, 'patrol', lambda policy, snapshot, Goal, label: Goal('collection_idle', label, 'ROUTE_29', 12, 8))


def ladder(monkeypatch, pick=None, writes=True, real=frozenset()):
    """Have every rung offer nothing but ``pick``, which offers a goal and writes nothing. With ``writes``, each
    rung that offers nothing writes the phase first. A rung in ``real`` runs its own build. Returns the names
    of the rungs asked, in order."""
    asked = []

    def offer(self, name, tier, value, work, build, price=None, blocked=None):
        def stub():
            asked.append(name)
            if name in real:
                return build()
            if name == pick:
                return Goal(f'test_{name}', name, 'GOLDENROD_CITY', 1, 1)
            if writes:
                self.policy.collection['phase'] = f'{name} offered nothing'
            return None
        OFFER(self, name, tier, value, work, stub)
    monkeypatch.setattr(Rungs, 'offer', offer)
    return asked


def expedition(data):
    # A walking return of Suicune, so the returned rung is asked too.
    return SimpleNamespace(data=data, collection={}, monitor_tables={}, demand={}, decisions=1000, clock=1000,
                           completed={'tower': 1}, returned={245}, goal=None, memory=None,
                           in_league=lambda snapshot: False, no_room=lambda snapshot: False,
                           person=lambda snapshot, key, label, *where: Goal(key, label, where[0], 0, 0))


def snapshot(data, **extra):
    fields = dict(party=(), stored=(), daycare=(None, None), egg_ready=False, owned=set(range(1, 252)) - {243},
                  money=50000, box_counts=(5,) * 14, active_box=0, map=data.map_ids['GOLDENROD_CITY'], x=1, y=1,
                  items=(), can_catch=True, hall_of_fame_count=3, badges=63, roamers=(),
                  pockets={'balls': [(data.items['POKE_BALL'], 14)]}, event=lambda name: True)
    fields.update(extra)
    return SimpleNamespace(**fields)


def test_a_rung_that_offers_nothing_never_names_the_phase(data, monkeypatch):
    """A rung that offers nothing lands what it wrote at once, so the last one to write the phase named it,
    whatever the ladder then picked. Every rung is the pick once, with every other rung writing the phase."""
    asked = ladder(monkeypatch)
    policy = expedition(data)
    journey(policy, snapshot(data), MEM, Goal)
    names = list(dict.fromkeys(asked))
    assert len(names) > 20 and 'returned' in names
    assert policy.collection['phase'] == 'waiting'
    for name in names:
        ladder(monkeypatch, pick=name)
        policy = expedition(data)
        goal = journey(policy, snapshot(data), MEM, Goal)
        assert goal.key == f'test_{name}'
        assert policy.collection['phase'] == name


def test_an_empty_legends_rung_leaves_the_trade_phase_and_the_ball_floor(data, monkeypatch):
    """A Gold replay picked an NPC trade while the legends rung wrote 'legendary' and offered nothing, as the
    roamer search was resting. Its write landed over the trade's, so the shop stocked balls to 20 from 14, and
    the trade and a Mart trip took turns until the goal-change limit failed the replay."""
    ladder(monkeypatch, pick='npc_trades', writes=False, real={'legends'})
    policy = expedition(data)
    policy.returned = set()
    policy.collection['roam_after'] = policy.decisions + 18000
    state = snapshot(data, items=((data.items['SILVER_WING'], 1),))
    for _ in range(2):
        policy.goal = journey(policy, state, MEM, Goal)
        # The legends rung got past where it wrote the phase, and offered nothing.
        assert policy.legend_decision == policy.decisions
        assert policy.goal.key == 'test_npc_trades' and policy.collection['phase'] == 'npc_trades'
        assert 'balls' not in [row[0] for row in ledger.supplies(policy, state)]
        policy.decisions += 1


def test_a_legends_ball_trip_keeps_the_legends_phase_to_the_mart_and_back(data, monkeypatch):
    """With Lugia to meet and 14 balls, the legends phase stocks the bag to 20, so a Mart trip starts. Each
    decision of the trip runs the ladder first and the errand after it (gen2/policy/__init__.py, journey,
    then shop.offer), and no errand writes the phase. From Route 41 to the Olivine Mart clerk and back, the
    legends rung stays the pick and the phase 'legends', and the ball rows stand until the purchase."""
    ladder(monkeypatch, writes=False, real={'legends'})
    policy = expedition(data)
    policy.returned = set()
    policy.clerk_present = lambda snapshot, entry, shop: True
    ultra, poke = data.items['ULTRA_BALL'], data.items['POKE_BALL']
    short, full = [(ultra, 12), (poke, 2)], [(ultra, 20), (poke, 2)]
    errand = Goal('buy_balls', 'Restock adventure supplies', 'OLIVINE_MART', 1, 3)
    there = [('ROUTE_41', 14, 40), ('ROUTE_41', 14, 20), ('OLIVINE_CITY', 30, 20), ('OLIVINE_CITY', 10, 20),
             ('OLIVINE_MART', 3, 7), ('OLIVINE_MART', 2, 3)]
    back = [('OLIVINE_MART', 3, 7), ('OLIVINE_CITY', 10, 20), ('ROUTE_41', 14, 20)]
    for where, x, y, bag in [(*spot, short) for spot in there] + [(*spot, full) for spot in back]:
        state = snapshot(data, map=data.map_ids[where], x=x, y=y, badges=255, owned=set(range(1, 252)) - {249},
                         items=((data.items['SILVER_WING'], 1),), pockets={'balls': bag},
                         event=lambda name: name != 'EVENT_FOUGHT_LUGIA')
        goal = journey(policy, state, MEM, Goal)
        assert goal.key == 'legend_lugia' and policy.collection['phase'] == 'legends'
        rows = {row[0] for row in ledger.supplies(policy, state)}
        assert ({'ultras', 'balls'} <= rows) if bag is short else not ({'ultras', 'balls'} & rows)
        # The errand decision comes after the ladder's: the trip runs while a row stands.
        policy.goal = errand if bag is short else goal
        policy.decisions += 1


def test_a_save_with_an_old_phase_loads_and_one_decision_names_the_pick(data, monkeypatch):
    from pokesim.gen2.policy import Policy
    old = Policy(data)
    old.collection['phase'] = 'legendary'
    policy = Policy(data)
    policy.load_state_dict(json.loads(json.dumps(old.state_dict())))
    assert policy.collection['phase'] == 'legendary'
    ladder(monkeypatch, pick='gifts', writes=False)
    policy.nav.walk = lambda snapshot, target: []
    state = snapshot(data)
    policy.goal = journey(policy, state, MEM, Goal)
    assert policy.goal.key == 'test_gifts' and policy.collection['phase'] == 'gifts'
    assert 'balls' not in [row[0] for row in ledger.supplies(policy, state)]
