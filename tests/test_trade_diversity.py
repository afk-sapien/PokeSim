import json
import time

import pytest

from pokesim.app.coordinator import Coordinator, held_pairs
from pokesim.app.registry import identifier
from pokesim.trade import LEAGUE_PAUSE
from test_managed_coordinator import Peer, setup


def offer(key, dex, level=20, **changes):
    # Rarer than the held copy, so a peer gains it as a quality upgrade (trade/worth.py).
    return {'trade_key': key, 'dex': dex, 'arrived_dex': dex, 'level': level, 'dvs': [0, 12, 12, 12, 12], **changes}


def inventory(*offers):
    return {'owned': [16, 19, 25],
            'party': [{'dex': dex, 'level': 10, 'dvs': [0, 6, 6, 6, 6]} for dex in [16, 19, 25]],
            'offers': list(offers)}


def completed(setup, left_key='previous-left', right_key='previous-right', phase='completed', at=0,
              sides=None):
    left, right = sides or (setup.data['left_id'], setup.data['right_id'])
    tid = identifier()
    plan = {'participants': [left, right], 'left_id': left, 'right_id': right,
            'left_key': left_key, 'right_key': right_key,
            'campaign_ids': {aid: setup.registry.adventure(aid)['campaign_id'] for aid in [left, right]},
            'display_offers': {left: {'dex': 25}, right: {'dex': 19}}}
    setup.registry.create_transaction(tid, plan)
    setup.registry.update_transaction(tid, phase=phase, decision='COMMIT' if phase == 'completed' else 'ABORT')
    with setup.registry.lock, setup.registry.db:
        setup.registry.db.execute('UPDATE interactions SET updated_at=? WHERE id=?', (at, tid))
    return plan


def selection(setup, monkeypatch, inventories, coordinator=None):
    c = coordinator or setup.coordinator
    selected = []
    monkeypatch.setattr(c, 'inventory', inventories.__getitem__)
    def propose(data, **chosen):
        selected.append(data)
        return {'id': 'selected'}
    monkeypatch.setattr(c, 'propose', propose)
    monkeypatch.setattr(c, 'execute', lambda _: selected[-1])
    return c.schedule_once()


def test_same_individual_cannot_return_for_another_quality_upgrade(setup, monkeypatch):
    completed(setup, left_key='returning')
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: inventory(offer('new-left', 25)), right: inventory(offer('returning', 19))}
    assert selection(setup, monkeypatch, inventories) is None


def test_return_is_allowed_when_it_registers_a_new_species(setup, monkeypatch):
    completed(setup, left_key='returning')
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: inventory(offer('new-left', 25)), right: inventory(offer('returning', 19))}
    inventories[left]['owned'] = [25]
    assert selection(setup, monkeypatch, inventories) is not None


def test_equal_benefit_prefers_species_outside_recent_exchanges(setup, monkeypatch):
    completed(setup)
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: inventory(offer('zzz-repeated-species', 25), offer('aaa-diverse-species', 16)),
                   right: inventory(offer('new-right', 19))}
    selected = selection(setup, monkeypatch, inventories)
    assert 'aaa-diverse-species' in [selected['left_key'], selected['right_key']]


def test_new_pokedex_entries_outrank_species_variety(setup, monkeypatch):
    completed(setup)
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: inventory(offer('repeated-species', 25), offer('diverse-species', 16)),
                   right: inventory(offer('new-right', 19))}
    inventories[right]['owned'] = [16, 19]
    selected = selection(setup, monkeypatch, inventories)
    assert 'repeated-species' in [selected['left_key'], selected['right_key']]


def test_scheduler_considers_best_exchange_across_all_games(setup, monkeypatch):
    third = setup.registry.create('Third', 'rom', {}, identifier())
    setup.registry.transition(third['id'], 'running', 'test setup', desired_state='running')
    setup.peers[third['id']] = Peer(third['id'], 'third')
    ids = sorted(game['id'] for game in setup.registry.adventures())
    inventories = {aid: inventory(offer(aid, 25)) for aid in ids}
    inventories[ids[-1]]['owned'] = []
    selected = selection(setup, monkeypatch, inventories)
    assert ids[-1] in [selected['left_id'], selected['right_id']]


