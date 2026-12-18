"""A copy a rung withdraws from the PC for its own work stays that rung's until the work ends.

A Gold replay took a boxed Krabby out for Tim's trade, since the party Krabby was the only one that
knew Cut. In the party the withdrawn copy was a spare to the peer store, which boxed it again, and the
trade fetched it back, 8 times in 20,000 frames.
"""
from types import SimpleNamespace

from pokesim.gen2 import breeding, npc_trades, quests
from pokesim.gen2.breeding import carried, hatch_spares
from pokesim.gen2.menus import Storage
from pokesim.gen2.npc_trades import TRADES, candidate, guarded, kept
from pokesim.gen2.training import identity

TIM = TRADES['gold'][2]
CUT, TACKLE = 15, 33
LEAF_SHOW = [43, 'EVENT_GOT_LEAF_STONE_FROM_BILLS_GRANDPA']


def dvs(attack, defense, speed, special):
    """Five DVs with the HP DV the game derives."""
    hp = (attack & 1) << 3 | (defense & 1) << 2 | (speed & 1) << 1 | special & 1
    return hp, attack, defense, speed, special


def mon(species, level, values, *, moves=(TACKLE,), box=None, position=None):
    return SimpleNamespace(species=species, level=level, box=box, position=position, held_item=0, moves=list(moves),
                           gender='Male', egg=False, trainer_id=1, dvs=values, stat_exp=(0,) * 5)


def policy(key, **collection):
    data = SimpleNamespace(symbols={'wTradeFlags': [0, 0]}, game='gold', items={'EXP_SHARE': 57},
                           species={n: {'name': n, 'machines': ()} for n in range(252)})
    return SimpleNamespace(data=data, demand={}, collection=collection, goal=SimpleNamespace(key=key, map_name='X'),
                           menu=None, decisions=0, monitor_tables={}, clock=0, allowed=lambda task, snapshot: True,
                           person=lambda snapshot, key, *rest: key, storage_goal=lambda snapshot: None)


def view(party, stored=()):
    return SimpleNamespace(party=tuple(party), stored=tuple(stored), active_box=0, owned=frozenset(),
                           box_counts=[len(stored)] + [0] * 13, event=lambda flag: True)


def withdrawn(copy):
    return SimpleNamespace(**{**vars(copy), 'box': None, 'position': None})


LEAD = mon(155, 30, dvs(1, 2, 3, 4))


def trade_copy(monkeypatch):
    """The trade's withdraw of a boxed Krabby beside a party Krabby that is the only Cut user, and the party after."""
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    cutter = mon(98, 20, dvs(5, 6, 7, 8), moves=(CUT,))
    boxed = mon(98, 12, dvs(9, 6, 7, 8), box=0, position=3)
    run = policy('collection_npc_trade_pc', npc_trade=TIM.index)
    assert npc_trades.arrive(run, view((LEAD, cutter), (boxed,))) == 'a'
    assert run.menu == Storage('WITHDRAW', 3, 2)
    copy = withdrawn(boxed)
    return run, view((LEAD, cutter, copy)), cutter, copy


def test_a_copy_withdrawn_for_a_trade_stays_until_the_trade(monkeypatch):
    run, party, cutter, copy = trade_copy(monkeypatch)
    # The peer store and the hatching trip leave it, every other deposit takes it last, and the trade still
    # gives it.
    assert hatch_spares(run, party) == []
    assert carried(run, party, copy) and not carried(run, party, cutter)
    assert candidate(run.data, party, TIM, kept(run)) is copy
    assert npc_trades.journey(run, party, SimpleNamespace(memory=b''), lambda key, *rest: key) == 'collection_npc_trade'


def test_a_deposit_ranking_by_carried_takes_the_trade_copy_last(monkeypatch):
    run, party, _, _ = trade_copy(monkeypatch)
    # A gift's room visit is one of the deposits that rank by carried. It boxes the other Krabby.
    run.goal = SimpleNamespace(key='collection_gift_room', map_name='X')
    assert quests.arrive(run, party) == 'a'
    assert run.menu == Storage('DEPOSIT', 1, 3)


def test_the_trade_copy_is_a_spare_again_once_no_trade_needs_it(monkeypatch):
    run, party, _, copy = trade_copy(monkeypatch)
    # The cartridge set Tim's flag, so no trade is left to make, and the copy may go back.
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 1 << TIM.index)
    assert npc_trades.journey(run, party, SimpleNamespace(memory=b''), lambda key, *rest: key) is None
    assert hatch_spares(run, party) == [2]
    assert not carried(run, party, copy)


def test_a_copy_withdrawn_to_show_bills_grandfather_stays_until_the_show():
    boxed = mon(43, 10, dvs(5, 6, 7, 8), box=0, position=0)
    run = policy('collection_stone_pc', stone_show=list(LEAF_SHOW))
    assert quests.arrive(run, view((LEAD,), (boxed,))) == 'a'
    assert run.menu == Storage('WITHDRAW', 0, 1)
    copy = withdrawn(boxed)
    party = view((LEAD, copy))
    assert hatch_spares(run, party) == []
    assert carried(run, party, copy)
    # Every stone is got, so the show is over and the copy may go back.
    assert quests.stones(run, party, None) is None
    assert hatch_spares(run, party) == [1]
    assert not carried(run, party, copy)


