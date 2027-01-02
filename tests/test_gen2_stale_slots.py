"""Party slot menus must survive a party that changed under them."""
from dataclasses import asdict
import json
from types import SimpleNamespace

import pytest

from pokesim.gen2.menus import DayCare, FieldMove, Fly, Forget, Give, Lead, Remedy, ShowPartner, Take, Teach

EXP_SHARE = 57


def mon(trainer_id, dvs, held_item=0, moves=(33,)):
    return SimpleNamespace(trainer_id=trainer_id, dvs=dvs, held_item=held_item, moves=moves)


def screen(party, text=''):
    rows = (' ',) * 18
    return SimpleNamespace(party=tuple(party), tiles=rows, text=text, items=(), in_battle=False,
                           daycare=(None, None), event=lambda name: False, map=0)


def test_restored_give_with_a_slot_past_the_party_end_is_finished():
    menu = Give(**{'item': EXP_SHARE, 'slot': 5, 'steps': 29})
    party = [mon(1, (1, 2, 3, 4, 5)), mon(2, (1, 1, 1, 1, 1)), mon(3, (9, 9, 9, 9, 9), EXP_SHARE), mon(4, (0, 0, 0, 0, 0))]
    assert menu.finished(screen(party))


@pytest.mark.parametrize('make', [
    lambda: Give(EXP_SHARE, 3),
    lambda: Take(3),
    lambda: Forget(3, 33),
    lambda: Teach(94, 3),
    lambda: Remedy(EXP_SHARE, 3, 0),
    lambda: FieldMove(3, 'CUT'),
    lambda: Fly(3, 1, 0, 1),
    lambda: ShowPartner(3, 'EVENT'),
    lambda: DayCare(0, 3),
])
def test_slot_menus_end_when_the_slot_is_gone(make):
    menu = make()
    party = [mon(1, (1, 1, 1, 1, 1))]
    for _ in range(20):
        button = menu.step(screen(party), SimpleNamespace(byte=lambda name: 0))
        if button is None:
            break
        assert button == 'b'
    assert button is None


def test_give_stops_when_another_pokemon_takes_its_slot():
    first, second = mon(1, (1, 1, 1, 1, 1)), mon(2, (2, 2, 2, 2, 2))
    menu = Give(EXP_SHARE, 1)
    assert not menu.finished(screen([first, second]))
    assert menu.finished(screen([second, mon(3, (3, 3, 3, 3, 3))]))


def test_give_stops_when_a_pokemon_of_another_family_with_its_trainer_and_dvs_takes_its_slot():
    # A Day Care offspring and its Ditto parent can share trainer and DVs (runtime.ledger.pokemon_key).
    def twin(dex):
        return SimpleNamespace(trainer_id=7, dvs=(8, 15, 10, 10, 10), species=dex, dex=dex, held_item=0, moves=(33,))

    menu = Give(EXP_SHARE, 1)
    assert not menu.finished(screen([twin(16), twin(25)]))
    assert not menu.finished(screen([twin(16), twin(26)]))  # the same Pokémon, evolved
    assert menu.finished(screen([twin(16), twin(132)]))


def test_slot_target_survives_a_checkpoint_round_trip():
    first, second = mon(1, (1, 1, 1, 1, 1)), mon(2, (2, 2, 2, 2, 2))
    menu = Take(1)
    assert not menu.finished(screen([first, mon(2, (2, 2, 2, 2, 2), EXP_SHARE)]))
    restored = Take(**json.loads(json.dumps(asdict(menu))))
    assert restored.finished(screen([second, first]))


def test_lead_follows_its_pokemon_after_the_party_shifts():
    lead = mon(7, (7, 7, 7, 7, 7))
    menu = Lead(4, (7, [7, 7, 7, 7, 7]))
    assert not menu.finished(screen([mon(1, (1, 1, 1, 1, 1)), mon(2, (2, 2, 2, 2, 2)), lead]))
    assert menu.slot == 2
    assert Lead(4, (7, [7, 7, 7, 7, 7])).finished(screen([mon(1, (1, 1, 1, 1, 1))]))