def test_visited_individuals_survive_coordinator_restart_and_history_window(setup, monkeypatch):
    completed(setup, left_key='returning')
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: inventory(offer('new-left', 25)), right: inventory(offer('returning', 19))}
    c = Coordinator(setup.manager)
    monkeypatch.setattr(setup.registry, 'transactions', lambda **_: [])
    assert selection(setup, monkeypatch, inventories, c) is None
    c.close()


def test_aborted_exchanges_do_not_claim_visits(setup, monkeypatch):
    completed(setup, left_key='returning', phase='aborted')
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: inventory(offer('new-left', 25)), right: inventory(offer('returning', 19))}
    assert selection(setup, monkeypatch, inventories) is not None


def test_new_campaign_does_not_inherit_previous_campaign_visits(setup, monkeypatch):
    completed(setup, left_key='returning')
    left, right = setup.data['left_id'], setup.data['right_id']
    setup.registry.update(left, campaign_id=identifier())
    inventories = {left: inventory(offer('new-left', 25)), right: inventory(offer('returning', 19))}
    assert selection(setup, monkeypatch, inventories) is not None


def test_the_same_species_pair_waits_after_a_trade(setup, monkeypatch):
    completed(setup, at=time.time() - 3600)
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: inventory(offer('again', 25), offer('other', 16)), right: inventory(offer('new-right', 19))}
    selected = selection(setup, monkeypatch, inventories)
    assert 'other' in selected.values()
    # A new Pokédex entry still justifies the same pair.
    inventories[right]['owned'] = [19]
    assert 'again' in selection(setup, monkeypatch, {left: inventory(offer('again', 25)), right: inventories[right]}).values()


def plain(key, dex, **changes):
    # No better than the held copy, so a settled game does not gain it.
    return {**offer(key, dex), 'dvs': [0, 6, 6, 6, 6], **changes}


def settled(*offers):
    """A game with a full Pokédex, which needs no copy for a later stage."""
    return {**inventory(*offers), 'owned': list(range(1, 152))}


def test_a_trade_that_helps_only_one_game_happens(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(offer('better', 25)), right: settled(plain('spare', 19))}
    assert {'better', 'spare'} <= set(selection(setup, monkeypatch, inventories).values())


@pytest.mark.parametrize('ago, happens', [(1700, False), (1900, True)])
def test_a_trade_without_a_new_entry_waits_half_an_hour(setup, monkeypatch, ago, happens):
    completed(setup, at=time.time() - ago)
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: inventory(offer('better', 16)), right: inventory(offer('other', 19))}
    assert (selection(setup, monkeypatch, inventories) is not None) is happens
    # A new Pokédex entry keeps the short wait.
    inventories[right]['owned'] = [19]
    assert selection(setup, monkeypatch, inventories) is not None


@pytest.mark.parametrize('ago, happens', [(3500, False), (3700, True)])
def test_two_games_swap_spares_as_friends_after_a_quiet_hour(setup, monkeypatch, ago, happens):
    completed(setup, at=time.time() - ago)
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('mine', 16)), right: settled(plain('yours', 19))}
    assert (selection(setup, monkeypatch, inventories) is not None) is happens


@pytest.mark.parametrize('ago, happens', [(800, False), (1000, True)])
@pytest.mark.parametrize('mine', [plain('mine', 16), offer('better', 16)])
def test_a_trade_with_another_game_only_asks_for_a_rest(setup, monkeypatch, mine, ago, happens):
    left, right = setup.data['left_id'], setup.data['right_id']
    third = setup.registry.create('Third', 'rom', {}, identifier())['id']
    completed(setup, sides=(left, third), at=time.time() - ago)
    inventories = {left: settled(mine), right: settled(plain('yours', 19))}
    assert (selection(setup, monkeypatch, inventories) is not None) is happens
    if not happens:
        assert held_pairs(*setup.coordinator.last_pass) == [('red', 'red', 'rest after a trade')]


def test_a_pokemon_never_goes_back_in_a_friendly_swap(setup, monkeypatch):
    completed(setup, left_key='left-gave', right_key='right-gave', at=time.time() - 7 * 3600)
    left, right = setup.data['left_id'], setup.data['right_id']
    # Each game now holds what the other gave.
    inventories = {left: settled(plain('right-gave', 16)), right: settled(plain('left-gave', 19))}
    assert selection(setup, monkeypatch, inventories) is None