def test_the_roaming_sleeper_stays_out_of_a_hatching_swap_only_while_a_beast_roams():
    """The roaming search keeps its sleeper while a beast it is for still roams. Once every beast is caught the
    search never runs again to clear its record, so the record keeps no one."""
    sleeper = mon(5, 20, dvs(5, 6, 7, 8))
    run = policy('collection_hatch', roam_lead=identity(sleeper))
    run.returned, run.data.maps = set(), {0: {}}
    party = view((LEAD, sleeper))
    party.roamers = ({'species': 243, 'map': 0},)
    assert hatch_spares(run, party) == []
    party.roamers = ()
    assert hatch_spares(run, party) == [1]


DITTO, EEVEE = 132, 133


def breeding_partner(**changes):
    """A Ditto the breeding errand withdrew for its Day Care project, beside the lead and a higher level spare."""
    parent = mon(DITTO, 10, dvs(5, 6, 7, 8))
    spare = mon(EEVEE, 30, dvs(9, 6, 7, 8))
    project = {'target': EEVEE, 'parents': [identity(parent), [1, list(dvs(1, 1, 1, 1))]], 'species': [DITTO, EEVEE]}
    collection = {'breeding': project, 'breed_withdraw': identity(parent), 'breed_withdraw_species': DITTO}
    run = policy('collection_gift_room', **{**collection, **changes})
    return run, view((LEAD, parent, spare)), parent


def test_a_parent_withdrawn_for_the_day_care_stays_through_a_gift_room_deposit():
    run, party, parent = breeding_partner()
    assert carried(run, party, parent)
    assert quests.arrive(run, party) == 'a'
    assert run.menu == Storage('DEPOSIT', 2, 3)


def test_the_withdrawn_parent_is_a_spare_again_once_the_project_ends():
    # The project ended, here when the errand found nothing the PC could take, so the parent may go back.
    run, party, parent = breeding_partner()
    assert breeding.make_room(run, view((LEAD, parent)), None, 'Make room', run.collection['breeding']) is None
    assert run.collection['breeding'] is None
    assert not carried(run, party, parent)
    assert quests.arrive(run, party) == 'a'
    assert run.menu == Storage('DEPOSIT', 1, 3)


def test_a_copy_with_the_parents_trainer_and_dvs_but_another_species_is_a_spare():
    # Trainer ID and DVs alone are not unique (breeding.member), so the claim also names the species withdrawn.
    run, party, parent = breeding_partner()
    twin = mon(EEVEE, 10, parent.dvs)
    party = view((LEAD, twin, party.party[2]))
    assert not carried(run, party, twin)
    assert quests.arrive(run, party) == 'a'
    assert run.menu == Storage('DEPOSIT', 1, 3)


def test_a_saved_withdrawal_from_an_older_project_claims_nothing():
    stale = {'target': EEVEE, 'parents': [[1, list(dvs(2, 2, 2, 2))], [1, list(dvs(1, 1, 1, 1))]],
             'species': [DITTO, EEVEE]}
    run, party, parent = breeding_partner(breeding=stale)
    assert not carried(run, party, parent)
    assert 1 in hatch_spares(run, party)


def test_a_lookalike_of_a_day_care_parent_from_another_family_is_no_partner_in_any_pc_decision():
    # The plan's partners carry the species, so the hatching trip and the NPC trades see the same copy
    # the claim does (breeding.carried).
    run, party, parent = breeding_partner()
    twin = mon(EEVEE, 10, parent.dvs)
    party = view((LEAD, twin, party.party[2]))
    assert hatch_spares(run, party) == [1, 2]
    assert not guarded(twin, kept(run))
    assert guarded(parent, kept(run))


def test_the_trainee_stays_through_its_evolution_but_a_lookalike_of_another_family_does_not():
    KRABBY, KINGLER = 98, 99
    values = dvs(5, 6, 7, 8)
    run = policy('collection_hatch', training={'identity': [1, list(values)], 'species': KRABBY})
    evolved, twin = mon(KINGLER, 30, values), mon(EEVEE, 10, values)
    assert hatch_spares(run, view((LEAD, evolved, twin))) == [2]


def test_a_withdrawn_copy_claims_no_lookalike_of_another_family(monkeypatch):
    run, party, cutter, copy = trade_copy(monkeypatch)
    twin = mon(EEVEE, 12, copy.dvs)
    assert not carried(run, view((LEAD, cutter, twin)), twin)
    assert carried(run, party, copy)
    # A claim saved before claims named the species holds any copy with its trainer and DVs.
    run.collection.pop('npc_trade_withdraw_species')
    assert carried(run, view((LEAD, cutter, twin)), twin)
    boxed = mon(43, 10, dvs(5, 6, 7, 8), box=0, position=0)
    run = policy('collection_stone_pc', stone_show=list(LEAF_SHOW))
    assert quests.arrive(run, view((LEAD,), (boxed,))) == 'a'
    twin = mon(EEVEE, 10, boxed.dvs)
    assert not carried(run, view((LEAD, twin)), twin)
    assert carried(run, view((LEAD, withdrawn(boxed))), withdrawn(boxed))
