"""What an adventure's inventory says it can spare, and which copies a trade may give."""
from pokesim.broker import inventory, routine
from pokesim.policies.team import spare_copies
from pokesim.ram import DEX_NAMES, W_BOX_COUNT, W_CURRENT_BOX, read_stored_pokemon
from pokesim.strategy_data import SPECIES
from pokesim.web.pokedex import live_status
from test_box_capacity import full_box
from test_strategy import mon

DEX_TO_SPECIES = {data['dex']: sid for sid, data in SPECIES.items()}
BULBASAUR, PIDGEY, RATTATA, ZUBAT, KADABRA = 1, 16, 19, 41, 64
MACHOKE, HAUNTER, MAGIKARP, VENUSAUR = 67, 93, 129, 3


def boxed(dex, level, box=1, nick=''):
    """One storage entry in the shape /api/pokedex/status publishes."""
    return {'dex': dex, 'species': DEX_TO_SPECIES[dex], 'level': level, 'box': box,
            'nick': nick, 'name': DEX_NAMES[dex]}


def status(owned, party=(), stored=(), version='red', name='RED', hunting=None):
    return {'started': True, 'owned': sorted(owned), 'seen': sorted(owned), 'player_name': name,
            'party': [{**boxed(dex, level), 'slot': slot + 1} for slot, (dex, level) in enumerate(party)],
            'storage': {'active_box': 1, 'count': len(stored), 'capacity': 20,
                        'box_counts': [len(stored)] + [0] * 11, 'can_catch': True,
                        'pokemon': [boxed(*entry) for entry in stored]},
            'plan': [], 'phase': 'Testing', 'version': version, 'hunting': hunting}


def inv(instance, owned, party=(), stored=(), **kw):
    return inventory.normalise(instance, f'http://{instance}', status(owned, party, stored, **kw))


def test_the_json_spare_rules_agree_with_the_snapshot_rules():
    # Covers every branch of team.spare_copies: a party member standing in as the surviving copy,
    # a lone Pokemon that is never offered, a level tie, and a keeper that appears after a spare.
    # The Pokédex is full, so no copy is kept to evolve for a missing entry.
    stored = ((0, DEX_TO_SPECIES[KADABRA], 20, ''), (0, DEX_TO_SPECIES[HAUNTER], 30, ''),
              (0, DEX_TO_SPECIES[HAUNTER], 30, ''), (0, DEX_TO_SPECIES[PIDGEY], 5, 'SOLO'),
              (1, DEX_TO_SPECIES[HAUNTER], 12, ''), (1, DEX_TO_SPECIES[MACHOKE], 50, ''),
              (1, DEX_TO_SPECIES[MACHOKE], 60, ''), (1, DEX_TO_SPECIES[BULBASAUR], 9, ''))
    s = full_box(owned=frozenset(range(1, 152)),
                 party=(mon(species=DEX_TO_SPECIES[BULBASAUR], level=40),
                        mon(species=DEX_TO_SPECIES[KADABRA], level=44)),
                 stored_pokemon=stored, box_counts=(4, 4) + (0,) * 10, boxed_pokemon=((1, 1),) * 4)
    payload = live_status(s.to_dict(), {'version': 'red', 'phase': 'Testing', 'entries': []})
    live = inventory.normalise('red', 'http://red', payload)

    # The inventory counts boxes and slots from one. spare_copies counts both from zero.
    assert {(copy.box - 1, copy.position - 1, copy.level) for copy in live.spares} == set(spare_copies(s))
    assert len(live.spares) == len(spare_copies(s)) == 5
    assert not any(copy.nick == 'SOLO' for copy in live.spares)


def test_a_protected_species_is_held_back_by_both_implementations():
    stored = ((0, DEX_TO_SPECIES[HAUNTER], 30, ''), (0, DEX_TO_SPECIES[HAUNTER], 12, ''),
              (0, DEX_TO_SPECIES[MACHOKE], 50, ''), (0, DEX_TO_SPECIES[MACHOKE], 60, ''))
    s = full_box(party=(mon(species=DEX_TO_SPECIES[BULBASAUR], level=40),),
                 stored_pokemon=stored, box_counts=(4,) + (0,) * 11, boxed_pokemon=((1, 1),) * 4)
    protected = {DEX_TO_SPECIES[HAUNTER]}
    payload = live_status(s.to_dict(), None)
    live = inventory.normalise('red', 'http://red', payload, protected)

    assert {(copy.box - 1, copy.position - 1, copy.level) for copy in live.spares} == set(spare_copies(s, protected))
    assert {copy.dex for copy in live.spares} == {MACHOKE}


