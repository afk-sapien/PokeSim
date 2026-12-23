"""Names that show a shiny or perfect Pokémon, and the ordinary names they must leave alone."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from pokecore.gen1 import W_ENEMY_DVS, W_IS_IN_BATTLE
from pokesim import config, nicknames
from pokesim.gen2.naming import Naming
from pokesim.nicknames import (MENU_WORDS, NAME_PREFIXES, NAME_SUFFIXES, NICKNAME_FIELDS, SPECIAL_WORDS,
                               configured_pool, nickname_defaults, special_name, validate_parts)
from pokesim.policies.naming import NamingController
from pokesim.screen import Screen
from test_events import snap
from test_naming import grid, nickname_mode
from test_screen import fake_mem

SHINY, PERFECT, PLAIN = b'\x2a\xaa', b'\xff\xff', b'\x12\x34'
FIELDS = {SHINY: ('nickname_shiny_prefixes', 'nickname_shiny_suffixes'),
          PERFECT: ('nickname_perfect_prefixes', 'nickname_perfect_suffixes')}


@pytest.fixture(autouse=True)
def built_in_pool(monkeypatch):
    nickname_mode(monkeypatch, 'unsaved')


def marked(name, dvs):
    prefixes, suffixes = (getattr(config, field.upper()) for field in FIELDS[dvs])
    return name.startswith(prefixes) or name.endswith(suffixes)


@pytest.mark.parametrize('dvs', [SHINY, PERFECT])
def test_a_special_name_holds_a_marker_word_and_fits_the_cartridge(dvs):
    names = {special_name(dvs, f'name{i}') for i in range(400)}
    assert len(names) > 100
    for name in names:
        assert marked(name, dvs) and name.isalpha() and name.isupper() and len(name) <= 10
        assert name not in MENU_WORDS and name not in configured_pool()
    assert special_name(dvs, 'name1') == special_name(dvs, 'name1')


def test_ordinary_or_unknown_dvs_get_no_special_name():
    assert special_name(PLAIN, 'MEATLORD') is None
    assert special_name(None, 'MEATLORD') is None


def test_the_badge_rules_decide_which_words_apply():
    from pokesim.shiny import is_shiny
    from pokecore.dvs import hp_dv, is_perfect
    for raw in range(0x10000):
        dvs = raw.to_bytes(2, 'big')
        four = (dvs[0] >> 4, dvs[0] & 15, dvs[1] >> 4, dvs[1] & 15)
        mon = {'dvs': (hp_dv(*four), *four)}
        expected = 'shiny' if is_shiny(mon) else 'perfect' if is_perfect(mon) else None
        assert nicknames.special_kind(dvs) == expected


@pytest.mark.parametrize('dvs', [SHINY, PERFECT])
def test_empty_lists_nicknames_off_or_an_empty_pool_mean_no_special_name(monkeypatch, dvs):
    for mode in ('off', 'empty'):
        nickname_mode(monkeypatch, mode)
        assert special_name(dvs, 'MEATLORD') is None
    nickname_mode(monkeypatch, 'unsaved')
    for field in FIELDS[dvs]:
        assert special_name(dvs, 'MEATLORD')
        monkeypatch.setattr(config, field.upper(), ())
    assert special_name(dvs, 'MEATLORD') is None


def test_exclusions_apply_to_special_names(monkeypatch):
    monkeypatch.setattr(config, 'NICKNAME_SHINY_PREFIXES', ('SHINY', 'STAR'))
    monkeypatch.setattr(config, 'NICKNAME_SHINY_SUFFIXES', ())
    monkeypatch.setattr(config, 'NICKNAME_EXCLUDED_PREFIXES', ('STAR', *(w for w in NAME_PREFIXES if w != 'FROG')))
    monkeypatch.setattr(config, 'NICKNAME_EXCLUDED_SUFFIXES', tuple(w for w in NAME_SUFFIXES if w != 'KING'))
    monkeypatch.setattr(config, 'NICKNAME_EXCLUDED_NAMES', ('SHINYKING',))
    assert {special_name(SHINY, str(i)) for i in range(50)} == {'SHINYFROG'}


def test_saved_libraries_get_the_default_words_and_can_empty_them():
    defaults = nickname_defaults()
    assert set(defaults) == set(NICKNAME_FIELDS)
    assert {field: tuple(defaults[field]) for field in SPECIAL_WORDS} == SPECIAL_WORDS
    assert validate_parts(defaults) == defaults
    emptied = validate_parts({**defaults, **dict.fromkeys(SPECIAL_WORDS, [])})
    assert not any(emptied[field] for field in SPECIAL_WORDS)
    with pytest.raises(ValueError, match='1 to 7'):
        validate_parts({**defaults, 'nickname_shiny_prefixes': ['SPARKLING']})


@pytest.mark.parametrize('field', NICKNAME_FIELDS)
def test_words_from_the_environment_follow_the_dialogs_rules(monkeypatch, tmp_path, field):
    rom = tmp_path / 'game.gb'
    rom.write_bytes(b'rom')
    monkeypatch.setattr(config, 'ROM_PATH', rom)
    monkeypatch.setattr(config, field.upper(), ('star', ' Glow '))
    config.validate()
    assert getattr(config, field.upper()) == ('STAR', 'GLOW')
    monkeypatch.setattr(config, field.upper(), ('ST4R',))
    with pytest.raises(ValueError, match=f'^{field.upper()}: .*letters A to Z'):
        config.validate()


# Gen I: the battle's enemy DVs are the caught Pokémon's, and nothing else identifies one.

def gen1_name(controller, dvs, in_battle=1):
    mem = grid('NICKNAME')
    mem[W_IS_IN_BATTLE] = in_battle
    mem[W_ENEMY_DVS], mem[W_ENEMY_DVS + 1] = dvs
    controller.step(Screen(mem), snap(), mem)
    name = controller.target
    controller.step(Screen(fake_mem({})), snap())
    return name


@pytest.mark.parametrize('dvs', [SHINY, PERFECT])
def test_gen1_catches_show_it_and_every_other_name_stays_the_same(dvs):
    ordinary, mixed = NamingController(1), NamingController(1)
    before = [gen1_name(ordinary, PLAIN) for _ in range(8)]
    after = [gen1_name(mixed, dvs if i == 3 else PLAIN) for i in range(8)]
    assert marked(after[3], dvs) and after[3] != before[3]
    assert after[:3] + after[4:] == before[:3] + before[4:]


def test_gen1_gifts_and_starters_keep_ordinary_names():
    # The enemy DVs outside a wild battle belong to an earlier one.
    assert gen1_name(NamingController(1), SHINY, in_battle=0) == gen1_name(NamingController(1), PLAIN)
    assert gen1_name(NamingController(1), SHINY, in_battle=2) == gen1_name(NamingController(1), PLAIN)


def test_gen1_a_half_typed_special_name_is_finished_after_a_restart():
    controller = NamingController(1)
    mem = grid('NICKNAME')
    mem[W_IS_IN_BATTLE], mem[W_ENEMY_DVS], mem[W_ENEMY_DVS + 1] = 1, *SHINY
    controller.step(Screen(mem), snap(), mem)
    chosen = controller.target
    restarted = NamingController(1)
    restarted.load_state_dict(json.loads(json.dumps(controller.state_dict())))
    restarted.step(Screen(grid('NICKNAME', entered=chosen[:2])), snap(), mem)
    assert restarted.target == chosen and marked(chosen, SHINY)


# Gen II: wMonType says whether the named Pokémon is in the party or first in the open box.

def gen2_screen(dvs, mon_type, slot=2):
    values = {'wNamingScreenType': 0, 'wNamingScreenCurNameLength': 0, 'wMonType': mon_type, 'wCurPartyMon': slot}
    places = {('wPartyMons', slot * 48 + 21): 0, ('sBox', 22 + 21): 2}

    def read(name, size=1, offset=0):
        if (name, offset) in places:
            return dvs if places[name, offset] == mon_type else PLAIN
        return bytes(size)
    snapshot = SimpleNamespace(text='DEL END', player_name='', rival_name='', party=(), tiles=[''] * 18)
    return snapshot, SimpleNamespace(byte=values.get, read=read, raw=lambda *_: bytes(16))


def gen2_name(naming, dvs, mon_type):
    naming.step(*gen2_screen(dvs, mon_type))
    name = naming.target
    naming.step(SimpleNamespace(text='', tiles=[''] * 18), None)
    return name


@pytest.mark.parametrize('dvs', [SHINY, PERFECT])
@pytest.mark.parametrize('mon_type', [0, 2])
def test_gen2_names_show_it_and_every_other_name_stays_the_same(dvs, mon_type):
    ordinary, mixed = Naming(1), Naming(1)
    before = [gen2_name(ordinary, PLAIN, mon_type) for _ in range(8)]
    after = [gen2_name(mixed, dvs if i == 3 else PLAIN, mon_type) for i in range(8)]
    assert marked(after[3], dvs) and after[3] != before[3]
    assert after[:3] + after[4:] == before[:3] + before[4:]


@pytest.mark.parametrize('mon_type', [1, 3, 4])
def test_gen2_an_unproved_source_gets_an_ordinary_name(mon_type):
    assert gen2_name(Naming(1), SHINY, mon_type) == gen2_name(Naming(1), PLAIN, 0)


def test_gen2_a_half_typed_special_name_is_finished_after_a_restart():
    naming = Naming(1)
    naming.step(*gen2_screen(SHINY, 0))
    restarted = Naming(1)
    restarted.load_state_dict(json.loads(json.dumps(naming.state_dict())))
    restarted.step(*gen2_screen(PLAIN, 0))
    assert restarted.target == naming.target and marked(naming.target, SHINY)


# Rewards that already take a pool name.

def test_a_gen1_reward_shows_it_and_repeats_on_a_retry():
    from pokesim.trade import event
    seeds = {}
    for i in range(1_000_000):
        kind = nicknames.special_kind(hashlib.sha256(str(i).encode()).digest()[:2])
        if kind:
            seeds.setdefault(kind, str(i))
        if len(seeds) == 2:
            break
    for kind, dvs in (('shiny', SHINY), ('perfect', PERFECT)):
        slot = event.gift_slot(seeds[kind], random_name=True)
        assert nicknames.special_kind(slot.struct[27:29]) == kind and marked(slot.nick, dvs)
        assert slot == event.gift_slot(seeds[kind], random_name=True)
        assert event.gift_slot(seeds[kind]).nick == 'MEW'


def test_the_gen2_reward_hands_core_the_special_choice(monkeypatch):
    from pokesim.gen2 import rewards
    calls = []
    monkeypatch.setattr(rewards, 'box_gift', lambda *args, **options: calls.append(options))
    rewards.gift(None, None, 152, 'seed', 0, 0)
    assert calls == [{'nicknames': configured_pool(), 'special': special_name}]
    monkeypatch.setattr(config, 'NICKNAMES', False)
    rewards.gift(None, None, 152, 'seed', 0, 0)
    assert calls[1]['nicknames'] is None
