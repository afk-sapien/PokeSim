"""The trade score (trade.worth.gain) rates an offer with the receiver's own PC rows, Inputs and rarity
tables, which its inventory ships, so an offer gains what the receiver's next release keeps it for
(pc_rated).
"""
import json
from dataclasses import replace
from types import SimpleNamespace

from pokesim import pcvalue
from pokesim.store import Store
from pokesim.trade.worth import POINTS, Gain, gain
from tests.game_data import gen2_game
from test_duplicates import mon
from test_managed_trade_evolutions import runtime_inventory
from test_preparation import participant  # noqa: F401  (fixture)
from test_release_origins import BY_DEX, PLAYER, STRANGER, snapshot, stored


def answer(rows):
    """The incoming copy is the last of ``rows``."""
    found = pcvalue.verdict(rows)
    return Gain(POINTS.get(found.reason, 0) if found.keep else 0, found.reason)


def kin(rows):
    """The rows of the incoming copy's group, which the verdict reads (pcvalue.held_copies)."""
    group = rows[-1].entry.group
    return [(row.entry.slot, row.score, row.status, row.reason, row.rarity) for row in rows if row.entry.group == group]


def offer(dex, dvs):
    return {'dex': dex, 'name': '?', 'level': 10, 'dvs': list(dvs)}


def held_equal(inventory, pc_rated, offers):
    inventory = json.loads(json.dumps(inventory))
    for dex, dvs in offers:
        rows = pc_rated(extra=(pcvalue.incoming(dex, '?', 10, dvs=dvs),))
        assert gain(inventory, offer(dex, dvs)) == answer(rows), (dex, dvs)
    from pokesim.trade.worth import Receiver
    receiver = Receiver(inventory)
    for dex, dvs in offers:
        rows = pc_rated(extra=(pcvalue.incoming(dex, '?', 10, dvs=dvs),))
        assert kin(receiver.rated(offer(dex, dvs))) == kin(rows), (dex, dvs)
        new = rows[-1]
        held = [row for row in rows[:-1] if row.entry.group == new.entry.group and row.entry.level >= 10
                and None not in (row.rarity, new.rarity) and row.rarity <= new.rarity]
        assert receiver.gain(offer(dex, dvs)).covered is bool(held), (dex, dvs)


def gen1_game(emu):
    """Red with a Pidgey hunt open, two linked adventures asking for Raticate, Blastoise missing, a
    stranger's Charmander, and Rattata and Wartortle registered but not held."""
    from pokesim.policies.strategic import StrategicPolicy
    copies = [stored(0, 16, dvs=(0, 9, 9, 9, 9)), stored(1, 16, dvs=(0, 3, 3, 3, 3)), stored(2, 16, dvs=(0, 6, 6, 6, 6)),
              stored(3, 7, dvs=(0, 8, 8, 8, 8)), stored(4, 133, dvs=(5, 5, 5, 5, 5)), stored(5, 20, dvs=(0, 5, 5, 5, 5)),
              stored(6, 4, dvs=(0, 4, 4, 4, 4), trainer_id=STRANGER)]
    s = replace(snapshot(copies, owned=frozenset(range(1, 152)) - {9}, party=(mon(trainer_id=PLAYER, dvs=(3,) * 5),)),
                map=89, x=13, y=4)
    policy = StrategicPolicy(7)
    policy.collection.set_demand({20: 2})
    policy.collection.project = {'species': BY_DEX[16], 'method': 'grass', 'repeat': True, 'dv_hunt': True, 'map': 51}
    emu.policy, emu.snapshot = policy, s
    return runtime_inventory(emu, s), lambda extra: policy.pc_rated(s, extra=extra)


GEN1_OFFERS = [(16, (0, 1, 1, 1, 1)), (16, (0, 14, 14, 14, 14)), (20, (0, 2, 2, 2, 2)), (19, (0, 9, 9, 9, 9)),
               (8, (0, 4, 4, 4, 4)), (9, (0, 4, 4, 4, 4)), (7, (0, 12, 12, 12, 12)), (133, (0, 11, 11, 11, 11)),
               (4, (0, 6, 6, 6, 6)), (4, (0, 12, 12, 12, 12))]


def test_a_gen1_game_offers_its_covered_level_100_until_it_lets_it_go(participant):  # noqa: F811
    from pokesim.policies.strategic import StrategicPolicy
    emu = participant[0]
    s = replace(snapshot([stored(0, level=100, dvs=(14, 15, 15, 15, 14)), stored(1, level=100, dvs=(9, 9, 9, 9, 9))]), map=89)
    emu.policy, emu.snapshot = StrategicPolicy(7), s
    offered = lambda: [(row['position'], row['covered']) for row in runtime_inventory(emu, s)['offers']]  # noqa: E731
    assert offered() == [(2, True)]
    emu.policy.release_spare = 0, 1
    assert offered() == []


def test_a_gen1_game_offers_only_the_shiny_a_better_unlocked_one_covers(participant):  # noqa: F811
    from dataclasses import asdict
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.trade.preferences import identity
    emu = participant[0]
    better, extra = stored(0, level=100, dvs=(8, 15, 10, 10, 10)), stored(1, level=30, dvs=(0, 2, 10, 10, 10))
    s = replace(snapshot([better, extra]), map=89)
    emu.policy, emu.snapshot = StrategicPolicy(7), s
    emu.policy.trade_preferences = emu.store.trade_preferences
    offered = lambda: [(row['position'], row['covered'], row['extra_shiny'])  # noqa: E731
                       for row in runtime_inventory(emu, s)['offers']]
    assert offered() == [(2, True, True)]
    for copy in (better, extra):
        emu.store.set_trade_preference(identity(asdict(copy)), {'state': 'locked'})
        assert offered() == []
        emu.store.set_trade_preference(identity(asdict(copy)), {'state': 'auto'})
    assert offered() == [(2, True, True)]