def test_lead_tells_two_pokemon_with_the_same_trainer_and_dvs_apart():
    def twin(species):
        return SimpleNamespace(trainer_id=7, dvs=(8, 15, 10, 10, 10), species=species)

    menu = Lead(2, (7, (8, 15, 10, 10, 10)))
    assert not menu.finished(screen([twin(112), twin(1), twin(101)]))
    assert menu.slot == 2
    assert menu.finished(screen([twin(101), twin(112), twin(1)]))


def test_lead_tells_twins_of_one_species_apart_and_keeps_its_name():
    """Gold opened the same swap 65 times in an hour, since the twin in front passed for the one it asked for."""
    def twin(experience):
        return SimpleNamespace(trainer_id=7, dvs=(8, 15, 10, 10, 10), species=112, experience=experience)

    menu = Lead(1, (7, (8, 15, 10, 10, 10)))
    asked = menu.key()
    assert not menu.finished(screen([twin(900), twin(700)]))
    assert menu.slot == 1 and menu.key() == asked
    assert not Lead(**json.loads(json.dumps(asdict(menu)))).finished(screen([twin(900), twin(700)]))
    assert menu.finished(screen([twin(700), twin(900)]))


def test_lead_takes_the_slot_it_was_asked_for_between_twins_at_level_100():
    """They share their experience too, and a task that ends before it starts is never held back."""
    def twin(pp):
        return SimpleNamespace(trainer_id=7, dvs=(8, 15, 10, 10, 10), species=112, experience=1_250_000, pp=pp)

    menu = Lead(2, (7, (8, 15, 10, 10, 10)))
    for _ in range(2):
        assert not menu.finished(screen([twin((0,)), mon(1, (1, 1, 1, 1, 1)), twin((30,))]))
        assert menu.slot == 2
    # Once the party shifts, either of them will do.
    assert not menu.finished(screen([mon(1, (1, 1, 1, 1, 1)), twin((30,))])) and menu.slot == 1
    assert menu.finished(screen([twin((30,)), mon(1, (1, 1, 1, 1, 1))]))


def test_trade_preparation_drops_a_half_finished_policy_menu(monkeypatch):
    from pokesim.gen2 import preparation
    policy = SimpleNamespace(menu=Give(EXP_SHARE, 5, phase='exit'))
    emu = SimpleNamespace(policy=policy)
    prep = preparation.Preparation(emu, {})
    seen = []
    monkeypatch.setattr(prep, 'advance', lambda snapshot: seen.append(policy.menu) or 'ok')
    assert prep.step(None) == 'ok'
    assert seen == [None]
    # Menus the preparation's own battles start later are left alone.
    policy.menu = 'battle menu'
    prep.step(None)
    assert seen[-1] == 'battle menu'


def test_trade_preparation_drops_the_battle_shortcut_once_the_battle_ends(monkeypatch):
    # A stale Attack would wait on the PC's text box for ever.
    from pokesim.gen2 import preparation
    from pokesim.gen2.menus import Attack

    class Stop(Exception):
        pass

    def stop(regions, snapshot):
        raise Stop

    policy = SimpleNamespace(menu=Attack(2), nav=SimpleNamespace(regions=None), in_league=lambda snapshot: False,
                             step=lambda ctx: ['battle step'])
    emu = SimpleNamespace(policy=policy, frame=10, data=None, pb=SimpleNamespace(memory=None),
                          play_clock=SimpleNamespace(frames=10))
    prep = preparation.Preparation(emu, {'started_frame': 0})
    monkeypatch.setattr(preparation, 'Memory', lambda memory, data: SimpleNamespace())
    monkeypatch.setattr(preparation, 'update_world', stop)
    assert prep.advance(SimpleNamespace(in_battle=True)) == 'battle step'
    assert isinstance(policy.menu, Attack)
    with pytest.raises(Stop):
        prep.advance(SimpleNamespace(in_battle=False))
    assert policy.menu is None
