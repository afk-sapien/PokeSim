"""Gen II journal entries that match the ones Red, Blue and Yellow write."""
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from pokesim.app.notifications import CATEGORIES
from pokesim.gen2 import journal
from pokesim.gen2.emulator import Event
from pokesim.planning.losses import LastBattle
from pokesim.store import Store

DATA = SimpleNamespace(
    species={16: {'name': 'Pidgey'}, 19: {'name': 'Rattata'}, 245: {'name': 'Suicune'}, 152: {'name': 'Chikorita'}},
    items={f'HM{i:02d}': 200 + i for i in range(1, 8)},
    item_names={7: 'Bicycle', 201: 'HM01', 3: 'Potion'})


def mon(species=152, hp=20, nick='CHIKORITA', egg=False):
    return SimpleNamespace(species=species, name='Chikorita', nick=nick, hp=hp, trainer_id=1, dvs=(1, 2, 3, 4),
                           egg=egg, level=10)


def snap(**changes):
    base = dict(valid=True, started=True, seen=frozenset({152}), owned=frozenset({152}), party=(mon(),),
                in_battle=0, trainer_class=0, enemy_species=0, enemy_level=0, map=1, rival_name='???', money=3000,
                playtime=(1, 0, 0), badges=0, map_name='New Bark Town', pockets={'key': (), 'machines': ()})
    base.update(changes)
    party = base['party']
    base['all_fainted'] = bool(party) and not any(m.hp and not m.egg for m in party)
    return SimpleNamespace(**base)


def run(before, after, history=None):
    return journal.events(before, after, {} if history is None else history, DATA, Event)


def category(event):
    for key, _, _, _, rows in CATEGORIES:
        if any(event.type == kind and event.priority >= low for kind, low in rows):
            return key
    return 'other'


def test_nothing_without_an_earlier_snapshot():
    assert run(None, snap(seen=frozenset({16, 152}))) == []


def test_first_sighting_is_a_timeline_entry():
    [event] = run(snap(), snap(seen=frozenset({16, 152})))
    assert (event.type, event.title, event.priority, event.notable) == ('seen', 'Saw Pidgey for the first time', 1, False)


def test_a_catch_is_not_also_a_sighting():
    assert run(snap(), snap(seen=frozenset({16, 152}), owned=frozenset({16, 152}))) == []


def test_faint_and_blackout():
    [faint] = run(snap(party=(mon(), mon(hp=5))), snap(party=(mon(), mon(hp=0))))
    assert (faint.type, faint.title, faint.notable) == ('faint', 'Chikorita fainted', False)
    [blackout] = run(snap(party=(mon(hp=3),), in_battle=1, enemy_species=19),
                     snap(party=(mon(hp=0),), in_battle=1, enemy_species=19))
    assert blackout.type == 'blackout' and blackout.body == 'The whole party fainted on New Bark Town fighting a Rattata.'
    assert category(blackout) == 'blackouts'


def test_a_wild_blackout_read_after_the_battle_mode_clears_names_the_foe_and_is_no_trainer_loss(tmp_path):
    """The game clears the battle mode before the party's hit points show the blackout, so the observation
    that first sees the whole party fainted reads no battle."""
    from pokesim import adventure_counters
    from pokesim.store import Store
    from test_events import snap as gen1_snap
    battle = LastBattle()
    fighting = snap(party=(mon(hp=3),), in_battle=1, enemy_species=19, enemy_level=4)
    out = snap(party=(mon(hp=0),), enemy_species=19, enemy_level=4)
    entries = [*journal.events(snap(), fighting, {}, DATA, Event, battle),
               *journal.events(fighting, out, {}, DATA, Event, battle)]
    [blackout] = [entry for entry in entries if entry.type == 'blackout']
    assert blackout.body == 'The whole party fainted on New Bark Town fighting a Rattata.'
    store = Store(tmp_path)
    store.add_event(blackout, gen1_snap(), None, None)
    tallies = adventure_counters.status(store)
    store.close()
    assert (tallies['blackouts'], tallies['trainer_losses']) == (1, 0)


def test_a_wild_blackout_after_a_won_trainer_battle_names_the_wild_foe():
    battle = LastBattle()
    won = snap(party=(mon(hp=3),), in_battle=2, trainer_class=22, enemy_species=19)
    walking = snap(party=(mon(hp=3),))
    # Gen II has no fainting outside a battle, so the next blackout comes in a new battle, which replaces it.
    wild = snap(party=(mon(hp=3),), in_battle=1, enemy_species=16)
    out = snap(party=(mon(hp=0),), enemy_species=16)
    entries = [entry for before, after in ((snap(), won), (won, walking), (walking, wild), (wild, out))
               for entry in journal.events(before, after, {}, DATA, Event, battle)]
    [blackout] = [entry for entry in entries if entry.type == 'blackout']
    assert blackout.body == 'The whole party fainted on New Bark Town fighting a Pidgey.'


