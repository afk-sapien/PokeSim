"""A status a cure in the bag clears is treated where the party stands in Gold, Silver and Crystal."""
import random
from dataclasses import replace
from types import SimpleNamespace

from tests.test_step_budget import gen2_mon

POISON, PARALYSIS = 8, 64


def snapshot(data, place, items, status=POISON, entries=0):
    from pokecore.gen2.ram import Snapshot
    rng = random.Random(7)
    lead = replace(gen2_mon(data, rng, 157, 40, (53, 15, 70, 98)), hp=140, status=status)
    party = (lead, gen2_mon(data, rng, 181, 38, (84, 86, 9, 113)))
    filler = tuple((item, 1) for item in sorted(data.item_attributes)
                   if item not in {data.items[name] for name, _ in items})[:entries]
    pocket = tuple((data.items[name], count) for name, count in items) + filler
    balls = ((data.items['POKE_BALL'], 10),)
    return Snapshot(
        frame=100, map=data.map_ids[place], x=3, y=5, player_name='GOLD', rival_name='SILVER', party=party,
        stored=(), box_counts=(0,) * 14, active_box=0, owned=frozenset({157, 181}), seen=frozenset({157, 181}),
        badges=0x3F, items=balls + pocket, pockets={'items': pocket, 'balls': balls, 'key': (), 'machines': ()},
        money=5000, coins=0, in_battle=0, enemy_species=0, enemy_level=0, enemy_hp=0, enemy_max_hp=0,
        trainer_class=0, battle_type=0, playtime=(10, 0, 0), hall_of_fame_count=0, event_flags=bytes([255] * 256),
        tiles=(' ' * 20,) * 18, objects=(), valid=True, data=data)


def policy_with_center(data, monkeypatch):
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.goal = Goal('route_34', 'Walk to Goldenrod City', 'ROUTE_34', 8, 6)
    mid = data.map_ids['GOLDENROD_POKECENTER_1F']
    nurse = next(obj for obj in data.maps[mid]['objects'] if obj['sprite'] == 'SPRITE_NURSE')
    monkeypatch.setattr(policy, 'center', lambda snapshot: (mid, nurse))
    return policy


def test_a_status_a_cure_in_the_bag_clears_sends_no_heal_walk(data, monkeypatch):
    policy = policy_with_center(data, monkeypatch)
    def healing(state):
        return policy.heal.offer(policy, state)[0]
    assert healing(snapshot(data, 'ROUTE_34', [('ANTIDOTE', 1)])) is None
    # A Full Restore is kept for the HP it restores, and an Antidote does not wake a sleeper.
    assert healing(snapshot(data, 'ROUTE_34', [('FULL_RESTORE', 3)])).key == 'heal'
    assert healing(snapshot(data, 'ROUTE_34', [('ANTIDOTE', 1)], status=2)).key == 'heal'


def preparing(data, monkeypatch):
    """A Cable Club preparation with the real policy, on a clear overworld screen, that walks when asked for a path."""
    from pokesim.gen2 import preparation
    from pokesim.gen2.policy import Action
    monkeypatch.setattr(preparation, 'update_world', lambda *args: None)
    monkeypatch.setattr(preparation, 'current_screen', lambda *args: 'overworld')
    monkeypatch.setattr(preparation, 'Memory', lambda *args: SimpleNamespace(byte=lambda name: 0))
    monkeypatch.setattr(preparation, 'selected', lambda snapshot, *args: ('party', 0, snapshot.party[0]))
    policy = policy_with_center(data, monkeypatch)
    monkeypatch.setattr(policy, 'walk', lambda snapshot, memory, path: Action('down', 8, 8))
    monkeypatch.setattr(policy.nav, 'collision', lambda *args: [])
    monkeypatch.setattr(policy.nav, 'observe', lambda *args: None)
    monkeypatch.setattr(policy.nav, 'toward', lambda *args, **kwargs: ['walk'])
    monkeypatch.setattr(policy.nav.regions, 'observe', lambda *args: None)
    emu = SimpleNamespace(policy=policy, data=data, frame=0, pb=SimpleNamespace(memory={}))
    return preparation.Preparation(emu, {'started_frame': 0, 'trade_key': 'k', 'manual': True})


def test_a_trade_uses_the_cure_in_the_bag_and_walks_on(data, monkeypatch):
    from pokesim.gen2.menus import Remedy
    control = preparing(data, monkeypatch)
    sick = snapshot(data, 'ROUTE_34', [('ANTIDOTE', 1)])
    # Only the lead's attacks are spent.
    sick = replace(sick, party=(replace(sick.party[0], pp=(0,) * 4), sick.party[1]))
    control.advance(sick)
    assert control.menu == Remedy(data.items['ANTIDOTE'], 0, 1)
    monkeypatch.setattr(Remedy, 'step', lambda self, snapshot, mem: None)
    well = replace(sick, items=(), party=(replace(sick.party[0], status=0), sick.party[1]))
    assert control.advance(well).button == 'down'
    assert control.emu.policy.mode == 'Prepare the Cable Club exchange'


def test_a_trade_backs_out_of_a_menu_that_is_still_opening(data, monkeypatch):
    # The trade begins with the Pack open. After B the start menu shows without its cursor for a moment, and A
    # there opens the Pack again.
    from pokesim.gen2 import preparation
    control = preparing(data, monkeypatch)
    well = snapshot(data, 'ROUTE_34', [], status=0)
    monkeypatch.setattr(preparation, 'Memory', lambda *args: SimpleNamespace(byte=lambda name: 255))
    pressed = {}
    for screen in ('bag', 'unknown', 'pause', 'dialogue'):
        monkeypatch.setattr(preparation, 'current_screen', lambda *args, screen=screen: screen)
        pressed[screen] = control.advance(well).button
    assert pressed == {'bag': 'b', 'unknown': 'b', 'pause': 'b', 'dialogue': 'a'}