def test_a_gen1_offer_gains_what_the_receivers_pc_keeps_it_for(participant):  # noqa: F811
    emu, _, _ = participant
    inventory, pc_rated = gen1_game(emu)
    held_equal(inventory, lambda extra: pc_rated(extra), [case for case in GEN1_OFFERS if case[0] != 9])
    assert gain(inventory, offer(9, (0, 4, 4, 4, 4))) == Gain(100, 'New entry', (9,))


def test_a_gen1_pc_without_its_tables_rates_an_offer_as_it_rates_itself(participant, monkeypatch):  # noqa: F811
    from pokesim import investment
    from pokesim.rarity import RatingUnavailable

    def unavailable():
        raise RatingUnavailable('no tables')
    monkeypatch.setattr(investment, 'families', unavailable)
    emu, _, _ = participant
    inventory, pc_rated = gen1_game(emu)
    held_equal(inventory, lambda extra: pc_rated(extra), [(16, (0, 14, 14, 14, 14)), (19, (0, 9, 9, 9, 9))])


def boxed(species, position, dvs):
    return SimpleNamespace(species=species, egg=False, box=0, position=position, trainer_id=4321, dvs=dvs, level=20,
                           held_item=0, experience=8000, stat_exp=(0,) * 5)


def gen2_inventory(tmp_path, monkeypatch, data, held, owned, demand):
    from pokesim.gen2 import trading
    from pokesim.gen2.release import release_rated
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    s = SimpleNamespace(party=(), stored=tuple(held), items=(), active_box=0, box_counts=(15,) * 14, owned=owned)
    policy = SimpleNamespace(data=data, demand=demand, collection={}, in_league=lambda snap: False,
                             trade_preferences=lambda: {})
    policy.pc_rated = lambda snapshot, extra=(): release_rated(policy, snapshot, extra=extra)
    rows = [{'species': m.species, 'dex': m.species, 'box': m.box + 1, 'position': m.position + 1, 'level': m.level,
             'trainer_id': m.trainer_id, 'dvs': list(m.dvs), 'experience': m.experience} for m in held]
    monkeypatch.setattr(trading, 'live_status', lambda *args: {'version': 'gold', 'owned': sorted(owned), 'party': [],
                                                               'storage': {'pokemon': rows}})
    monkeypatch.setattr(trading, 'unlocked', lambda *args: False)
    monkeypatch.setattr(trading, 'Memory', lambda *args: None)
    monkeypatch.setattr(trading, 'offers', lambda *args, **kwargs: [])
    store = Store(tmp_path)
    try:
        emu = SimpleNamespace(snapshot=s, policy=policy, data=data, paused=False, manual_mode=False,
                              pb=SimpleNamespace(memory=b''), status=lambda: {'game': {}})
        owner = trading.Participant(SimpleNamespace(store=store, emulator=emu),
                                    SimpleNamespace(adventure_id='gold', generation=2))
        return owner.inventory(), lambda extra: policy.pc_rated(s, extra=extra)
    finally:
        store.close()


# Gold holds two Dratini, two Magikarp, Unown A and I and two Machop that linked adventures ask for.
# Dragonair is registered but not held and Dragonite is missing.
GEN2_HELD = [boxed(147, 0, (0, 6, 6, 6, 6)), boxed(147, 1, (0, 2, 2, 2, 2)), boxed(129, 2, (0, 10, 2, 2, 2)),
             boxed(129, 3, (0, 1, 1, 1, 1)), boxed(201, 4, (15, 9, 9, 9, 9)), boxed(201, 5, (3, 2, 2, 2, 2)),
             boxed(66, 6, (0, 2, 12, 12, 12)), boxed(66, 7, (0, 4, 4, 4, 4))]
# The Dratini and Magikarp rate apart by their Attack DV, which the DV total does not weigh. (0, 4, 4, 4, 4)
# gives Unown R, which Gold does not hold, and (0, 1, 1, 1, 1) gives A.
GEN2_OFFERS = [(147, (0, 0, 12, 12, 12)), (147, (0, 15, 6, 6, 6)), (129, (0, 0, 12, 12, 12)), (129, (0, 15, 3, 3, 3)),
               (201, (0, 4, 4, 4, 4)), (201, (0, 1, 1, 1, 1)), (148, (0, 9, 9, 9, 9)), (66, (0, 3, 3, 3, 3)),
               (66, (0, 13, 13, 13, 13))]


def test_a_gen2_offer_gains_what_the_receivers_pc_keeps_it_for(tmp_path, monkeypatch):
    data = gen2_game('gold')
    inventory, pc_rated = gen2_inventory(tmp_path, monkeypatch, data, GEN2_HELD, frozenset(range(1, 252)) - {149},
                                         {66: 2})
    held_equal(inventory, pc_rated, GEN2_OFFERS)


def test_an_inventory_from_before_the_rows_scores_as_it_did(tmp_path, monkeypatch):
    # Without the PC's rows a Gen II copy is rated by its DV total, so the high Attack Dratini is rarer.
    data = gen2_game('gold')
    inventory, pc_rated = gen2_inventory(tmp_path, monkeypatch, data, GEN2_HELD, frozenset(range(1, 252)), {})
    old = {key: value for key, value in inventory.items() if key != 'pc'}
    assert gain(old, offer(147, (0, 15, 6, 6, 6))) == Gain(5, 'Rarer')
    assert gain(inventory, offer(147, (0, 15, 6, 6, 6))) == Gain(0, 'Not rare enough')
