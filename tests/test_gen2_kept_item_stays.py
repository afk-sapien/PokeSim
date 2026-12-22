"""A Pokémon holding an item the save must keep leaves by no path until the item is off (ledger.kept_item).

The paths are an automatic Cable Club trade (its offer and its walk), a manual trade, a Cable Club
session, the Time Capsule and every release. A manual trade the owner chose takes the item off and goes on.
"""
import ast
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim.gen2 import preparation, release, timecapsule, trading
from pokesim.gen2.ledger import kept_item, pocket, wanted_items
from pokesim.gen2.menus import Release, Take
from pokesim.gen2.policy.storage import StoragePart


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    from pokesim.gen2.data import GameData
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def plain_species(data):
    """A species that evolves by no trade and that no Day Care plan keeps home."""
    from pokecore.gen2.breeding import breeding_stock
    return next(species for species, entry in sorted(data.species.items())
                if not entry['evolutions'] and species not in breeding_stock(data, [species]))


def trade_item_species(data):
    """A species that evolves on a trade while it holds an item, and that item."""
    return next((species, data.items[evolution['requirements'][0]]) for species, entry in sorted(data.species.items())
                for evolution in entry['evolutions']
                if evolution['method'] == 'trade' and evolution['requirements'][0] in data.items)


def mon(species, held=0, box=None, position=None, **extra):
    return SimpleNamespace(**{'species': species, 'held_item': held, 'egg': False, 'level': 30, 'hp': 50, 'status': 0,
                              'moves': (33,), 'box': box, 'position': position, 'trainer_id': 1, 'dvs': (9, 9, 9, 9, 9),
                              'experience': 1000, 'stat_exp': (0,) * 5, 'nick': '', **extra})


def state(data, party=(), stored=(), bag=(), balls=(), **extra):
    """A snapshot with ``bag`` as the items pocket and ``balls`` as the balls pocket, (item, count) pairs."""
    bag = tuple(bag)
    return SimpleNamespace(**{'party': tuple(party), 'stored': tuple(stored), 'pockets': {'items': bag, 'balls': tuple(balls)},
                              'items': bag, 'box_counts': (1,) + (0,) * 13, 'active_box': 0, 'in_battle': False,
                              'text': '', 'tiles': [''] * 18, 'badges': 0, 'x': 3, 'y': 3, **extra})


def test_a_kept_item_is_one_a_plan_wants_with_no_other_copy(real_data):
    share, egg = real_data.items['EXP_SHARE'], real_data.items['LUCKY_EGG']
    assert {share, egg} <= wanted_items(real_data)
    species = plain_species(real_data)
    holder = mon(species, share)
    assert kept_item(real_data, state(real_data, party=(holder,)), holder) == share
    # Another copy in the bag or on another Pokémon stays in the save, the rule box_units releases by.
    assert kept_item(real_data, state(real_data, party=(holder,), bag=((share, 1),)), holder) is None
    other = mon(species, share, box=0, position=0)
    assert kept_item(real_data, state(real_data, party=(holder,), stored=(other,)), holder) is None
    # An item no plan wants may go with its holder.
    unwanted = next(item for item, attributes in sorted(real_data.item_attributes.items())
                    if attributes.get('pocket') == 'ITEM' and item not in wanted_items(real_data))
    loose = mon(species, unwanted)
    assert kept_item(real_data, state(real_data, party=(loose,)), loose) is None
    # A trade spends the item its own species evolves by, so only a trade lets that one go.
    evolver, item = trade_item_species(real_data)
    carrier = mon(evolver, item)
    snapshot = state(real_data, party=(carrier,))
    assert kept_item(real_data, snapshot, carrier, trade=True) is None
    assert kept_item(real_data, snapshot, carrier) == item


def test_a_bag_copy_is_read_from_the_pocket_the_item_belongs_to(real_data):
    ball = next(item for item in sorted(wanted_items(real_data)) if pocket(real_data, item) == 'balls')
    holder = mon(plain_species(real_data), ball, box=0, position=0)
    assert kept_item(real_data, state(real_data, stored=(holder,)), holder) == ball
    assert kept_item(real_data, state(real_data, stored=(holder,), balls=((ball, 1),)), holder) is None