@pytest.mark.parametrize('mine', [plain('mine', 16), offer('better', 16)])
@pytest.mark.parametrize('ago, happens', [(200, False), (400, True)])
def test_a_try_that_failed_only_pauses_the_next_one_for_five_minutes(setup, monkeypatch, mine, ago, happens):
    completed(setup, phase='aborted', at=time.time() - ago)
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(mine), right: settled(plain('yours', 19))}
    assert (selection(setup, monkeypatch, inventories) is not None) is happens


def test_the_oldest_present_travels_first_and_past_a_game_it_was_in(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('new', 22, present=3), plain('old', 21, present=1), plain('middle', 20, present=2)),
                   right: settled(plain('yours', 19))}
    assert 'old' in selection(setup, monkeypatch, inventories).values()
    completed(setup, left_key='old', right_key='gone', at=time.time() - 7 * 3600)
    assert 'middle' in selection(setup, monkeypatch, inventories).values()


def test_a_friendly_swap_gives_no_last_copy_and_two_different_species(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('last', 16, last_copy=True), plain('same', 19)), right: settled(plain('yours', 19))}
    assert selection(setup, monkeypatch, inventories) is None
    inventories[left]['offers'].append(plain('spare', 25))
    assert 'spare' in selection(setup, monkeypatch, inventories).values()


def test_a_trained_copy_only_goes_to_a_friend_and_after_every_other_spare(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    raised = offer('raised', 25, trained=True)
    inventories = {left: settled(raised), right: settled(plain('yours', 19))}
    assert 'raised' in selection(setup, monkeypatch, inventories).values()
    completed(setup, at=time.time() - 1900)
    # Better than what the other game holds, and still no reason to go before the longer wait is over.
    assert selection(setup, monkeypatch, inventories) is None


# A trained one below level 100 may go to a friend as well.
@pytest.mark.parametrize('trained', [False, True])
@pytest.mark.parametrize('ago, happens', [(1700, False), (1900, True)])
def test_a_covered_copy_goes_after_the_usual_wait_where_it_is_better(setup, monkeypatch, trained, ago, happens):
    completed(setup, at=time.time() - ago)
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(offer('double', 16, covered=True, trained=trained)), right: settled(plain('yours', 19))}
    assert (selection(setup, monkeypatch, inventories) is not None) == happens


def test_a_covered_copy_never_returns_to_a_game_it_was_in(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(offer('double', 16, covered=True)), right: settled(plain('yours', 19))}
    completed(setup, at=time.time() - 9000)
    assert selection(setup, monkeypatch, inventories) is not None
    completed(setup, right_key='double', at=time.time() - 9000)
    assert selection(setup, monkeypatch, inventories) is None


def test_a_covered_copy_that_is_no_better_goes_to_no_friend(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('double', 25, covered=True)), right: settled(plain('yours', 19))}
    assert selection(setup, monkeypatch, inventories) is None
    # Nor when only the other side gains.
    inventories[right] = settled(offer('better', 19))
    assert selection(setup, monkeypatch, inventories) is None
    inventories[left]['offers'][0]['trained'] = True
    assert 'double' in selection(setup, monkeypatch, inventories).values()


def test_a_spare_goes_before_a_trained_copy(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('a-raised', 25, trained=True), plain('z-spare', 16)), right: settled(plain('yours', 19))}
    assert 'z-spare' in selection(setup, monkeypatch, inventories).values()


def test_no_game_waits_for_a_missing_species_only_a_trained_or_covered_copy_offers(setup, monkeypatch):
    c, (left, right) = setup.coordinator, (setup.data['left_id'], setup.data['right_id'])
    asked = {}
    monkeypatch.setattr(c, '_request', lambda aid, operation, data: asked.update({aid: data['supply']}))
    c._refresh_collection_demand([(left, inventory(offer('raised', 1, trained=True), offer('spare', 2), offer('double', 3, covered=True))), (right, inventory(offer('own', 19)))])
    assert asked[right] == [2]


