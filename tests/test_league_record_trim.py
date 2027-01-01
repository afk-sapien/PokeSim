"""The League record drops what no win needs, and no count changes for it, in both generations."""
from contextlib import closing
from dataclasses import asdict, replace
import json
from types import SimpleNamespace

import pytest

from pokesim import league_partners
from pokesim.events import Event
from pokesim.gen2 import league as gen2_league
from pokesim.ram import PartyMon, StoredMon
from pokesim.store import Store
from pokesim.trade.preferences import signature
from test_events import snap

DVS = (15, 3, 5, 7, 9)
DATA = SimpleNamespace(species={95: {'name': 'ONIX', 'evolutions': [{'species': 208}]},
                                208: {'name': 'STEELIX', 'evolutions': []}})


def stored(mon, slot=0):
    return StoredMon(1, slot, 84, 20, mon.nick, (), 0, DVS, (0,) * 5, mon.trainer_id)


class Gen1:
    KEY = league_partners.KEY

    @staticmethod
    def mon(trainer, nick='SPARK'):
        return PartyMon(84, 30, 50, 20, nick, trainer_id=trainer, dvs=DVS)

    @staticmethod
    def win(store, number, party, boxed=()):
        store.add_event(Event('champion', f'Champion! League victory #{number}'),
                        replace(Gen1.snapshot((party, boxed, ())), map=118), None, None)

    @staticmethod
    def wins(store, *mons):
        shown = league_partners.apply({'party': [asdict(mon) for mon in mons]}, store)
        return [mon['elite_four_wins'] for mon in shown['party']]

    @staticmethod
    def export(store, mon, *others):
        return league_partners.export(store, signature(asdict(mon)), asdict(mon), *map(Gen1.snapshot, others))

    @staticmethod
    def snapshot(place):
        """A game that holds the Pokémon of ``place``, (party, boxed, Day Care)."""
        party, boxed, daycare = place
        details = tuple(stored(mon, slot) for slot, mon in enumerate(boxed))
        return snap(party=tuple(party), stored_details=details, daycare=stored(*daycare) if daycare else None,
                    stored_pokemon=tuple((1, 84, 20, mon.nick) for mon in details))

    merge = staticmethod(league_partners.merge)


class Gen2:
    KEY = gen2_league.KEY

    @staticmethod
    def mon(trainer, nick='ROCKY'):
        return {'species': 95, 'nick': nick, 'trainer_id': trainer, 'dvs': list(DVS), 'egg': False}

    @staticmethod
    def snapshot(place, number=0):
        party, boxed, daycare = (tuple(SimpleNamespace(egg=False, to_dict=lambda mon=mon, **_: dict(mon)) for mon in mons)
                                 for mons in place)
        egg = SimpleNamespace(egg=True)
        return SimpleNamespace(hall_of_fame_count=number, party=party, stored=(*boxed, egg), daycare=(*daycare, None))

    @staticmethod
    def win(store, number, party, boxed=()):
        gen2_league.record(store, DATA, Gen2.snapshot((party, boxed, ()), number))

    @staticmethod
    def wins(store, *mons):
        shown = gen2_league.apply({'party': [dict(mon) for mon in mons]}, store, DATA)
        return [mon['elite_four_wins'] for mon in shown['party']]

    @staticmethod
    def export(store, mon, *others):
        return gen2_league.export(store, DATA, mon, *map(Gen2.snapshot, others))

    merge = staticmethod(gen2_league.merge)


@pytest.fixture(params=(Gen1, Gen2))
def game(request):
    return request.param


@pytest.fixture
def store(tmp_path, game):
    with closing(Store(tmp_path)) as store:
        store.set(game.KEY, {'origin': 'a' * 32, 'victories': [], 'partners': {}, 'history_recovered': True})
        yield store


def test_every_count_a_page_shows_stays(store, game):
    team, boxed = [game.mon(n) for n in range(6)], [game.mon(100 + n) for n in range(20)]
    # A twin with a win must not take the place of the one without, nor lose its own.
    won, never = game.mon(500, 'FIRST'), game.mon(500, 'SECOND')
    for number in range(1, 151):
        game.win(store, number, [*team[:number % 5 + 1], won] if number % 2 else team, [*boxed, never])
    value = store.get(game.KEY)
    assert sum(sum(row['counts'].values()) for row in value['partners'].values()) == 75 * 6 + sum(
        number % 5 + 2 for number in range(1, 151, 2))
    assert game.wins(store, *team) == [75 + sum(number % 5 >= place for number in range(1, 151, 2)) for place in range(5)] + [75]
    assert game.wins(store, won, never, *boxed) == [75, 0] + [0] * 20
    assert len(value['partners']) == 8 and len(value['victories']) == (100 if game is Gen1 else 150)