def test_an_automatic_offer_skips_a_boxed_pokemon_holding_the_only_lucky_egg(real_data, monkeypatch):
    monkeypatch.setattr(trading, 'compatible', lambda mon, data: True)
    egg = real_data.items['LUCKY_EGG']
    species = plain_species(real_data)
    boxed = mon(species, egg, box=0, position=0)
    row = {'species': species, 'box': 1, 'position': 1, 'trade_key': 'k', 'held_item': egg, 'dvs': [9] * 5,
           'shiny': False, 'stat_exp': [0] * 5, 'trade_preference': 'auto'}
    payload = {'party': [], 'storage': {'pokemon': [row]}}
    policy = SimpleNamespace(collection={}, in_league=lambda snapshot: False)

    def offered(bag):
        emu = SimpleNamespace(snapshot=state(real_data, stored=(boxed,), bag=bag), policy=policy, data=real_data)
        return [offer['trade_key'] for offer in trading.offers(emu, payload)]

    assert offered(()) == []
    # With a second Lucky Egg in the bag the save keeps one, so the holder may be offered.
    assert offered(((egg, 1),)) == ['k']


def full_pocket(data, keep):
    """An items pocket with no free entry and no copy of ``keep``."""
    return tuple((item, 1) for item, attributes in sorted(data.item_attributes.items())
                 if attributes.get('pocket') == 'ITEM' and item != keep)[:20]


def test_an_offer_is_no_time_capsule_match_when_its_kept_item_cannot_come_off(real_data, monkeypatch):
    # A trade spends the item the species evolves by, but the Time Capsule walk takes it off and needs room.
    monkeypatch.setattr(trading, 'compatible', lambda mon, data: True)
    evolver, item = trade_item_species(real_data)
    boxed = mon(evolver, item, box=0, position=0)
    row = {'species': evolver, 'box': 1, 'position': 1, 'trade_key': 'k', 'held_item': item, 'dvs': [9] * 5,
           'shiny': False, 'stat_exp': [0] * 5, 'trade_preference': 'offered'}
    payload = {'party': [], 'storage': {'pokemon': [row]}}
    policy = SimpleNamespace(collection={}, in_league=lambda snapshot: False)

    def capsule(bag):
        emu = SimpleNamespace(snapshot=state(real_data, stored=(boxed,), bag=bag), policy=policy, data=real_data)
        return [offer['time_capsule_compatible'] for offer in trading.offers(emu, payload)]

    assert capsule(()) == [True]
    # The Cable Club offer stands, since that trade spends the item.
    assert capsule(full_pocket(real_data, item)) == [False]


def test_the_peer_planner_counts_no_holder_the_offers_skip_as_a_copy_that_could_travel(real_data):
    from pokecore.gen2.breeding import single_source
    from pokesim.gen2.training import requested
    egg = real_data.items['LUCKY_EGG']
    species = next(species for species in sorted(real_data.species) if species not in single_source(real_data))
    holder, source = mon(species, egg, box=0, position=0, shiny=False), mon(species, shiny=False)
    policy = SimpleNamespace(data=real_data)
    # The only boxed copy holds the only Lucky Egg, so no copy here travels and a peer needs a new one.
    assert requested(policy, state(real_data, stored=(holder,)), {species: 1}, species, source=source)
    # With a second Lucky Egg in the bag the holder may be offered, so it is the copy that travels.
    assert not requested(policy, state(real_data, stored=(holder,), bag=((egg, 1),)), {species: 1}, species, source=source)


def preparing(real_data, monkeypatch, party, slot, **saved):
    """A preparation one step from the Cable Club with ``party[slot]`` chosen, walking while nothing is held."""
    monkeypatch.setattr(preparation, 'update_world', lambda *args: None)
    monkeypatch.setattr(preparation, 'current_screen', lambda *args: 'overworld')
    monkeypatch.setattr(preparation, 'Memory', lambda *args: SimpleNamespace(
        byte=lambda name: 4 if name == 'wPlayerDirection' else 0))
    monkeypatch.setattr(timecapsule, 'compatible', lambda mon, data: True)
    monkeypatch.setattr(preparation, 'selected', lambda *args: ('party', slot, party[slot]))
    policy = SimpleNamespace(in_league=lambda snapshot: False, mode=None, menu=None, on_restore=lambda: None,
        walk=lambda snapshot, memory, path: SimpleNamespace(button='down'),
        nav=SimpleNamespace(observe=lambda snapshot: None, collision=lambda *args: [],
            toward=lambda *args, **kwargs: ['walk'], regions=SimpleNamespace(observe=lambda *args: None)))
    emu = SimpleNamespace(policy=policy, data=real_data, frame=0, pb=SimpleNamespace(memory={}), preparation=None,
                          store=SimpleNamespace(set=lambda *args: None, trade_preferences=lambda: {}))
    return preparation.Preparation(emu, {'started_frame': 0, 'trade_key': 'k', **saved})