def test_trainer_wins_by_rank():
    win = lambda tc, **kw: run(snap(in_battle=2, trainer_class=tc, **kw), snap(**kw))
    from pokesim.gen2.views import state_view
    for tc in range(1, 70):
        shown = {'opponent': tc, 'rival_name': '???', 'party': [], 'daycare': {'parents': []}, 'storage': {'pokemon': []}}
        fight = SimpleNamespace(party=[], daycare=[], stored=[], to_dict=lambda egg_view: shown)
        assert win(tc)[0].title == f'Defeated {state_view(fight)["opponent"]}'
    [karen] = win(14)
    assert (karen.title, karen.priority, category(karen)) == ('Defeated Karen', 5, 'league')
    assert win(journal.RED)[0].title == 'Defeated Red'
    [falkner] = win(1)
    assert (falkner.title, falkner.priority, category(falkner)) == ('Defeated Falkner', 4, 'trainers')
    [rival] = win(9, rival_name='SILVER')
    assert rival.title == 'Defeated rival SILVER'
    [youngster] = win(22)
    assert (youngster.title, youngster.priority, youngster.notable) == ('Defeated Youngster', 1, False)


def test_a_lost_trainer_battle_is_not_a_win():
    assert run(snap(in_battle=2, trainer_class=9, party=(mon(hp=0),)), snap(party=(mon(hp=0),))) == []


def test_key_items_and_hms_but_not_tms_or_potions():
    events = run(snap(), snap(pockets={'key': ((7, 1),), 'machines': ((201, 1), (150, 1))}))
    assert [e.title for e in events] == ['Got the Bicycle', 'Got the HM01']
    assert {category(e) for e in events} == {'exploration'}
    assert run(snap(pockets={'key': ((7, 1),), 'machines': ()}), snap(pockets={'key': ((7, 1),), 'machines': ()})) == []


def test_money_and_playtime_milestones_once():
    history = {}
    [money] = run(snap(money=9000), snap(money=12000), history)
    assert money.title == 'Wallet passed $10,000' and history['money_milestones'] == [10000]
    assert run(snap(money=9000), snap(money=12000), history) == []
    [hours] = run(snap(playtime=(9, 59, 59)), snap(playtime=(10, 0, 0)), history)
    assert hours.title == '10 hours of play time' and category(hours) == 'other'
    assert run(snap(playtime=(9, 59, 59)), snap(playtime=(10, 0, 0)), history) == []


def test_rival_name_after_the_placeholder():
    [event] = run(snap(rival_name='???'), snap(rival_name='SILVER'))
    assert event.title == 'The rival is named SILVER'
    assert run(snap(rival_name=''), snap(rival_name='???')) == []


def test_legendary_catch_is_urgent():
    before = snap(in_battle=1, enemy_species=245, enemy_level=40)
    event = journal.catch(DATA, 245, before, replace_owned(before, {152, 245}), Event)
    assert (event.title, event.priority, category(event)) == ('Caught the legendary Suicune!', 5, 'legendary')
    assert event.body == 'A level 40 Suicune on New Bark Town. Pokédex: 2 owned.'
    ordinary = journal.catch(DATA, 16, before, before, Event)
    assert (ordinary.title, ordinary.priority, category(ordinary)) == ('Pidgey joined the Pokédex', 4, 'pokedex')


def test_a_traded_legendary_is_not_a_catch():
    event = journal.catch(DATA, 245, snap(), snap(), Event)
    assert (event.title, event.priority) == ('Suicune joined the Pokédex', 4)


class Recorder:
    def __init__(self):
        self.checkpoints, self.pushed, self.rows = [], [], []

    def add_event(self, event, snapshot, shot, state, manifest=None):
        self.rows.append((event.type, state))
        if state:
            self.checkpoints.append(manifest)
        return len(self.rows)

    def event(self, eid):
        return {'id': eid}


def test_timeline_entries_keep_no_save_and_are_not_pushed_or_progress():
    from pokesim.gen2.emulator import Emulator
    store = Recorder()
    ntfy = SimpleNamespace(wants=lambda event: True, send=lambda *a, **k: store.pushed.append(a[0]))
    emu = Emulator.__new__(Emulator)
    vars(emu).update(store=store, ntfy=ntfy, last_achievement=None, _shot_png=lambda image: b'png',
                     _image=lambda: Image.effect_noise((160, 144), 64),
                     _state_bytes=lambda: b'state', _manifest=lambda: {'frame': 1})
    Emulator._event(emu, Event('badge', 'Earned the Zephyr Badge', priority=5), snap())
    Emulator._event(emu, Event('faint', 'Chikorita fainted', priority=1, notable=False), snap())
    assert store.rows == [('badge', b'state'), ('faint', None)]
    assert store.checkpoints == [{'frame': 1}] and store.pushed == ['Earned the Zephyr Badge']
    assert emu.last_achievement == {'id': 1}


