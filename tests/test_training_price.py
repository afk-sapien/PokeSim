"""An evolution is priced by its own row in both generations: one errand for a stone, or the experience its
trainee still needs at FRAMES_PER_EXPERIENCE frames each."""
import random
from dataclasses import asdict
from types import SimpleNamespace

from pokecore.formulas import experience_at
from pokesim.gen2 import training
from pokesim.gen2.collection import ERRAND_FRAMES as GEN2_ERRAND
from pokesim.planning.cost import FRAMES_PER_TILE
from pokesim.pokemon import experience_at_level
from pokesim.policies.collection import EVOS, FRAMES_PER_EXPERIENCE, Collection, evolution_experience
from pokesim.policies.navigation import Navigator
from pokesim.policies.pipeline import ERRAND_FRAMES
from pokesim.strategy_data import ITEMS, MAPS, SPECIES
from test_collection import sid, state
from test_strategy import mon


def test_a_gen1_evolution_is_priced_by_the_experience_left_or_one_errand_for_a_stone():
    caterpie = mon(species=sid(10), level=6, hp=30, max_hp=30, experience=250)
    # Past Thunder at 43 it learns nothing worth waiting for, so the stone is used straight away.
    pikachu = mon(species=sid(25), level=50, hp=50, max_hp=50)
    s = state(map=MAPS['ROUTE_3'], x=10, y=10, badges=1, owned=frozenset({1, 10, 25}),
              party=(mon(hp=100, max_hp=100, level=20), caterpie, pikachu),
              items=((ITEMS['POKE_BALL'], 10), (ITEMS['THUNDER_STONE'], 1)))
    nav = Navigator()
    nav.update_story(s)
    c = Collection()
    c.completed_champion = True
    options, projects, travel, *_ = c.offers(s, nav, random.Random(3))
    frames = {projects[o.key]['parent']: o.expected_frames - (travel.get(o.key) or 0) * FRAMES_PER_TILE
              for o in options if projects[o.key]['method'] == 'evolve'}
    left = experience_at_level(7, SPECIES[sid(10)]['growth']) - 250
    # The lead at level 20 keeps no experience, so it counts from the start of its level.
    growth = SPECIES[0x99]['growth']
    lead = experience_at_level(21, growth) - experience_at_level(20, growth)
    assert frames == {0x99: lead * FRAMES_PER_EXPERIENCE, sid(10): left * FRAMES_PER_EXPERIENCE,
                      sid(25): ERRAND_FRAMES}


def test_a_gen1_stone_held_back_for_a_move_is_priced_by_the_climb_to_it():
    # At level 20 Pikachu trains to 26 for Swift before the stone (Evolve.work), so that climb is the price.
    pikachu = asdict(mon(species=sid(25), level=20, hp=50, max_hp=50, experience=9000))
    growth = SPECIES[sid(25)]['growth']
    assert evolution_experience(pikachu, EVOS[sid(25)][0]) == experience_at_level(26, growth) - 9000
    # A box row from an older snapshot has no moves, so it waits for none.
    del pikachu['moves']
    assert evolution_experience(pikachu, EVOS[sid(25)][0]) is None


def gen2(species, level, experience, friendship=70):
    return SimpleNamespace(species=species, level=level, experience=experience, friendship=friendship,
                           trainer_id=1, dvs=(1, 2, 3, 4), box=None, egg=False)


DATA = SimpleNamespace(species={
    16: {'growth': 'MEDIUM_SLOW', 'evolutions': [{'species': 17, 'method': 'level', 'requirements': ['18']}]},
    172: {'growth': 'MEDIUM_FAST', 'evolutions': [{'species': 25, 'method': 'happiness', 'requirements': ['NONE']}]},
    25: {'growth': 'MEDIUM_FAST', 'evolutions': [{'species': 26, 'method': 'item', 'requirements': ['THUNDER_STONE']}]},
})


def gen2_price(mon, target, item=None):
    project = {'identity': training.identity(mon), 'species': mon.species, 'target': target, 'item': item}
    policy = SimpleNamespace(data=DATA, collection={'training': project})
    return training.price(policy, SimpleNamespace(party=[mon], stored=[]))


def test_a_gen2_training_goal_is_priced_by_the_experience_its_trainee_still_needs():
    pidgey = gen2(16, 12, 2000)
    assert gen2_price(pidgey, 17) == (experience_at(18, 'MEDIUM_SLOW') - 2000) * FRAMES_PER_EXPERIENCE
    # Friendship 210 takes five level ups at +2 each to reach 220.
    pichu = gen2(172, 10, 1000, friendship=210)
    assert gen2_price(pichu, 25) == (experience_at(15, 'MEDIUM_FAST') - 1000) * FRAMES_PER_EXPERIENCE
    assert gen2_price(gen2(25, 30, 27000), 26, item=33) == GEN2_ERRAND
    # A hatch or the Exp. Share comes before any project and is one errand.
    nothing = SimpleNamespace(data=DATA, collection={'training': None})
    assert training.price(nothing, SimpleNamespace(party=[pidgey], stored=[])) == GEN2_ERRAND
