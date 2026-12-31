"""The League record drops what no win needs, and no count changes for it, in both generations."""
from contextlib import closing
from dataclasses import asdict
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


class Gen1:
    KEY = league_partners.KEY

    @staticmethod
    def mon(trainer, nick='SPARK'):
        return PartyMon(84, 30, 50, 20, nick, trainer_id=trainer, dvs=DVS)

    @staticmethod
    def win(store, number, party, boxed=()):
        stored = tuple(StoredMon(1, slot, 84, 20, mon.nick, (), 0, DVS, (0,) * 5, mon.trainer_id)
                       for slot, mon in enumerate(boxed))
        store.add_event(Event('champion', f'Champion! League victory #{number}'),
                        snap(map=118, party=tuple(party), stored_details=stored,
                             stored_pokemon=tuple((1, 84, 20, mon.nick) for mon in stored)), None, None)

    @staticmethod
    def wins(store, *mons):
        shown = league_partners.apply({'party': [asdict(mon) for mon in mons]}, store)
        return [mon['elite_four_wins'] for mon in shown['party']]

    @staticmethod
    def export(store, mon):
        return league_partners.export(store, signature(asdict(mon)), asdict(mon))

    merge = staticmethod(league_partners.merge)


class Gen2:
    KEY = gen2_league.KEY

    @staticmethod
    def mon(trainer, nick='ROCKY'):
        return {'species': 95, 'nick': nick, 'trainer_id': trainer, 'dvs': list(DVS), 'egg': False}

    @staticmethod
    def win(store, number, party, boxed=()):
        party, boxed = (tuple(SimpleNamespace(egg=False, to_dict=lambda mon=mon, **_: dict(mon)) for mon in mons)
                        for mons in (party, boxed))
        gen2_league.record(store, DATA, SimpleNamespace(hall_of_fame_count=number, party=party, stored=boxed))

    @staticmethod
    def wins(store, *mons):
        shown = gen2_league.apply({'party': [dict(mon) for mon in mons]}, store, DATA)
        return [mon['elite_four_wins'] for mon in shown['party']]

    @staticmethod
    def export(store, mon):
        return gen2_league.export(store, DATA, mon)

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
    assert len(value['partners']) == 8 and len(value['victories']) <= 100


def test_a_win_played_again_counts_once(store, game):
    mon = game.mon(1)
    for number in range(1, 151):
        game.win(store, number, [mon])
    # A Gen I number never comes back from far, since the League count is kept through every reload.
    for number in (150, 149, 60) if game is Gen1 else (150, 75, 2, 1):
        game.win(store, number, [mon])
    assert game.wins(store, mon) == [150]
    game.win(store, 151, [mon])
    assert game.wins(store, mon) == [151]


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
    assert value['victories'] == ([token % number for number in range(202, 302)] if game is Gen1 else ['1', '301'])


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