def test_a_win_played_again_counts_once(store, game):
    mon = game.mon(1)
    for number in range(1, 151):
        game.win(store, number, [mon])
    for number in (150, 75, 51, 50, 2, 1):
        game.win(store, number, [mon])
    assert game.wins(store, mon) == [150]
    game.win(store, 151, [mon])
    assert game.wins(store, mon) == [151]


@pytest.mark.parametrize('game', (Gen1,))
def test_an_old_save_that_starts_at_zero_counts_no_first_win_again(store, game):
    mon = Gen1.mon(1)
    for number in [*range(1, 102), 1]:
        Gen1.win(store, number, [mon])
    assert Gen1.wins(store, mon) == [101]


@pytest.mark.parametrize('game', (Gen2,))
def test_a_win_not_recorded_yet_counts_although_a_later_one_was_seen(store, game):
    # Rewinding between two games of one adventure can reach #3 before #2.
    mon = Gen2.mon(1)
    for number in (1, 3, 2, 2, 3):
        Gen2.win(store, number, [mon])
    assert Gen2.wins(store, mon) == [3]
    # The older version looks for each number itself.
    assert store.get(Gen2.KEY)['victories'] == ['1', '3', '2']


@pytest.mark.parametrize('home', ('boxed', 'Day Care'))
def test_a_dropped_partner_never_takes_the_wins_of_a_twin_that_came_and_went(store, game, tmp_path, home):
    team, sent, home_mon, twin = game.mon(1), game.mon(2), game.mon(3, 'FIRST'), game.mon(3, 'SECOND')
    place = ([home_mon], []) if home == 'boxed' else ([], [home_mon])
    game.win(store, 1, [team], [home_mon])
    with closing(Store(tmp_path / 'peer')) as peer:
        for number in (1, 2, 3):
            game.win(peer, number, [twin])
        arriving = game.export(peer, twin)
    # Each trade is prepared with the Pokémon held at that moment.
    game.export(store, sent, ([team, sent], *place))
    with store.transaction() as db:
        game.merge(db, arriving)
    leaving = game.export(store, twin, ([team, twin], *place))
    assert sum(leaving['counts'].values()) == 3
    assert game.wins(store, home_mon) == [0] and game.export(store, home_mon)['counts'] == {}
    game.win(store, 2, [team], [home_mon])
    assert game.wins(store, home_mon) == [0]
    game.win(store, 3, [team, home_mon])
    assert game.wins(store, home_mon) == [1]


def test_preparing_a_trade_writes_a_row_for_every_held_pokemon(store, game, monkeypatch):
    from pokesim import ram
    from pokesim.gen2 import trading
    from pokesim.interactions import cable_metadata, verification
    from pokesim.runtime import participant, preparation
    sent, boxed = game.mon(1), game.mon(2)
    snapshot, party = game.snapshot(([sent], [boxed], ())), lambda *_: [{'struct': b''}]
    if game is Gen1:
        places, owner = {preparation: ('begin',), verification: ('individual_key', 'party'), ram: ('read_snapshot',),
                         participant: ('same', 'answers')}, participant.Participant
        monkeypatch.setattr('pokecore.centers.safe_center', lambda *_: True)
        monkeypatch.setitem(cable_metadata.BUILDS, 'made-up', {'symbols': {}})
    else:
        places, owner = {trading: ('begin', 'individual_key', 'party', 'read_snapshot', 'same', 'answers')}, trading.Participant
        snapshot = SimpleNamespace(**vars(snapshot), map=1, in_battle=0)
        monkeypatch.setattr(trading, 'display', lambda *_: {})
    stand_ins = {'begin': lambda *a, **k: {'party_slot': 0}, 'read_snapshot': lambda *_: snapshot, 'party': party}
    for module, names in places.items():
        for name in names:
            monkeypatch.setattr(module, name, stand_ins.get(name, lambda *_: True))
    data = SimpleNamespace(species=DATA.species, map_ids={'POKECENTER_2F': 1})
    emu = SimpleNamespace(pb=SimpleNamespace(memory={}), frame=0, rom_sha1='made-up', data=data)
    settings = SimpleNamespace(rom_path='', game_data_dir='')
    trader = owner(SimpleNamespace(store=store, emulator=emu, settings=settings), SimpleNamespace(adventure_id='made-up'))
    key = signature(asdict(sent) if game is Gen1 else sent)
    monkeypatch.setattr(trader, 'reserve', lambda *a, **k: {'id': 'made-up', 'phase': 'preparing', 'selected_key': key})
    monkeypatch.setattr(trader, 'prepared_source', lambda *_: store.states / 'source.state')
    monkeypatch.setattr(trader, 'copy_source', lambda *_: (store.states / 'source.state', ''))
    checked = []
    monkeypatch.setattr(trader, 'better_stays', lambda record, held, slot: checked.append((held, slot)))
    assert trader.prepare({})['phase'] == 'prepared'
    assert checked == [(snapshot, 0)]
    assert len(store.get(game.KEY)['partners']) == 2