@pytest.mark.parametrize('kind', ('release', 'faint', 'stall', 'pc_full', 'room', 'sold', 'shiny_missed'))
def test_the_last_achievement_is_never_a_release_or_a_setback_and_survives_a_start(tmp_path, kind):
    from pokesim.gen2.emulator import Emulator
    from pokesim.stalls import last_achievement
    store = Store(tmp_path)
    emu = SimpleNamespace(store=store, last_achievement=None)
    for event in (Event('evolve', 'Pidgey evolved into Pidgeotto'), Event(kind, 'Said goodbye to a spare Pidgey')):
        Emulator._note_achievement(emu, event, store.add_event(event, snap(), None, None))
    assert emu.last_achievement['title'] == 'Pidgey evolved into Pidgeotto'
    assert last_achievement(store) == emu.last_achievement


def test_only_the_first_league_win_is_an_achievement(tmp_path):
    from pokesim.gen2.emulator import Emulator
    from pokesim.stalls import last_achievement
    store = Store(tmp_path)
    emu = SimpleNamespace(store=store, last_achievement=None)
    for number, kept in ((1, 1), (2, 1)):
        event = Event('champion', f'Champion! League victory #{number}')
        Emulator._note_achievement(emu, event, store.add_event(event, snap(), None, None))
        assert emu.last_achievement['id'] == kept
    # A start reads the newest of each, so an old first win no longer shows.
    assert last_achievement(store) is None


def test_gen1_never_counts_a_release_as_an_achievement():
    from pokesim.emulator import Emulator
    emu = SimpleNamespace(last_achievement=None)
    Emulator._note_achievement(emu, Event('evolve', 'Pidgey evolved into Pidgeotto'), 1)
    Emulator._note_achievement(emu, Event('release', 'Said goodbye to a spare Pidgey'), 2)
    assert emu.last_achievement['id'] == 1


def replace_owned(s, owned):
    return SimpleNamespace(**{**vars(s), 'owned': frozenset(owned)})


PIKACHU, RAICHU, VAPOREON = 25, 26, 134
FAMILIES = SimpleNamespace(species={PIKACHU: {'name': 'Pikachu', 'evolutions': [{'species': RAICHU}]},
                                    RAICHU: {'name': 'Raichu', 'evolutions': []},
                                    VAPOREON: {'name': 'Vaporeon', 'evolutions': []}})


def member(species, level, egg=False):
    # One trainer and one set of DVs for every member. Gold, Silver and Crystal store the Pokédex
    # number as the species.
    name = FAMILIES.species[species]['name']
    return SimpleNamespace(species=species, dex=species, name=name, nick=name.upper(), trainer_id=1,
                           dvs=(1, 2, 3, 4), egg=egg, level=level, hp=20)


def party_lines(before, after):
    return [(event.type, event.title) for event in
            journal.party_events(snap(party=tuple(before)), snap(party=tuple(after)), FAMILIES, Event)]


def test_party_events_name_a_hatch_an_evolution_and_a_level_gain():
    assert party_lines([member(PIKACHU, 5, egg=True)], [member(PIKACHU, 5)]) == [
        ('hatch', 'Pikachu hatched from its Egg')]
    assert party_lines([member(PIKACHU, 30)], [member(RAICHU, 30)]) == [('evolve', 'Pikachu evolved into Raichu')]
    assert party_lines([member(PIKACHU, 30)], [member(PIKACHU, 31)]) == [('level', 'PIKACHU grew to level 31')]
    assert party_lines([member(PIKACHU, 30)], [member(PIKACHU, 30)]) == []


def test_party_events_tell_apart_two_families_with_one_trainer_and_dvs():
    # One trainer's Pokémon of two families can share DVs (runtime.ledger.pokemon_key).
    vaporeon = member(VAPOREON, 60)
    assert party_lines([vaporeon, member(PIKACHU, 40)], [vaporeon, member(PIKACHU, 41)]) == [
        ('level', 'PIKACHU grew to level 41')]
    assert party_lines([vaporeon, member(PIKACHU, 5, egg=True)], [vaporeon, member(PIKACHU, 5)]) == [
        ('hatch', 'Pikachu hatched from its Egg')]
    assert party_lines([vaporeon, member(PIKACHU, 30)], [vaporeon, member(RAICHU, 30)]) == [
        ('evolve', 'Pikachu evolved into Raichu')]


def test_party_events_skip_two_pokemon_that_share_the_whole_key():
    # Same trainer, DVs and family: which one grew is a guess.
    raichu = member(RAICHU, 40)
    assert party_lines([raichu, member(PIKACHU, 40)], [raichu, member(PIKACHU, 41)]) == []


def test_an_evolution_names_its_species_pair():
    # As in Red, Blue and Yellow, the milestone caps read the pair (Store._clear_repeats).
    [event] = journal.party_events(snap(party=(member(PIKACHU, 30),)), snap(party=(member(RAICHU, 30),)),
                                   FAMILIES, Event)
    assert json.loads(event.detail) == {'kind': 'evolve', 'species': [PIKACHU, RAICHU]}