def test_an_automatic_trade_takes_a_kept_item_off_on_the_walk(real_data, monkeypatch):
    # The offer was boxed and empty handed, and the withdrawn copy holds the only Lucky Egg on the walk.
    egg = real_data.items['LUCKY_EGG']
    species = plain_species(real_data)
    party = (mon(species), mon(species, egg))
    controller = preparing(real_data, monkeypatch, party, 1)
    snapshot = state(real_data, party=party, map=real_data.map_ids['VIOLET_POKECENTER_1F'])
    controller.advance(snapshot)
    assert isinstance(controller.menu, Take) and controller.menu.slot == 1


def test_a_manual_trade_takes_the_kept_item_off_and_goes_on(real_data, monkeypatch):
    share = real_data.items['EXP_SHARE']
    species = plain_species(real_data)
    party = (mon(species), mon(species, share))
    controller = preparing(real_data, monkeypatch, party, 1, manual=True)
    snapshot = state(real_data, party=party, map=real_data.map_ids['VIOLET_POKECENTER_1F'])
    controller.advance(snapshot)
    assert isinstance(controller.menu, Take) and controller.menu.slot == 1
    # Once the share is in the bag, the owner's trade walks on to the Cable Club.
    controller.menu = None
    off = (party[0], mon(species))
    walking = state(real_data, party=off, bag=((share, 1),), map=snapshot.map)
    assert controller.advance(walking).button == 'down'
    assert controller.menu is None and controller.emu.policy.mode == 'Prepare the Cable Club exchange'


def test_a_trade_with_no_bag_room_for_the_kept_item_fails_and_says_why(real_data, monkeypatch):
    share = real_data.items['EXP_SHARE']
    species = plain_species(real_data)
    party = (mon(species), mon(species, share))
    controller = preparing(real_data, monkeypatch, party, 1, manual=True)
    full = tuple((item, 1) for item, attributes in sorted(real_data.item_attributes.items())
                 if attributes.get('pocket') == 'ITEM' and item != share)[:20]
    snapshot = state(real_data, party=party, bag=full, map=real_data.map_ids['VIOLET_POKECENTER_1F'])
    controller.step(snapshot)
    assert controller.state['phase'] == 'failed' and 'bag' in controller.state['error']
    assert not isinstance(controller.menu, Take)


@pytest.mark.parametrize('kind', ['cable_session', 'cable_trade'])
def test_a_full_bag_stop_tells_the_owner_to_free_a_bag_slot(real_data, monkeypatch, kind):
    # The stop read as the generic "could not finish safely", which gave the owner nothing to do.
    from pokesim.app.coordinator import Coordinator
    share = real_data.items['EXP_SHARE']
    species = plain_species(real_data)
    party = (mon(species), mon(species, share))
    if kind == 'cable_session':
        controller = preparing(real_data, monkeypatch, party, 0, manual=True, session=True, trade_key=None)
    else:
        controller = preparing(real_data, monkeypatch, party, 1, manual=True)
    full = tuple((item, 1) for item, attributes in sorted(real_data.item_attributes.items())
                 if attributes.get('pocket') == 'ITEM' and item != share)[:20]
    controller.step(state(real_data, party=party, bag=full, map=real_data.map_ids['VIOLET_POKECENTER_1F']))
    assert controller.state['phase'] == 'failed'
    row = {'plan': {'kind': kind}, 'error': controller.state['error'] + ' (adventure ' + 'a' * 32 + ')'}
    reason = Coordinator._generic_failure_reason(row)
    assert reason.startswith('An adventure') and 'free a bag slot' in reason