def test_a_dropped_partner_comes_back_under_the_same_key_and_trades(store, game, tmp_path):
    mon, other = game.mon(1), game.mon(2)
    first = game.export(store, other)
    game.win(store, 1, [mon], [other])
    assert first['individual'] not in store.get(game.KEY)['partners']
    sent = game.export(store, other)
    assert sent['individual'] == first['individual'] and sent['counts'] == {}
    with closing(Store(tmp_path / 'peer')) as peer:
        for _ in range(2):
            with peer.transaction() as db:
                game.merge(db, sent)
        assert game.wins(peer, other) == [0]
        peer.set(game.KEY, {**peer.get(game.KEY), 'history_recovered': True})
        game.win(peer, 1, [other])
        back = game.export(peer, other)
    with store.transaction() as db:
        game.merge(db, back)
    assert game.wins(store, mon, other) == [1, 1]
    # The counts of another game stay through the next win.
    game.win(store, 2, [mon])
    assert game.wins(store, mon, other) == [2, 1]


def row(signature, name, **fields):
    return {'signature': signature, 'names': [name], 'counts': {}, 'ambiguous': False, **fields}


def test_a_value_of_the_older_version_trims_at_the_next_win(store, game):
    token = 'league:%d' if game is Gen1 else '%d'
    old = {**store.get(game.KEY), 'victories': [token % number for number in range(1, 301)], 'partners': {
        'gone': row('a' * 24 + ':84', ''), 'winner': row('b' * 24 + ':84', '', counts={'b' * 32: 3}),
        'unsure': row('c' * 24 + ':84', '', ambiguous=True), 'partial': row('d' * 24 + ':84', '', incomplete=True),
        'twin': row('e' * 24 + ':84', 'A'), 'other twin': row('e' * 24 + ':84', 'B')}}
    store.set(game.KEY, old)
    game.win(store, 300, [game.mon(1)])
    assert store.get(game.KEY) == old
    game.win(store, 301, [game.mon(1)])
    value = store.get(game.KEY)
    assert set(old['partners']) - set(value['partners']) == {'gone'} and len(value['partners']) == 6
    assert value['victories'] == [token % number for number in range(202 if game is Gen1 else 1, 302)]


def test_a_gen1_record_waits_for_its_history_and_keeps_what_the_first_version_names(tmp_path):
    with closing(Store(tmp_path)) as store:
        named = Gen1.export(store, Gen1.mon(2))
        store.set(league_partners.LEGACY_KEY, {'origin': 'a' * 32, 'victories': [], 'partners': {
            named['signature'].split(':')[0]: {'counts': {'a' * 32: 4}, 'ambiguous': False}}})
        for number in range(1, 121):
            Gen1.win(store, number, [Gen1.mon(1)], [Gen1.mon(2), Gen1.mon(3)])
        value = store.get(Gen1.KEY)
        assert len(value['victories']) == 120 and len(value['partners']) == 3
        store.set(Gen1.KEY, {**value, 'history_recovered': True})
        Gen1.win(store, 121, [Gen1.mon(1)], [Gen1.mon(2), Gen1.mon(3)])
        value = store.get(Gen1.KEY)
        assert len(value['victories']) == 100 and len(value['partners']) == 2
        assert Gen1.wins(store, *map(Gen1.mon, (1, 2, 3))) == [121, 4, 0]


def test_the_record_stays_small_through_many_wins_with_new_pokemon(store, game):
    for number in range(1, 301):
        game.win(store, number, [game.mon(1)], [game.mon(1000 + number * 10 + n) for n in range(10)])
    assert len(json.dumps(store.get(game.KEY))) < 4000