def test_a_trade_goes_on_when_the_game_refuses_the_cure(data, monkeypatch):
    from pokesim.gen2.menus import Remedy
    control = preparing(data, monkeypatch)
    sick = snapshot(data, 'ROUTE_34', [('ANTIDOTE', 1)])
    control.advance(sick)
    assert isinstance(control.menu, Remedy)
    monkeypatch.setattr(Remedy, 'step', lambda self, snapshot, mem: None)
    assert control.advance(sick).button == 'down'
    assert control.menu is None
    assert control.emu.policy.mode == 'Prepare the Cable Club exchange'


def test_a_trade_with_a_status_the_bag_does_not_cure_still_goes_to_the_nurse(data, monkeypatch):
    control = preparing(data, monkeypatch)
    sick = snapshot(data, 'ROUTE_34', [])
    assert control.advance(sick).button == 'down'
    assert control.emu.policy.mode == 'Heal the party before the Cable Club exchange'
    # With no nurse in reach the trade goes on, since a status keeps nobody from the Cable Club.
    monkeypatch.setattr(control.emu.policy, 'center', lambda snapshot: None)
    assert control.advance(sick).button == 'down'
    assert control.emu.policy.mode == 'Prepare the Cable Club exchange'


def test_the_field_cure_is_the_cheapest_cure_and_keeps_full_restores(data, monkeypatch):
    from pokesim.gen2.menus import Remedy
    policy = policy_with_center(data, monkeypatch)
    bag = [('FULL_RESTORE', 3), ('FULL_HEAL', 1), ('ANTIDOTE', 2)]
    assert policy.field_cure(snapshot(data, 'ROUTE_34', bag))
    assert policy.menu == Remedy(data.items['ANTIDOTE'], 0, 2)
    assert policy.field_cure(snapshot(data, 'ROUTE_34', bag, status=PARALYSIS))
    assert policy.menu == Remedy(data.items['FULL_HEAL'], 0, 1)
    assert not policy.field_cure(snapshot(data, 'ROUTE_34', [('FULL_RESTORE', 3)]))


def test_a_mart_adds_cures_to_a_bag_without_any(data, monkeypatch):
    from pokesim.gen2 import ledger
    policy = policy_with_center(data, monkeypatch)
    mart = next(entry['constant'] for entry in data.maps.values()
                if any(data.items['ANTIDOTE'] in shop['items'] for shop in entry['shops']))

    def cures(place, items, entries=0):
        return [row for row in ledger.supplies(policy, snapshot(data, place, items, entries=entries))
                if row[0] == 'cures']
    assert cures(mart, [('POTION', 3)]) == [('cures', ('ANTIDOTE', 'FULL_HEAL'), 2)]
    # No trip is made for cures alone, a cure already in the bag is enough, and a full pocket takes none.
    assert cures('ROUTE_34', [('POTION', 3)]) == []
    assert cures(mart, [('BURN_HEAL', 1)]) == []
    assert cures(mart, [('POTION', 3)], entries=19) == []


def test_a_cure_leaves_free_the_entry_a_champion_plan_needs(data, monkeypatch):
    # At 18 entries a cure would take the room the planned item needs (champion_shop.POCKET_ROOM).
    from pokesim.gen2 import champion_shop, ledger
    policy = policy_with_center(data, monkeypatch)
    mart = next(entry['constant'] for entry in data.maps.values()
                if any(data.items['ANTIDOTE'] in shop['items'] for shop in entry['shops']))
    elixir, tm = data.items['MAX_ELIXER'], min(champion_shop.limited_tms(data))
    skip = {data.items[name] for name, _ in ledger.CURES} | {elixir}
    plain = tuple((item, 1) for item in sorted(data.item_attributes)
                  if item not in skip and data.item_attributes[item].get('pocket') == 'ITEM')

    def cures(entries, plan=None):
        at = snapshot(data, mart, [])
        at = replace(at, items=at.pockets['balls'] + plain[:entries],
                     pockets={**at.pockets, 'items': plain[:entries]})
        policy.collection.pop(champion_shop.PLAN, None)
        if plan:
            policy.collection[champion_shop.PLAN] = plan
        return [row for row in ledger.supplies(policy, at) if row[0] == 'cures']
    row = [('cures', ('ANTIDOTE', 'FULL_HEAL'), 2)]
    plan = {'item': elixir, 'target': 0, 'quantity': 1, 'bought': None}
    assert cures(18) == row
    assert cures(18, plan) == []
    # Room for both, a plan already bought, and a TM, which goes in its own pocket, keep the cure.
    assert cures(17, plan) == row
    assert cures(18, dict(plan, bought=True)) == row
    assert cures(18, dict(plan, item=tm)) == row


def test_a_mart_counter_with_no_clerk_adds_no_cures(data, monkeypatch):
    # Mahogany Mart's second counter sells Antidotes, and its clerk is away until the hideout is cleared.
    from pokesim.gen2 import ledger
    policy = policy_with_center(data, monkeypatch)

    def cures(*events):
        flags = bytearray(256)
        for name in events:
            flags[data.events[name] // 8] |= 1 << data.events[name] % 8
        at = replace(snapshot(data, 'MAHOGANY_MART_1F', [('POTION', 3)]), event_flags=bytes(flags))
        return [row for row in ledger.supplies(policy, at) if row[0] == 'cures']
    assert cures('EVENT_MAHOGANY_MART_OWNERS') == []
    assert cures('EVENT_TEAM_ROCKET_BASE_POPULATION') == [('cures', ('ANTIDOTE', 'FULL_HEAL'), 2)]
