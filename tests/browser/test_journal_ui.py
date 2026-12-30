"""The journal's team filter, its entry labels, and a refresh that fails with entries on screen."""
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import refused
from pokesim.events import Event
from test_flows import expect


def test_the_team_filter_shows_hatches_day_care_growth_and_releases(page, game):
    url, store, emu, _ = game
    for kind, title in [('hatch', 'Togepi hatched from its Egg'),
                        ('day_care', 'Partner grew to level 12 at the Day Care'),
                        ('release', 'A spare Rattata was let go'),
                        ('badge', 'Beat Brock! Got the Boulder Badge')]:
        store.add_event(Event(kind, title, priority=4), emu.snapshot, None, None)
    asked = []
    page.on('request', lambda request: '/api/events?' in request.url and asked.append(request.url))
    page.goto(url + '/journal')
    expect(page.locator('#events .event-card').first).to_be_visible()
    page.get_by_role('button', name='The team').click()
    cards = page.locator('#events .event-card')
    expect(cards.locator('h3')).to_have_text(['A spare Rattata was let go', 'Partner grew to level 12 at the Day Care',
                                              'Togepi hatched from its Egg', 'Caught a partner'])
    expect(cards.locator('.event-label')).to_have_text(['Released', 'Day Care', 'Hatched', 'Caught'])
    types = parse_qs(urlsplit(asked[-1]).query)['types'][0].split(',')
    assert {'hatch', 'day_care', 'release'} <= set(types)


def test_an_opened_event_and_a_nurse_visit_are_left_out_and_the_results_stay(page, game):
    url, store, emu, _ = game
    for kind, title in [('event_return', 'Dojo rematch available'), ('event_return', 'Completed dojo rematch'),
                        ('event_return', 'Snorlax has returned!'), ('plan', 'PP heal at Indigo Plateau Lobby'),
                        ('plan', 'Healed before Lorelei')]:
        store.add_event(Event(kind, title), emu.snapshot, None, None)
    page.goto(url + '/journal')
    page.get_by_role('button', name='Everything').click()
    expect(page.locator('#events .event-card h3')).to_have_text(
        ['Healed before Lorelei', 'Snorlax has returned!', 'Completed dojo rematch', 'Caught a partner'])
    assert 'available' not in page.request.get(url + '/feed.xml?all=1').text()
    # The checks that count events still find them.
    assert len(store.events()) == 6


def test_a_gen_ii_registration_reads_as_a_pokedex_entry(page, game):
    url, store, emu, _ = game
    # Gold, Silver and Crystal log a gift, trade, hatch or evolution's new entry as a catch with this title.
    store.add_event(Event('catch', 'Chikorita joined the Pokédex', priority=4), emu.snapshot, None, None)
    store.add_event(Event('catch', 'Caught the legendary Suicune!', priority=5), emu.snapshot, None, None)
    page.goto(url + '/journal')
    cards = page.locator('#events .event-card')
    expect(cards.locator('h3')).to_have_text(['Caught the legendary Suicune!', 'Chikorita joined the Pokédex',
                                              'Caught a partner'])
    expect(cards.locator('.event-label')).to_have_text(['Caught', 'Pokédex entry', 'Caught'])


@pytest.mark.expected_errors(*refused('/api/events', 503))
def test_a_failed_refresh_keeps_the_entries_with_a_stale_note_and_retry(page, game):
    url, store, emu, _ = game
    page.clock.install()
    page.goto(url + '/journal')
    cards = page.locator('#events .event-card')
    expect(cards).to_have_count(1)
    stale = page.locator('#journal-stale')
    expect(stale).to_be_hidden()
    page.route('**/api/events?*', lambda route: route.fulfill(status=503, json={'detail': 'Busy'}))
    page.clock.fast_forward('00:16')
    expect(stale).to_be_visible()
    expect(stale).to_contain_text('could not refresh')
    expect(cards).to_have_count(1)
    page.unroute('**/api/events?*')
    store.add_event(Event('badge', 'Beat Brock! Got the Boulder Badge', priority=5), emu.snapshot, None, None)
    page.get_by_role('button', name='Try again').click()
    expect(stale).to_be_hidden()
    expect(cards).to_have_count(2)
