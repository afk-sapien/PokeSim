"""Post-game Red states several tests plan on."""
from pokesim.policies.collection import Collection
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.strategy_data import EVENTS, ITEMS, MAPS, SPECIES
from test_collection import state
from test_strategy import flags, mon

SPECIES_ID = {row['dex']: sid for sid, row in SPECIES.items()}
PLAN = Goal('collect_plan', 'Plan', 'Plan')


def postgame():
    c = Collection()
    c.completed_champion = True
    s = state(map=MAPS['ROUTE_1'])
    nav = Navigator()
    nav.update_story(s)
    return c, s, nav


def full_postgame():
    """A long post-game Red: every badge and rod, half the Pokédex, two copies of each in the PC."""
    species = SPECIES_ID
    party = tuple(mon(species=species[number], level=60, hp=200, max_hp=200, moves=moves, pp=(15,) * 4)
                  for number, moves in ((9, (57, 70, 15, 148)), (18, (19, 33, 0, 0)), (65, (94, 0, 0, 0)),
                                        (6, (53, 0, 0, 0)), (130, (57, 0, 0, 0)), (143, (34, 0, 0, 0))))
    owned = frozenset(range(1, 120))
    stored = tuple((i // 20, species[number], 30 + number % 30, '') for i, number in enumerate(sorted(owned) * 2))
    items = tuple((ITEMS[item], 50) for item in ('POKE_BALL', 'ULTRA_BALL', 'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD'))
    beaten = [flag for flag in EVENTS if 'BEAT' in flag or flag.startswith('EVENT_GOT')]
    s = state(map=MAPS['CELADON_CITY'], party=party, owned=owned, seen=owned, badges=0xFF, money=500000,
              items=items, stored_pokemon=stored, event_flags=flags('EVENT_GOT_POKEDEX', *beaten))
    c = Collection()
    c.completed_champion = True
    nav = Navigator()
    nav.update_story(s)
    return c, s, nav
