"""A new level-up move in Gold, Silver and Crystal takes a slot only when the set gets stronger for it."""
from types import SimpleNamespace

from battle_fakes import fight
from pokesim.planning.ledger import LEARN_KEPT
from test_gen2_robustness import mon, screen
from tests.game_data import gen2_game

TACKLE, GROWL, LEER, QUICK_ATTACK, SMOKESCREEN = 33, 45, 43, 98, 108
EMBER, FLAME_WHEEL, SWIFT, FLAMETHROWER = 52, 172, 129, 53
CUT, HEADBUTT = 15, 29
SLEEP_POWDER, RAZOR_LEAF, VINE_WHIP, SWEET_SCENT, SYNTHESIS = 79, 75, 22, 230, 235
KEEP = 'keep'


def answer(new, moves, **values):
    """The forget slot the policy asks for at the prompt of the move ``new``."""
    from pokesim.gen2.policy import Policy
    policy = Policy(gen2_game('gold'), seed=1, starter='cyndaquil')
    tasks = []
    policy.battle_task = lambda task, snapshot, mem: tasks.append(task)
    learner = mon(**{'moves': moves, 'dvs': (8,) * 5, 'stat_exp': (0,) * 5, 'friendship': 70, **values})
    rows = ('',) * 13 + ('┌──────────────────┐', '│ZZZZ is           │', '│trying to learn   │', '│                  │',
                         '└──────────────────┘')
    memory = {'wPutativeTMHMMove': new}
    fight(policy, screen(rows, party=[learner]), SimpleNamespace(byte=lambda name: memory.get(name, 0)))
    return tasks[0].forget


def test_a_stronger_move_takes_the_slot_that_gives_least():
    assert answer(FLAME_WHEEL, (TACKLE, LEER, SMOKESCREEN, EMBER)) == 1
    assert answer(FLAMETHROWER, (QUICK_ATTACK, FLAME_WHEEL, SWIFT, CUT)) in (0, 1)


def test_a_weaker_move_never_takes_the_slot_of_a_stronger_attack():
    assert answer(GROWL, (QUICK_ATTACK, FLAME_WHEEL, SWIFT, FLAMETHROWER)) == KEEP
    assert answer(EMBER, (QUICK_ATTACK, FLAME_WHEEL, SWIFT, FLAMETHROWER)) == KEEP


def test_a_status_move_takes_a_slot_only_for_what_it_adds_to_the_fight():
    grass = {'species': 153, 'level': 30}
    assert answer(SWEET_SCENT, (TACKLE, GROWL, RAZOR_LEAF, VINE_WHIP), **grass) == KEEP
    assert answer(SLEEP_POWDER, (TACKLE, GROWL, RAZOR_LEAF, SYNTHESIS), **grass) == 1


def test_the_sleep_move_a_catch_needs_stays_while_another_slot_gives_less():
    grass = {'species': 153, 'level': 30}
    assert answer(RAZOR_LEAF, (TACKLE, GROWL, SLEEP_POWDER, VINE_WHIP), **grass) != 2


def test_the_first_attack_is_learned_and_a_field_move_is_never_forgotten():
    assert answer(TACKLE, (GROWL, LEER, SMOKESCREEN, SWEET_SCENT)) in (0, 1, 2, 3)
    assert answer(FLAMETHROWER, (CUT, HEADBUTT, 57, 70)) == KEEP


def test_no_species_ever_climbs_to_a_weaker_set():
    from pokesim.gen2.champion_shop import moves_power
    from pokesim.gen2.policy import Policy
    data = gen2_game('gold')
    policy = Policy(data, seed=1, starter='cyndaquil')
    for species, row in data.species.items():
        moves = []
        for level, new in row['learnset']:
            if new in moves:
                continue
            if len(moves) < 4:
                moves.append(new)
                continue
            learner = mon(species=species, level=level, moves=tuple(moves), dvs=(8,) * 5, stat_exp=(0,) * 5, friendship=70)
            slot = policy.learn_slot(learner, new)
            if slot == KEEP:
                continue
            changed = [new if index == slot else move for index, move in enumerate(moves)]
            assert moves[slot] not in LEARN_KEPT
            assert moves_power(data, learner, changed) > moves_power(data, learner, moves), (species, level)
            moves = changed