def test_a_time_capsule_trade_takes_off_even_the_item_a_trade_would_spend(real_data, monkeypatch):
    # Nothing evolves through the Time Capsule, so the held item would only leave the save.
    evolver, item = trade_item_species(real_data)
    party = (mon(plain_species(real_data)), mon(evolver, item))
    controller = preparing(real_data, monkeypatch, party, 1, manual=True, time_capsule=True)
    snapshot = state(real_data, party=party, map=real_data.map_ids['VIOLET_POKECENTER_1F'])
    controller.advance(snapshot)
    assert isinstance(controller.menu, Take) and controller.menu.slot == 1
    # A Cable Club trade spends it on the evolution, so that walk goes on with the item held.
    cable = preparing(real_data, monkeypatch, party, 1, manual=True)
    assert cable.advance(snapshot).button == 'down' and cable.menu is None


def test_a_cable_club_session_takes_kept_items_off_every_party_member(real_data, monkeypatch):
    share = real_data.items['EXP_SHARE']
    species = plain_species(real_data)
    party = (mon(species), mon(species), mon(species, share))
    controller = preparing(real_data, monkeypatch, party, 0, manual=True, session=True, trade_key=None)
    snapshot = state(real_data, party=party, map=real_data.map_ids['VIOLET_POKECENTER_1F'])
    controller.advance(snapshot)
    assert isinstance(controller.menu, Take) and controller.menu.slot == 2


def test_a_session_counts_a_copy_on_another_member_as_leaving(real_data, monkeypatch):
    # The owner may send both holders in two exchanges, so neither copy stays in the save.
    share = real_data.items['EXP_SHARE']
    species = plain_species(real_data)
    party = (mon(species), mon(species, share), mon(species, share))
    controller = preparing(real_data, monkeypatch, party, 0, manual=True, session=True, trade_key=None)
    snapshot = state(real_data, party=party, map=real_data.map_ids['VIOLET_POKECENTER_1F'])
    controller.advance(snapshot)
    assert isinstance(controller.menu, Take) and controller.menu.slot == 1
    # Once one copy is in the bag, the other holder may go and the session walks on.
    controller.menu = None
    off = state(real_data, party=(party[0], mon(species), party[2]), bag=((share, 1),), map=snapshot.map)
    assert controller.advance(off).button == 'down' and controller.menu is None
    # A copy on a boxed Pokémon stays home, so both holders may go as they are.
    home = preparing(real_data, monkeypatch, party, 0, manual=True, session=True, trade_key=None)
    boxed = state(real_data, party=party, stored=(mon(species, share, box=0, position=0),), map=snapshot.map)
    assert home.advance(boxed).button == 'down' and home.menu is None


def rated(record, score):
    entry = SimpleNamespace(slot=(record.box, record.position), record=record, requested='', dvs=record.dvs,
                            experience=record.experience, level=record.level)
    return SimpleNamespace(entry=entry, status='spare', reason='Spare', score=score, rarity=1, parts=[])


def test_no_release_takes_a_pokemon_holding_a_kept_item(real_data, monkeypatch):
    share = real_data.items['EXP_SHARE']
    species = plain_species(real_data)
    holder, spare = mon(species, share, box=0, position=0), mon(species, box=0, position=1)
    rows = [rated(holder, 0), rated(spare, 5)]
    snapshot = state(real_data, stored=(holder, spare), box_counts=(20,) * 14)
    policy = SimpleNamespace(data=real_data, pc_rated=lambda snapshot: rows)
    assert not release.may_release(policy, snapshot, 0, 0)
    assert release.may_release(policy, snapshot, 0, 1)
    # A trade that must free a box slot passes the holder by and lets the next spare go.
    monkeypatch.setattr(release, 'release_rated', lambda *args, **kwargs: rows)
    storage = SimpleNamespace(data=real_data, trade_preferences=lambda: {}, allowed=lambda task, snapshot: True)
    assert StoragePart.trade_spare(storage, snapshot) is spare
    emu = SimpleNamespace(policy=SimpleNamespace(trade_spare=lambda *args: StoragePart.trade_spare(storage, snapshot),
                                                 pc_rated=policy.pc_rated, data=real_data))
    room = preparation.Preparation(emu, {}).make_room(snapshot)
    assert room == Release(0, 1, [spare.species, spare.trainer_id, list(spare.dvs)])