@pytest.mark.parametrize('ago, offers, reason', [
    (100, True, 'rest after a trade'), (800, True, 'rest after a trade'), (1000, True, 'first wait'), (2000, True, 'second wait'), (4000, True, 'ready'),
    (4000, False, 'no offers')])
def test_the_pass_says_why_each_pair_did_not_trade(setup, monkeypatch, ago, offers, reason):
    completed(setup, at=time.time() - ago)
    left, right = setup.data['left_id'], setup.data['right_id']
    selection(setup, monkeypatch, {left: settled(*[plain('mine', 16)] * offers), right: settled(plain('yours', 19))})
    assert held_pairs(*setup.coordinator.last_pass) == [('red', 'red', reason)]


@pytest.mark.parametrize('tries, began, resting, reason', [
    ([('completed', 100)], 200, {1}, 'rest after a trade'),
    # A trade from before this start says nothing about it.
    ([('completed', 100)], 50, set(), 'rest after a trade'),
    ([('aborted', 100)], 200, set(), 'pause after a try'),
    ([('completed', 150), ('aborted', 100)], 200, set(), 'pause after a try')])
def test_a_rest_after_a_trade_is_told_from_a_pause_after_a_failed_try(setup, monkeypatch, tries, began, resting, reason):
    c, (left, right) = setup.coordinator, (setup.data['left_id'], setup.data['right_id'])
    for phase, ago in tries:
        completed(setup, phase=phase, at=time.time() - ago)
    c.began = time.time() - began
    selection(setup, monkeypatch, {left: settled(plain('mine', 16)), right: settled(plain('yours', 19))})
    assert c.pass_resting == resting and not c.pass_rated
    assert held_pairs(*c.last_pass) == [('red', 'red', reason)]


@pytest.mark.parametrize('pause, reason', [(LEAGUE_PAUSE, 'League run'), ('Trading pauses during the current event',
                                                                       'Trading pauses during the current event')])
def test_a_game_that_pauses_trading_says_so_instead_of_no_offers(setup, monkeypatch, pause, reason):
    left, right = setup.data['left_id'], setup.data['right_id']
    selection(setup, monkeypatch, {left: {**settled(), 'trade_pause': pause}, right: settled(plain('yours', 19))})
    assert held_pairs(*setup.coordinator.last_pass) == [('red', 'red', reason)]


def test_a_useful_trade_goes_before_a_friendly_swap(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('spare', 16), offer('better', 25)), right: settled(plain('yours', 19))}
    assert 'better' in selection(setup, monkeypatch, inventories).values()


def test_friendly_swaps_take_species_in_turn(setup, monkeypatch):
    completed(setup)    # 25 for 19
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('a-again', 25), plain('z-other', 16)), right: settled(plain('yours', 19), plain('new', 21))}
    for aid in (left, right):
        inventories[aid]['party'] += [{'dex': 21, 'level': 10, 'dvs': [0, 6, 6, 6, 6]}]
    assert {'z-other', 'new'} <= set(selection(setup, monkeypatch, inventories).values())


def test_of_equal_returns_the_species_traded_longest_ago_goes(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    # Twelve swaps ago is still known, and both are older than the wait between two swaps of one kind.
    for number, dex in enumerate([21, 25, *[4] * 12]):
        plan = completed(setup, left_key=f'l{number}', right_key=f'r{number}', at=time.time() - (90 - number) * 3600)
        with setup.registry.lock, setup.registry.db:
            setup.registry.db.execute("UPDATE interactions SET plan=? WHERE json_extract(plan, '$.left_key')=?", (
                json.dumps({**plan, 'display_offers': {left: {'dex': dex}, right: {'dex': 7}}}), f'l{number}'))
    inventories = {left: settled(plain('a', 21), plain('z', 25)), right: settled(plain('yours', 19))}
    inventories[right]['party'] += [{'dex': 21, 'level': 10, 'dvs': [0, 6, 6, 6, 6]}]
    assert 'a' in selection(setup, monkeypatch, inventories).values()


def covered(key, dex, **changes):
    """Of a lower level than the held one, while ``plain`` has a higher one and is still no gain."""
    return plain(key, dex, level=5, **changes)


@pytest.mark.parametrize('others', [{}, {'trained': True}])
def test_a_side_that_gains_nothing_gets_a_return_its_pc_does_not_cover(setup, monkeypatch, others):
    completed(setup)    # 25 for 19, and still the uncovered one goes.
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(covered('a-covered', 16), plain('z-new', 25, **others)), right: settled(plain('yours', 19))}
    assert 'z-new' in selection(setup, monkeypatch, inventories).values()
    # The same while the other side has something to gain.
    if not others:
        inventories[right]['offers'] = [offer('better', 19)]
        assert {'z-new', 'better'} <= set(selection(setup, monkeypatch, inventories).values())