def test_the_first_pokemon_in_a_box_is_position_one():
    # /api/pokedex/status says which box an entry is in but not where in it, so position is the order
    # of appearance, which is the order ram.read_stored_pokemon emits. Pinned here because a trade
    # addresses slots from one, and Red's boxes hold runs of identical duplicates that would pass its
    # species and level checks after an off-by-one.
    memory = bytearray(65536)
    memory[W_CURRENT_BOX] = 0
    memory[W_BOX_COUNT] = 3
    for slot, dex in enumerate((PIDGEY, RATTATA, PIDGEY)):
        memory[W_BOX_COUNT + 22 + slot * 33] = DEX_TO_SPECIES[dex]
        memory[W_BOX_COUNT + 25 + slot * 33] = 5 + slot
        memory[W_BOX_COUNT + 902 + slot * 11] = 0x50       # an empty nickname
    stored = read_stored_pokemon(memory)
    assert [entry[1] for entry in stored] == [DEX_TO_SPECIES[d] for d in (PIDGEY, RATTATA, PIDGEY)]

    s = full_box(owned=frozenset(range(1, 152)), party=(), stored_pokemon=stored,
                 box_counts=(3,) + (0,) * 11, boxed_pokemon=((1, 1),) * 3)
    live = inventory.normalise('red', 'http://red', live_status(s.to_dict(), None))
    assert [(copy.box, copy.position, copy.level) for copy in live.stored] == [(1, 1, 5), (1, 2, 6), (1, 3, 7)]
    assert [(copy.box, copy.position) for copy in live.spares] == [(1, 1)]   # the lower Pidgey


def test_a_last_copy_is_spent_by_a_trade_but_never_by_a_release():
    # A trade loses the specimen, not the Pokedex entry, so the release rule is the wrong bar here.
    red = inv('red', {PIDGEY}, stored=[(PIDGEY, 5)])
    assert not red.spares
    assert [copy.dex for copy in red.tradeable] == [PIDGEY]


def test_a_party_member_is_never_offered():
    # The party is off limits entirely, which is also what keeps HM carriers safe: the policy
    # keeps HM users in the party and never calls on a boxed Pokemon for a field move.
    red = inv('red', {VENUSAUR, MAGIKARP}, party=[(VENUSAUR, 99)], stored=[(MAGIKARP, 5), (MAGIKARP, 9)])
    assert [copy.dex for copy in red.tradeable] == [MAGIKARP, MAGIKARP]


def test_the_hunt_target_is_never_offered_even_as_a_keeper():
    stored = [(MAGIKARP, 5), (MAGIKARP, 9), (VENUSAUR, 92)]
    free = inv('red', {MAGIKARP, VENUSAUR}, stored=stored)
    hunted = inv('red', {MAGIKARP, VENUSAUR}, stored=stored, hunting=DEX_TO_SPECIES[VENUSAUR])
    assert VENUSAUR in {copy.dex for copy in free.tradeable}
    assert VENUSAUR not in {copy.dex for copy in hunted.tradeable}


def test_a_run_that_has_not_started_offers_nothing():
    waiting = inventory.normalise('blue', 'http://blue', {'started': False, 'version': 'blue', 'phase': ''})
    assert not waiting.started and not waiting.tradeable
    assert not routine.offers(waiting, True)


def test_the_last_stored_field_move_partner_is_not_offered():
    from pokesim.web.pokedex import field_move_partners
    lapras, pidgey, seel = (next(sid for sid, row in SPECIES.items() if row['name'] == name)
                            for name in ('LAPRAS', 'PIDGEY', 'SEEL'))
    game = {'party': [{'species': pidgey, 'moves': [33, 0, 0, 0]}],
            'storage': {'pokemon': [{'species': lapras, 'moves': [55, 45, 0, 0]}]}}
    assert field_move_partners(game) == {lapras}
    game['storage']['pokemon'].append({'species': seel, 'moves': [29, 0, 0, 0]})
    assert field_move_partners(game) == set()                     # either one may go, not both
    game['storage']['pokemon'][1]['moves'] = [57, 0, 0, 0]
    assert field_move_partners(game) == {seel}                    # the partner that already surfs stays
    game['party'].append({'species': seel, 'moves': [29, 0, 0, 0]})
    assert field_move_partners(game) == set()                     # a learner travels with the party


def test_a_species_a_peer_asked_for_is_offered_while_another_copy_stays():
    from pokesim.broker.routine import offers
    JYNX = 124
    # Red's Cerulean exchange brings Jynx again and again; Yellow has no Jynx of its own.
    # The trained veteran stays, and the fresh copy has commoner DVs, so it is a spare and is offered.
    payload = status({JYNX, MAGIKARP}, stored=[(JYNX, 100), (JYNX, 5), (MAGIKARP, 5)])
    for row, dvs, stat_exp in zip(payload['storage']['pokemon'], ((0, 12, 12, 12, 12), (0, 10, 12, 12, 12), (1, 1, 1, 1, 1)),
                                  ((60000,) * 5, (0,) * 5, (0,) * 5)):
        row.update(dvs=dvs, stat_exp=stat_exp, moves=[1])
    red = inventory.normalise('red', 'http://red', payload)
    assert [copy.level for copy in offers(red, True) if copy.dex == JYNX] == [5]
    # Kept for Yellow, the fresh copy is still one a trade may give.
    asked = inventory.normalise('red', 'http://red', payload, demand={'124': 1})
    assert [copy.level for copy in offers(asked, True) if copy.dex == JYNX] == [5]
    # A lone copy still waits for the last-copy rule.
    lone = inventory.normalise('red', 'http://red', status({JYNX}, stored=[(JYNX, 5)]), demand={124: 1})
    assert [copy.dex for copy in offers(lone, False)] == []