# Every place a Pokémon can leave the save: a release (the Release task and the machine it builds), an NPC
# trade (npc_trades.Trade) and a Cable Club or Time Capsule exchange, which starts once a preparation is
# 'ready'. Each names the check that guards it, and a new place fails here until it is listed with one.
ROOT = Path(__file__).resolve().parents[1] / 'pokesim'
LEAVES = {
    ('gen2/teams.py', 'arrive', 'Release'): 'policy menu',
    ('gen2/training.py', 'arrive', 'Release'): 'policy menu',
    ('gen2/ledger.py', 'unequip_step', 'Release'): 'policy menu',
    ('gen2/ledger.py', 'release_step', 'Release'): 'policy menu',
    ('gen2/preparation.py', 'Preparation.make_room', 'Release'): 'make room',
    ('gen2/menus.py', 'Release.build', 'ReleasePokemon'): 'policy menu',
    ('gen2/npc_trades.py', 'hand_over', 'Trade'): 'npc trade',
    ('gen2/preparation.py', 'Preparation.advance', 'ready'): 'preparation',
    # Only the refused-shortcut key of a release, no press.
    ('gen2/policy/storage.py', 'StoragePart.trade_spare', 'Release'): 'no press',
    ('gen2/ledger.py', 'storage_unit', 'Release'): 'no press',
    # A catch rule's source kind, not a Pokémon.
    ('policies/kinds.py', '', 'Trade'): 'no press',
    # Red, Blue and Yellow have no held items.
    ('policies/strategic.py', 'StrategicPolicy._request', 'ReleasePokemon'): 'gen1',
    ('runtime/preparation.py', 'Preparation._step', 'ready'): 'gen1',
}
# Where each guard calls its check: (file, function, the call it makes).
GUARDS = {
    'policy menu': [('gen2/policy/menus.py', 'MenuPart.menu_step', 'may_release'),
                    ('gen2/release.py', 'may_release', 'kept_item')],
    'make room': [('gen2/preparation.py', 'Preparation.make_room', 'may_release'),
                  ('gen2/policy/storage.py', 'StoragePart.trade_spare', 'kept_item'),
                  ('gen2/release.py', 'may_release', 'kept_item')],
    'preparation': [('gen2/preparation.py', 'Preparation.advance', 'kept_take'),
                    ('gen2/preparation.py', 'Preparation.kept_take', 'kept_item'),
                    ('gen2/trading.py', 'offers', 'kept_item')],
}


def scopes(tree):
    """Each node of ``tree`` with the dotted name of the function it sits in, '' at module level."""
    def visit(node, scope):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                yield from visit(child, f'{scope}.{child.name}' if scope else child.name)
            else:
                yield child, scope
                yield from visit(child, scope)
    return visit(tree, '')


def leaves():
    found = set()
    for path in sorted(ROOT.rglob('*.py')):
        name = path.relative_to(ROOT).as_posix()
        for node, scope in scopes(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Call):
                func = node.func
                called = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ''
                if called in ('Release', 'ReleasePokemon', 'Trade'):
                    found.add((name, scope, called))
                if any(word.arg == 'phase' and getattr(word.value, 'value', None) == 'ready' for word in node.keywords):
                    found.add((name, scope, 'ready'))
            elif (isinstance(node, ast.Assign) and getattr(node.value, 'value', None) == 'ready'
                  and any(isinstance(target, ast.Subscript) and getattr(target.slice, 'value', None) == 'phase'
                          for target in node.targets)):
                found.add((name, scope, 'ready'))
    return found


def calls(name, function, callee):
    tree = ast.parse((ROOT / name).read_text(encoding='utf-8'))
    return any(scope == function or scope.startswith(function + '.')
               for node, scope in scopes(tree)
               if isinstance(node, ast.Call) and callee in (getattr(node.func, 'id', None), getattr(node.func, 'attr', None)))


def test_every_way_a_pokemon_leaves_is_listed_with_its_check():
    assert leaves() == set(LEAVES)
    for guard in set(LEAVES.values()) & set(GUARDS):
        for name, function, callee in GUARDS[guard]:
            assert calls(name, function, callee), f'{name} {function} does not call {callee}'
    # An NPC trade takes the item off before it hands the Pokémon over.
    source = (ROOT / 'gen2/npc_trades.py').read_text(encoding='utf-8')
    assert 'Take(slot, pokemon_key(mon)) if mon.held_item else Trade(slot' in ast.get_source_segment(source, next(
        node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef) and node.name == 'hand_over'))