def test_a_covered_return_still_makes_a_swap_and_never_holds_up_a_new_entry(setup, monkeypatch):
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(covered('mine', 16)), right: settled(covered('yours', 19))}
    assert {'mine', 'yours'} <= set(selection(setup, monkeypatch, inventories).values())
    inventories = {left: settled(covered('news', 16), plain('high', 25)), right: settled(covered('yours', 19))}
    inventories[right]['owned'].remove(16)
    assert {'news', 'yours'} <= set(selection(setup, monkeypatch, inventories).values())


@pytest.mark.parametrize('sent, back', [('a-16', 'a-16'), ('a-16~d', 'a-16'), ('a-16', 'a-16~nabc')])
def test_a_pokemon_never_returns_as_a_friend_to_a_game_it_left(setup, monkeypatch, sent, back):
    # A key carries a twin's tag in the game that holds a twin, and none in the next.
    completed(setup, left_key=sent)
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('mine', 25)), right: settled(plain(back, 16))}
    assert selection(setup, monkeypatch, inventories) is None
    inventories[right]['offers'] = [plain('b-16', 16)]
    assert selection(setup, monkeypatch, inventories) is not None


def test_a_friendly_swap_sends_two_different_species_too(setup, monkeypatch):
    # One Onix holds a Metal Coat, so it arrives as Steelix.
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('coat', 95, arrived_dex=208)), right: settled(plain('bare', 95))}
    for aid in (left, right):
        inventories[aid]['owned'].append(208)
        inventories[aid]['party'] += [{'dex': dex, 'level': 10, 'dvs': [0, 6, 6, 6, 6]} for dex in (95, 208)]
    assert selection(setup, monkeypatch, inventories) is None
    inventories[right]['offers'] = [plain('other', 19)]
    assert selection(setup, monkeypatch, inventories) is not None


def changed_before_the_exchange(setup, monkeypatch, inventories, change):
    """The exchange the next pass records, when ``change`` happens after it chose one."""
    c = setup.coordinator
    monkeypatch.setattr(c, 'inventory', inventories.__getitem__)
    propose = c.propose

    def late(data, **chosen):
        change()
        return propose(data, **chosen)
    with monkeypatch.context() as patch:
        patch.setattr(c, 'propose', late)
        patch.setattr(c, 'execute', c.registry.transaction)
        return c.schedule_once()


@pytest.mark.parametrize('caught', [False, True])
def test_the_waits_hold_when_the_new_entry_is_gone_before_the_exchange(setup, monkeypatch, caught):
    completed(setup, at=time.time() - 600)
    left, right = setup.data['left_id'], setup.data['right_id']
    inventories = {left: settled(plain('news', 16)), right: settled(plain('spare', 19))}
    inventories[right]['owned'].remove(16)
    row = changed_before_the_exchange(setup, monkeypatch, inventories,
                                      lambda: inventories[right]['owned'].append(16) if caught else None)
    assert (row is None) is caught


@pytest.mark.parametrize('offered', [False, True])
def test_a_pokemon_put_into_an_open_offer_meanwhile_stays(setup, monkeypatch, offered):
    left, right = setup.data['left_id'], setup.data['right_id']
    setup.manager.auth_mode = 'accounts'
    inventories = {left: settled(offer('better', 25)), right: settled(plain('spare', 19))}

    def make_offer():
        if offered:
            setup.registry.create_trade_offer({'id': identifier(), 'from_id': left, 'from_key': 'better', 'to_id': right,
                                               'to_key': None, 'display': {'from': {}, 'to': {}}})
    assert (changed_before_the_exchange(setup, monkeypatch, inventories, make_offer) is None) is offered
