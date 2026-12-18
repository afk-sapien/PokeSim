"""Journal subpages show durable stats at phone and desktop sizes."""
from dataclasses import replace
import re
import time

import pytest
from test_flows import expect

from pokesim.statistics import StatisticsTracker


@pytest.mark.parametrize('width,theme', [(1280, 'light'), (320, 'dark')])
def test_journal_entries_and_stats(page, game, width, theme):
    url, store, emu, _ = game
    tracker = StatisticsTracker(store)
    now = time.time()
    tracker.observe(emu.snapshot, now=now - 3600)
    tracker.observe(replace(emu.snapshot, frame=930, x=6), now=now - 3599)
    tracker.value['counters']['steps'] = 10_000_000_000
    tracker.flush(now=now)
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/journal')
    page.get_by_role('button', name=theme.title(), exact=True).click()
    expect(page.locator('#events')).to_be_visible()
    assert page.locator('#road').count() == 0
    page.get_by_role('navigation', name='Main navigation').get_by_role('link', name='Stats').click()
    expect(page.get_by_role('heading', name='Adventure stats')).to_be_visible()
    # What the adventure is doing now comes first, from the live answer every page already reads.
    expect(page.locator('#stats-now')).to_be_visible()
    expect(page.locator('#stats-playback')).to_have_text('Running')
    expect(page.locator('#stats-place')).to_contain_text(emu.snapshot.map_name)
    expect(page.locator('#stats-registered')).to_have_text('1/151')
    expect(page.locator('#stats-badges')).to_have_text('0/8')
    assert page.locator('#events').count() == 0
    # Red, Blue and Yellow explain why wild shinies and perfect finds stay at zero with fair wild DVs off.
    expect(page.locator('#stats-wild-dv-note')).to_contain_text('cannot be shiny or perfect')
    # One history chart, chosen from a list, in place of nineteen.
    metric = page.locator('#history-metric')
    chart = page.locator('#history-chart')
    expect(metric).to_have_value('progress:owned')
    expect(chart).to_contain_text('Pokédex registered')
    assert page.locator('.progress-chart').count() == 1
    metric.select_option('stats:steps')
    expect(chart).to_contain_text('10,000,000,000')
    metric.select_option('stats:collection_power')
    expect(chart).to_contain_text('Total collection Stat Power')
    assert page.locator('.progress-chart').count() == 1
    assert page.locator('#history-chart .progress-label').evaluate_all(
        'labels => labels.every(label => label.scrollWidth <= label.clientWidth)')
    # Identity values are not shown: no DV score and no Potential charts.
    expect(page.locator('main')).not_to_contain_text('DV score')
    assert metric.locator('option[value="stats:average_dv"], option[value="stats:high_quality_held"]').count() == 0
    # The long lists wait in closed disclosures.
    assert page.locator('main details').count() == 6
    assert page.locator('main details[open]').count() == 0
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.screenshot(path=f'/tmp/pokesim-journal-stats-{width}.png', full_page=True)
    page.get_by_role('navigation', name='Main navigation').get_by_role('link', name='Journal').click()
    expect(page.locator('#events')).to_contain_text('Caught a partner')


@pytest.mark.parametrize('marathon, shown', [(None, False), ({}, True)])
def test_marathons_chart_is_only_for_games_with_the_race(page, game, marathon, shown):
    url, _, _, _ = game
    now = time.time()
    page.route('**/api/statistics', lambda route: route.fulfill(json={
        'started_at': now - 3600, 'updated_at': now, 'marathon': marathon,
        'current': {'captures': 3, 'marathons': 0},
        'history': [{'ts': now - 3600, 'captures': 1, 'marathons': 0}, {'ts': now, 'captures': 3, 'marathons': 0}],
    }))
    page.goto(url + '/stats')
    # The capture counter includes custom gifts, so it is named for both.
    expect(page.locator('#history-metric option[value="stats:captures"]')).to_have_text('Catches and gifts')
    expect(page.locator('#history-metric option[value="stats:marathons"]')).to_have_count(1 if shown else 0)


@pytest.mark.parametrize('generation, label', [(None, 'Sampled steps (legacy)'), (2, 'Steps walked')])
def test_steps_chart_names_what_each_generation_counts(page, game, generation, label):
    url, _, _, _ = game
    now = time.time()
    page.route('**/api/statistics', lambda route: route.fulfill(json={
        'started_at': now - 3600, 'updated_at': now, 'generation': generation, 'marathon': None,
        'current': {'steps': 40}, 'history': [{'ts': now - 3600, 'steps': 10}, {'ts': now, 'steps': 40}],
    }))
    page.goto(url + '/stats')
    expect(page.locator('#history-metric option[value="stats:steps"]')).to_have_text(label)
    page.locator('#history-metric').select_option('stats:steps')
    row = page.locator('#history-chart .progress-row')
    expect(row).to_contain_text(label)
    expect(row.locator('.readout')).to_have_text('40')


def test_unavailable_current_value_is_not_replaced_by_historical_value(page, game):
    url, _, _, _ = game
    now = time.time()
    page.route('**/api/statistics', lambda route: route.fulfill(json={
        'started_at': now - 3600, 'updated_at': now,
        'current': {'collection_power': None, 'average_level': 31},
        'history': [{'ts': now - 3600, 'collection_power': 12345, 'average_level': 30},
                    {'ts': now, 'collection_power': None, 'average_level': 31}],
    }))
    page.goto(url + '/journal/stats')
    metric = page.locator('#history-metric')
    row = page.locator('#history-chart .progress-row')
    metric.select_option('stats:collection_power')
    expect(row.locator('.readout')).to_have_text('Not recorded')
    metric.select_option('stats:average_level')
    expect(row).to_contain_text('+1 since first record')
    expect(row.locator('.trend-scale')).to_have_text('29 to 32')
    expect(page.locator('#statistics-window')).not_to_be_empty()


def test_a_goal_with_no_recorded_value_reads_as_not_recorded(page, game):
    url, _, _, _ = game
    page.route('**/api/progress', lambda route: route.fulfill(json=[
        {'ts': time.time() - 60, 'badges': 0, 'owned': 1, 'level100': None, 'perfect': None, 'league': 0}]))
    page.goto(url + '/stats')
    expect(page.locator('#stats-level100')).to_have_text('Not recorded')
    page.locator('#history-metric').select_option('progress:level100')
    row = page.locator('#history-chart .progress-row')
    expect(row.locator('.readout')).to_have_text('Not recorded')
    expect(row.locator('svg')).to_have_attribute('aria-label', 'Level 100 species: not recorded')


@pytest.mark.parametrize('width', [1280, 390])
def test_right_now_shows_the_goal_the_live_page_shows(page, game, monkeypatch, width):
    url, _, emu, _ = game
    original = emu.status
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'strategy': {
        'collection': {'version': 'red'}, 'goal': {'key': 'train', 'title': 'Train to level 30'},
        'reason': 'Train to level 30 before the Cerulean Gym'}})
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    expect(page.locator('#stats-goal')).to_have_text('Train to level 30')
    expect(page.locator('#stats-goal-detail')).to_have_text('Train to level 30 before the Cerulean Gym')
    expect(page.locator('#stats-playback')).to_have_text('Running')
    # The goal and playback sit above the records, and the Pokédex and badges sit beside recent progress on a wide screen.
    now = page.locator('#stats-now').bounding_box()
    progress = page.locator('#stats-progress').bounding_box()
    recent = page.locator('section[aria-labelledby="recent-heading"]').bounding_box()
    assert now['y'] < progress['y']
    assert (progress['y'] == recent['y']) if width > 860 else (progress['y'] < recent['y'])
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width', [1280, 320])
def test_right_now_shows_the_running_hunt_and_its_encounters(page, game, monkeypatch, width):
    from pokesim.progress_events import GoalWatch, encounter
    from pokesim.state.journal import add_encounters
    url, store, emu, _ = game
    clock = [1000]
    monkeypatch.setattr(store, 'clock', lambda: clock[0], raising=False)
    monkeypatch.setattr(store, 'goal_watch', GoalWatch(), raising=False)
    store.goal_watch.observe(store, 'safari:123', '', (123, 220, 'safari'), 220, 'safari')
    with store.transaction() as db:
        add_encounters(db, 'safari:123', 0, 1200, 3)
    clock[0] += (2 * 3600 + 14 * 60) * 60
    encounter(store, 123)
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    hunt = page.locator('#stats-hunt')
    expect(page.locator('#stats-hunt-title')).to_have_text('Hunting for Scyther')
    expect(page.locator('#stats-hunt-where')).to_have_text('Safari Zone Center · Safari')
    expect(page.locator('#stats-hunt-count')).to_have_text(
        '1,201 wild encounters on this goal, 4 of them Scyther · 2h 14m of game time')
    # The player is still in Viridian City, so the hunt's place stands alone and no second line names another map.
    expect(page.locator('#stats-place')).to_be_hidden()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    # A stopped adventure runs no hunt, so the last one is not shown as running, and the save's map comes back.
    original = emu.status
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'stopped': True})
    page.reload()
    expect(page.locator('#stats-playback')).to_have_text('Stopped')
    expect(hunt).to_be_hidden()
    expect(page.locator('#stats-place')).to_have_text(f'Saved in {emu.snapshot.map_name}.')
    expect(page.locator('#stats-place')).to_be_visible()


@pytest.mark.parametrize('width', [1280, 390])
def test_training_counts_the_partners_level_and_a_battle_step_is_left_to_live(page, game, monkeypatch, width):
    url, _, emu, _ = game
    original = emu.status
    level = original()['game']['party'][0]['level']
    plan = {'trainee': 0, 'trainee_goal': 30, 'reason': 'Use TACKLE'}
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'strategy': {
        'collection': {'version': 'red'}, 'objective': {'id': 'collect_train', 'title': 'Train to level 30'}, **plan}})
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    detail = page.locator('#stats-goal-detail')
    expect(page.locator('#stats-goal')).to_have_text('Train to level 30')
    # The level comes from the party, so it moves with every level up, and the move in battle never shows.
    expect(detail).to_have_text(f'Level {level} of 30')
    plan.update(reason=f'Level {level - 1} of 30. Stay with this partner while training is productive')
    page.reload()
    expect(detail).to_have_text(f'Level {level} of 30')
    # Outside training a bare move is left to Live, and a reason that explains the goal stays.
    plan.update(trainee=None, trainee_goal=None, reason='Use THUNDERBOLT')
    page.reload()
    expect(page.locator('#stats-goal')).to_have_text('Train to level 30')
    expect(detail).to_have_text('')
    plan.update(reason='Use Moon Stone')
    page.reload()
    expect(detail).to_have_text('Use Moon Stone')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_a_long_stopped_adventure_dates_its_last_achievement_in_days_then_by_date(page, game, monkeypatch):
    url, _, emu, _ = game
    original = emu.status
    age = [5 * 3600]
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'stopped': True, 'progress': {
        **(original().get('progress') or {}), 'last_achievement': {'title': 'Caught Scyther!', 'age_seconds': age[0]}}})
    line = page.locator('#stats-achievement')
    page.goto(url + '/stats')
    expect(line).to_have_text('Last achievement: Caught Scyther!, 5h ago.')
    age[0] = 518 * 3600
    page.reload()
    expect(line).to_have_text('Last achievement: Caught Scyther!, 21 days ago.')
    # Past about two months the line names the day, never hundreds of hours or days.
    age[0] = 90 * 86400
    page.reload()
    day = page.evaluate("new Date(Date.now() - 90 * 86400000).toLocaleDateString(undefined, "
                        "{year: 'numeric', month: 'short', day: 'numeric'})")
    expect(line).to_have_text(f'Last achievement: Caught Scyther!, on {day}.')


@pytest.mark.parametrize('width', [1280, 320])
def test_stats_party_shows_who_is_travelling_without_moves_or_dvs(page, game, monkeypatch, width):
    url, _, emu, _ = game
    original = emu.status
    party = [{**original()['game']['party'][0], 'dvs': [15, 14, 13, 12, 11],
              'move_details': [{'name': 'Tackle', 'type': 'Normal', 'pp': 30, 'max_pp': 35}]}]
    egg = {**party[0], 'egg': True, 'egg_cycles': 7}
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'game': {**original()['game'], 'party': party}})
    mon = party[0]
    name = mon['nick'] if mon['nick'].upper() != mon['name'].upper() else mon['name']
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    cards = page.locator('#stats-party > li')
    expect(page.locator('#stats-party-count')).to_have_text('1 in the party')
    expect(cards).to_have_count(1)
    expect(cards.first.locator('.name')).to_have_text(name)
    expect(cards.first.locator('.lv')).to_have_text(f"LV{mon['level']}")
    # The species sits under the nickname as on Live, alone: no types, status or Pokédex number.
    assert name != mon['name']
    expect(cards.first.locator('.mon-id')).to_have_text(mon['name'])
    expect(cards.first.locator('.mon-id')).to_be_visible()
    # Experience is the only meter: no health, moves, DVs or details button, even in titles or labels.
    expect(cards.first.locator('[role="meter"]')).to_have_attribute('aria-label', f'{name} progress to next level')
    expect(page.locator('#stats-party').locator('.move, .mon-moves, .dv, .mon-open, [data-partner]')).to_have_count(0)
    html = page.locator('#stats-party').inner_html()
    assert not any(word in html for word in ('Tackle', 'DV', 'health')), html
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    # An Egg shows its cycles and the steps they take, 256 a cycle.
    party.append(egg)
    page.reload()
    expect(cards).to_have_count(2)
    expect(page.locator('#stats-party-count')).to_have_text('2 in the party')
    expect(cards.nth(1)).to_contain_text('7 egg cycles')
    expect(cards.nth(1)).to_contain_text('About 1,792 steps')
    expect(cards.nth(1).locator('.lv, img, .mon-id')).to_have_count(0)
    # No partner yet: the one placeholder, not six empty bays.
    party.clear()
    page.reload()
    expect(page.locator('#stats-party-count')).to_have_text('No party yet')
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text('The first partner will appear here.')
    # Live keeps the full bay: health, moves, DV lamps, the details button and a bay per slot.
    party.append(mon)
    page.goto(url + '/')
    expect(page.locator('#party > li')).to_have_count(6)
    expect(page.locator('#party .mon-open')).to_have_count(1)
    expect(page.locator('#party .move .nm')).to_have_text('Tackle')
    expect(page.locator('#party .dv')).to_have_attribute('aria-label', 'DV rating 3 of 4')
    expect(page.locator('#party [role="meter"]')).to_have_count(2)


@pytest.mark.parametrize('width, rows', [(1440, [3, 3]), (1280, [3, 3]), (700, [2, 2, 2]), (390, [1] * 6)])
def test_a_full_stats_party_sits_in_even_rows(page, game, monkeypatch, width, rows):
    url, _, emu, _ = game
    original = emu.status
    first = original()['game']['party'][0]
    party = [{**first, 'nick': f'MON{index}'} for index in range(6)]
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'game': {**original()['game'], 'party': party}})
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    cards = page.locator('#stats-party > li')
    expect(cards).to_have_count(6)
    tops = [round(box['y']) for box in cards.evaluate_all('cards => cards.map(card => card.getBoundingClientRect())')]
    # A full party never wraps 5 and 1: three abreast at desktop, two on a narrow window, one on a phone.
    assert [tops.count(top) for top in sorted(set(tops))] == rows, tops
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width', [1280, 320])
def test_stats_party_marks_the_partner_in_training(page, game, monkeypatch, width):
    url, _, emu, _ = game
    original = emu.status
    first = original()['game']['party'][0]
    party = [first, {**first, 'nick': 'SECOND'}, {**first, 'egg': True, 'egg_cycles': 3}]
    state = {'trainee': 1, 'stopped': False}

    def status():
        base = original()
        return {**base, 'stopped': state['stopped'], 'game': {**base['game'], 'party': party},
                'strategy': {**(base.get('strategy') or {}), 'trainee': state['trainee']}}
    monkeypatch.setattr(emu, 'status', status)
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    cards = page.locator('#stats-party > li')
    expect(cards).to_have_count(3)
    # Only the partner the planner names carries the tag and the signal edge, after its species.
    expect(cards.nth(1)).to_have_class(re.compile(r'\bmon--trainee\b'))
    expect(cards.nth(1).locator('.mon-id')).to_have_text(f"{first['name']}Training")
    expect(page.locator('#stats-party .mon--trainee')).to_have_count(1)
    expect(page.locator('#stats-party .tag--trainee')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    # An Egg never trains, no slot is in training, and a stopped adventure trains no one.
    for trainee, stopped in ((2, False), (None, False), (1, True)):
        state.update(trainee=trainee, stopped=stopped)
        page.reload()
        expect(page.locator('#stats-playback')).to_have_text('Stopped' if stopped else 'Running')
        expect(cards).to_have_count(3)
        expect(page.locator('#stats-party .mon--trainee, #stats-party .tag--trainee')).to_have_count(0)


def test_recent_progress_offers_a_window_since_the_last_visit(page, game):
    url, *_ = game
    asked = []
    page.on('request', lambda request: asked.append(request.url))
    page.goto(url + '/stats')
    # A first visit has no last visit to count from, so the choice is not offered and nothing is sent.
    expect(page.locator('#recent-note')).not_to_be_empty()
    expect(page.locator('#recent-period option')).to_have_count(2)
    assert not any('since=' in seen for seen in asked)
    first = page.evaluate("Object.entries(localStorage).find(([key]) => key.startsWith('pokesim:stats-visit:'))")
    assert first and int(first[1]) <= time.time()
    # The next visit counts from the first. The moment goes only to this page's statistics request.
    page.evaluate(f"localStorage.setItem('{first[0]}', '{int(first[1]) - 3600}')")
    asked.clear()
    page.reload()
    page.locator('#recent-period').select_option('last')
    expect(page.locator('#recent-period option:checked')).to_have_text('Since last visit')
    expect(page.locator('#recent-note')).to_contain_text('Since your last visit,')
    expect(page.locator('#recent-list .micro')).to_have_count(4)
    sent = [seen for seen in asked if 'since=' in seen]
    assert sent and all(f'/api/statistics?since={int(first[1]) - 3600}' in seen for seen in sent), sent
    # A view the server answered moves the last visit on to now.
    assert int(page.evaluate(f"localStorage.getItem('{first[0]}')")) >= int(first[1])


@pytest.mark.parametrize('width', [1280, 320])
def test_recent_progress_links_the_periods_moments_to_the_journal(page, game, width):
    from pokesim.state import journal
    url, store, *_ = game
    now = time.time()
    with store.transaction() as db:
        # The test game's own first catch is newer, and a period names one moment of each kind.
        db.execute('DELETE FROM events')
        caught = journal.add(db, now - 900, 'catch', 'Caught Scyther!', '', 1, 4, '')
        journal.add(db, now - 3 * 86400, 'badge', 'Beat Brock! Got the Boulder Badge', '', 1, 5, '')
        journal.add(db, now - 600, 'champion', 'Champion! League victory #3', '', 1, 5, '')
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    moments = page.locator('#recent-moments a')
    expect(moments).to_have_count(1)
    expect(moments.first).to_contain_text('Caught Scyther!')
    assert moments.first.get_attribute('href').endswith(f'/events/{caught}')
    expect(moments.first.locator('img')).to_have_attribute('src', re.compile(r'/sprites/123\.png'))
    expect(page.locator('#recent-moments-empty')).to_be_hidden()
    page.locator('#recent-period').select_option('week')
    expect(moments).to_have_count(2)
    expect(moments.nth(1)).to_contain_text('Boulder Badge')
    expect(moments.nth(1).locator('img')).to_have_count(0)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    # A period with nothing to name says so.
    key = page.evaluate("Object.keys(localStorage).find((key) => key.startsWith('pokesim:stats-visit:'))")
    page.evaluate(f"localStorage.setItem('{key}', '{int(now) - 60}')")
    page.reload()
    page.locator('#recent-period').select_option('last')
    expect(page.locator('#recent-moments')).to_be_hidden()
    expect(page.locator('#recent-moments-empty')).to_have_text('No new recorded milestones since your last visit.')


@pytest.mark.parametrize('width', [1280, 390])
def test_a_stopped_new_adventure_names_no_goal_and_draws_no_one_point_history(page, game, monkeypatch, width):
    url, _, emu, _ = game
    original = emu.status
    # A stopped adventure reports its start-up goal, which is not the goal it last worked on.
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'stopped': True, 'strategy': {
        'collection': {'version': 'red'}, 'goal': {'key': 'boot', 'title': 'Start the adventure'},
        'reason': 'Wait for the game to become ready'}})
    now = time.time()
    page.route('**/api/progress', lambda route: route.fulfill(json=[]))
    page.route('**/api/statistics', lambda route: route.fulfill(json={
        'started_at': now, 'updated_at': now, 'marathon': {}, 'current': {'captures': 0},
        'history': [{'ts': now, 'captures': 0}],
        'recent': {'day': {'since': now - 86400, 'until': now, 'catches': 0, 'catches_since': now,
                           'progress_since': None, 'partial': True, 'league': None, 'registered': None,
                           'level100': None}}}))
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    expect(page.locator('#stats-playback')).to_have_text('Stopped')
    expect(page.locator('#stats-goal')).to_have_text('Not playing right now.')
    # One sample is not a history yet, so no flat line stands in for one.
    expect(page.locator('#statistics-status')).to_have_text('History appears once the adventure starts moving.')
    expect(page.locator('#history-picker')).to_be_hidden()
    # No collection record exists yet, so the note says so instead of naming an unknown date.
    expect(page.locator('#recent-note')).to_contain_text('No collection records yet.')
    expect(page.locator('#recent-note')).not_to_contain_text('Date unknown')


@pytest.mark.parametrize('width', [320, 1280])
def test_legendary_return_progress_is_readable_and_lists_available_hunts(page, game, width):
    from pokesim import return_claims
    from pokesim.legendary_returns import KEY, STEPS
    url, store, _, _ = game
    store.set(STEPS, {'available': True, 'total': 1250000, 'started_at': time.time()})
    store.set(KEY, {'cycle': 1, 'interval': 1000000, 'next_at': 2000000})
    with store.transaction() as db:
        return_claims.deliver(db, 150, None)
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/journal/stats')
    card = page.locator('#event-return-list [data-return=legendary]')
    expect(card).to_be_visible()
    expect(card).to_contain_text('750,000 steps until the next return')
    expect(card).to_contain_text('Mewtwo available')
    expect(card.locator('.return-state')).to_have_text('Ready')
    expect(card.locator('progress')).to_have_attribute('value', '250000')
    assert page.locator('#legendary-returns').count() == 0
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.screenshot(path=f'/tmp/pokesim-legendary-returns-{width}.png', full_page=True)


@pytest.mark.parametrize('width', [320, 1280])
def test_marathon_records_and_current_clock(page, game, monkeypatch, width):
    from pokesim.policies.collection import Collection
    from pokesim.policies import marathon
    url, _, emu, _ = game
    collection = Collection()
    collection.marathon_records = {'completed': 2, 'best_frames': 75360,
                                  'last': {'frames': 75360, 'finished': True, 'personal_best': True}}
    collection.project = marathon.candidate()
    collection.project.update(checkpoint=5, race_frames=3660)
    collection.project['gains']['checkpoints'] = 4
    original = emu.status
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'strategy': {'collection': collection.details()}})
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/journal/stats')
    expect(page.locator('#marathon-best')).to_have_text('20:56')
    expect(page.locator('#marathon-current')).to_have_text('1:01')
    expect(page.locator('#marathon-checkpoints')).to_have_text('4 of 11 checkpoints')
    expect(page.locator('#marathon-last')).to_have_text('20:56')
    expect(page.locator('#marathon-result')).to_have_text('Finished, personal best')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.screenshot(path=f'/tmp/pokesim-marathon-records-{width}.png', full_page=True)
    collection.marathon_records['last'] = {'frames': 3600, 'finished': False}
    collection.project = None
    page.reload()
    expect(page.locator('#marathon-best')).to_have_text('20:56')
    expect(page.locator('#marathon-current')).to_have_text('Not racing')
    expect(page.locator('#marathon-result')).to_have_text('Did not finish')
    collection.marathon_records = {}
    collection.project = marathon.candidate()
    page.reload()
    expect(page.locator('#marathon-best')).to_have_text('No finish yet')
    expect(page.locator('#marathon-current')).to_have_text('Heading to start')
    expect(page.locator('#marathon-last')).to_have_text('No attempts yet')


@pytest.mark.parametrize('width', [320, 780, 1280])
def test_step_activity_and_mew_progress(page, game, width):
    url, _, _, _ = game
    page.set_viewport_size({'width': width, 'height': 1000})
    data = {'history': [], 'event_returns': {'enabled': True, 'interval': 100000, 'activities': [
        {'key': 'eevee', 'ready': False, 'remaining': 25000},
        {'key': 'dojo', 'ready': True, 'remaining': 0},
        {'key': 'fossil', 'ready': False, 'remaining': 0},
        {'key': 'trade_4', 'ready': True, 'remaining': 0},
        {'key': 'trade_5', 'ready': True, 'remaining': 0},
        {'key': 'trade_6', 'ready': True, 'remaining': 0}]},
        'mew_returns': {'enabled': True, 'interval': 1000000, 'league_required': False, 'remaining': 265775}}
    # A reload is a second visit, which asks with ?since= for the window since the last one.
    page.route('**/api/statistics*', lambda route: route.fulfill(json=data))
    page.goto(url + '/journal/stats')
    expect(page.locator('[data-return="dojo"]')).to_contain_text('Ready to revisit')
    expect(page.locator('[data-return="fossil"]')).to_contain_text('Pending')
    expect(page.locator('[data-return="fossil"]')).not_to_contain_text('Ready to revisit')
    expect(page.locator('[data-return="eevee"] progress')).to_have_attribute('value', '75000')
    expect(page.locator('[data-return="mew"] progress')).to_have_attribute('value', '734225')
    expect(page.locator('#event-return-summary')).to_have_text('4 ready to revisit')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.locator('#event-returns').screenshot(path=f'/tmp/pokesim-return-cards-{width}.png')
    page.get_by_role('button', name='Dark', exact=True).click()
    page.locator('#event-returns').screenshot(path=f'/tmp/pokesim-return-cards-{width}-dark.png')
    data['mew_returns'].update(league_required=True, remaining=0)
    page.reload()
    expect(page.locator('[data-return="mew"]')).to_contain_text('Win the League')
    expect(page.locator('[data-return="mew"] progress')).to_have_attribute('value', '1000000')
    data['mew_returns'].update(first_gift=True, league_required=False)
    page.reload()
    expect(page.locator('[data-return="mew"]')).to_contain_text('Become Champion')
    assert page.locator('[data-return="mew"] progress').count() == 0
    data['event_returns'].update(activities=[])
    data['mew_returns'].update(enabled=False)
    page.reload()
    expect(page.locator('#event-return-list')).to_contain_text('Complete original events')
    data['event_returns'].update(enabled=False)
    page.reload()
    expect(page.locator('#event-returns')).not_to_be_visible()
    data['legendary_returns'] = {'enabled': True, 'available': True, 'ready': [],
                                 'remaining': 750000, 'interval': 1000000}
    page.reload()
    expect(page.locator('#event-returns')).to_be_visible()
    expect(page.locator('#event-return-list .return-card')).to_have_count(1)
    expect(page.locator('[data-return="legendary"] .return-value')).to_have_text('750,000')
    expect(page.locator('[data-return="legendary"] .return-state')).to_have_text('Walking')
    expect(page.locator('#event-return-summary')).to_have_text('0 ready to revisit')
    data['legendary_returns']['available'] = False
    page.reload()
    expect(page.locator('#event-returns')).not_to_be_visible()


@pytest.mark.parametrize('width', [320, 1280])
def test_pokedex_coverage_and_journal_individual_counts(page, game, width):
    from pokesim import catches, shiny
    from pokesim.milestones import MilestoneTracker
    from pokesim.strategy_data import SPECIES
    url, store, emu, _ = game
    sid = lambda dex: next(key for key, mon in SPECIES.items() if mon['dex'] == dex)
    base = emu.snapshot.party[0]
    emu.snapshot = replace(emu.snapshot, party=(
        replace(base, species=sid(3), dvs=(15,) * 5),
        replace(base, species=sid(134), dvs=(0, 10, 10, 10, 10))))
    tracker = MilestoneTracker(store)
    tracker.observe(emu.snapshot)
    tracker.observe(emu.snapshot)
    store.set(catches.KEY, {'total': 42, 'counts': {'3': 42}, 'available': True,
                            'complete_history': False, 'started_at': time.time()})
    store.set(shiny.KEY, {**shiny.empty(), 'seen': 7, 'acquired': 4, 'available': True,
                          'acquired_species': [134], 'seen_species': [150]})
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/pokedex')
    expect(page.locator('#sum-perfect')).to_have_text('3/151')
    expect(page.locator('#sum-shiny')).to_have_text('2/151')
    assert page.locator('.bank .readout').count() == 5
    assert all(text.endswith('/151') for text in page.locator('.bank .readout').all_text_contents())
    assert page.locator('#sum-caught, .shiny-collection').count() == 0
    page.locator('#status-filter').select_option('perfect')
    expect(page.locator('.dex-card')).to_have_count(3)
    page.locator('#status-filter').select_option('shiny')
    expect(page.locator('.dex-card')).to_have_count(2)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=f'/tmp/pokesim-collection-dex-{width}.png', full_page=True)
    page.goto(url + '/journal/stats')
    expect(page.locator('#stats-caught')).to_have_text('42')
    expect(page.locator('#stats-perfect')).to_have_text('1+')
    expect(page.locator('#stats-shiny-seen')).to_have_text('7')
    expect(page.locator('#stats-shiny-acquired')).to_have_text('4')
    expect(page.locator('#stats-shiny-held')).to_have_text('1')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=f'/tmp/pokesim-collection-stats-{width}.png', full_page=True)


@pytest.mark.parametrize('width', [320, 1280])
def test_stats_overview_milestones_and_recent_selector(page, game, monkeypatch, width):
    from pokesim.adventure_records import RecordTracker
    from pokesim.legendary_returns import STEPS
    url, store, emu, _ = game
    tracker = RecordTracker(store)
    for _ in range(2):
        tracker.observe(emu.snapshot)
    emu.snapshot = replace(emu.snapshot, badges=1)
    for _ in range(2):
        tracker.observe(emu.snapshot, {'seconds': 7380})
    store.set(STEPS, {'available': True, 'total': 123456, 'started_at': time.time()})
    original = emu.status
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'play_clock': {'seconds': 999000, 'lower_bound': True},
                                               'league_rewards': {'wins': 123}})
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/journal/stats')
    expect(page.locator('#stats-playtime')).to_have_text('277h 30m+')
    expect(page.locator('#stats-league')).to_have_text('123')
    expect(page.locator('[data-milestone="first_badge"]')).to_contain_text('2h 3m')
    expect(page.locator('[data-milestone="champion"]')).to_contain_text('Not reached')
    # The strongest Pokémon stays. The DV score card is gone because identity values are not shown.
    expect(page.locator('#stats-highlights a')).to_have_count(1)
    assert page.locator('#stats-highlights a').first.get_attribute('href').startswith('/pc?scope=all')
    expect(page.locator('#stats-highlights')).not_to_contain_text('DV')
    page.locator('#recent-period').select_option('week')
    expect(page.locator('#recent-note')).to_contain_text('Partial history')
    expect(page.locator('#recent-list')).to_contain_text('Catches and gifts')
    expect(page.locator('#collection-details .readout').first).to_be_visible()
    # Milestones show how many are reached while closed, and the travel list opens on request.
    expect(page.locator('#milestone-summary')).to_have_text('1 of 7 reached')
    expect(page.locator('#activity-list')).to_be_hidden()
    page.locator('#activity-details summary').click()
    expect(page.locator('#activity-list')).to_be_visible()
    expect(page.locator('#activity-list')).to_contain_text('123,456')
    expect(page.locator('[data-tally="trainer_win_rate"]')).to_contain_text('No battles yet')
    page.evaluate('scrollTo(0, 0)')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=f'/tmp/pokesim-stats-overview-{width}.png', full_page=True)


@pytest.mark.parametrize('width', [1280, 320])
def test_battle_tallies_outlive_a_pruned_journal(page, game, width):
    from pokesim.events import Event
    url, store, emu, _ = game
    for kind, title in (('trainer', 'Defeated Brock'), ('trainer', 'Defeated Misty'), ('blackout', 'Blacked out!'),
                        ('faint', 'BULBASAUR fainted'), ('evolve', 'BULBASAUR evolved into Ivysaur!')):
        store.add_event(Event(kind, title), emu.snapshot, None, None)
    with store.lock, store.db:
        store.db.execute('UPDATE events SET ts = 0')
    store.prune_events(1)
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    expect(page.locator('[data-tally="trainers_defeated"]')).to_contain_text('2')
    expect(page.locator('[data-tally="trainer_win_rate"]')).to_contain_text('66.7%')
    expect(page.locator('[data-tally="blackouts"]')).to_contain_text('1')
    expect(page.locator('[data-tally="faints"]')).to_contain_text('1')
    expect(page.locator('[data-tally="evolutions"]')).to_contain_text('1')
    expect(page.locator('[data-tally="releases"]')).to_contain_text('0')
    expect(page.locator('#tally-note')).to_contain_text('kept when old entries are pruned')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width', [1280, 320])
def test_shiny_log_lists_each_shiny_newest_first_with_its_date(page, game, width):
    from pokesim import shiny
    url, store, _, _ = game
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    expect(page.locator('#stats-catch-pace')).not_to_have_text('—')
    assert page.locator('#shiny-log').is_hidden()
    with store.lock, store.db:
        shiny.initialize(store.db)
        # A receipt kept before dates were recorded.
        store.db.execute("INSERT INTO shiny_receipts(kind, fingerprint, dex) VALUES ('seen', 'old', 129)")
        shiny.record(store.db, 'acquired', 'new', 25)
    page.reload()
    rows = page.locator('#shiny-log-list li')
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text('Acquired')
    expect(rows.first).to_have_attribute('data-dex', '25')
    expect(rows.last).to_contain_text('Seen in the wild, Date unknown')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width', [1280, 320])
def test_shiny_log_shows_the_newest_and_loads_older_ones_with_a_species_summary(page, game, width):
    from pokesim import shiny
    url, store, _, _ = game
    page.set_viewport_size({'width': width, 'height': 900})
    with store.lock, store.db:
        shiny.initialize(store.db)
        for index in range(12):
            shiny.record(store.db, 'seen', f'wild-{index}', 129 if index % 3 else 25)
        shiny.record(store.db, 'acquired', 'gift', 25)
    page.goto(url + '/stats')
    rows = page.locator('#shiny-log-list li')
    # Five rows keep Return visits and the history chart close under the log on a phone.
    expect(rows).to_have_count(5)
    expect(rows.first).to_contain_text('Acquired')
    expect(page.locator('#shiny-log-count')).to_have_text('13 entries, 2 species, newest first')
    summary = page.locator('#shiny-species li')
    expect(summary).to_have_count(2)
    expect(summary.first).to_have_attribute('data-dex', '129')
    expect(summary.first).to_contain_text('8 seen')
    expect(summary.last).to_contain_text('4 seen, 1 acquired')
    more = page.locator('#shiny-log-more')
    expect(more).to_be_visible()
    more.click()
    expect(rows).to_have_count(13)
    expect(rows.last).to_have_attribute('data-dex', '25')
    expect(more).to_be_hidden()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width', [320, 360, 390])
@pytest.mark.parametrize('tab', ['journal', 'stats'])
def test_phone_tabs_show_the_current_tab_whole_and_cut_no_label_at_the_start(page, game, width, tab):
    url, _, _, _ = game
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(f'{url}/{tab}')
    expect(page.get_by_role('heading', level=1)).to_have_text('Adventure stats' if tab == 'stats' else 'Notes from the road')
    strip = page.locator('.rail nav[aria-label="Main navigation"]').evaluate('''nav => {
      const box = nav.getBoundingClientRect(), left = box.left + nav.clientLeft
      const label = tab => { const range = document.createRange(); range.selectNodeContents(tab); return range.getBoundingClientRect() }
      return {left, right: left + nav.clientWidth, overflows: nav.scrollWidth > nav.clientWidth,
              tabs: [...nav.children].map(tab => ({name: tab.textContent, current: tab.hasAttribute('aria-current'),
                                                   box: tab.getBoundingClientRect().toJSON(), label: label(tab).toJSON()}))}
    }''')
    # Six tabs do not fit on a phone, so the strip scrolls to bring a late tab into view.
    assert strip['overflows']
    current = next(tab for tab in strip['tabs'] if tab['current'])
    assert strip['left'] - 1 <= current['box']['left'] and current['box']['right'] <= strip['right'] + 1
    # Each label at the start of the strip is whole or scrolled out of sight, never cut through.
    cut = [tab['name'] for tab in strip['tabs'] if tab['label']['left'] < strip['left'] - 1 < tab['label']['right'] - 2]
    assert cut == []


@pytest.mark.parametrize('width', [1280, 320])
def test_money_panel_shows_earned_spent_and_each_source(page, game, width):
    url, store, emu, _ = game
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    expect(page.locator('[data-money="earned"]')).to_contain_text('Not tracked')
    expect(page.locator('#money-note')).to_contain_text('once this version runs')
    tracker = StatisticsTracker(store)
    now = time.time()
    party = tuple(replace(mon, hp=0) for mon in emu.snapshot.party)
    for frame, money, in_battle, fainted in ((10, 3000, 0, False), (40, 12_003_000, 2, False),
                                             (70, 12_002_000, 0, False), (100, 12_002_000, 0, True),
                                             (130, 6_001_000, 0, False)):
        snapshot = replace(emu.snapshot, frame=frame, money=money, in_battle=in_battle,
                           party=party if fainted else emu.snapshot.party)
        tracker.observe(snapshot, now=now)
    tracker.flush(now=now)
    page.reload()
    expect(page.locator('[data-money="earned"]')).to_contain_text('₽12,000,000')
    expect(page.locator('[data-money="spent"]')).to_contain_text('₽6,002,000')
    expect(page.locator('[data-money="net"]')).to_contain_text('₽5,998,000')
    expect(page.locator('[data-money="shops"]')).to_contain_text('₽1,000')
    expect(page.locator('[data-money="blackouts"]')).to_contain_text('₽6,001,000')
    expect(page.locator('[data-money="other"]')).to_contain_text('₽0')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width', [1280, 320])
def test_goal_panel_shows_the_current_goal_shares_and_stand_downs(page, game, width):
    from pokesim.goal_time import GoalTime
    from pokesim.planning.monitor import STAND_DOWNS, STOOD_DOWN
    url, store, _, _ = game
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    expect(page.locator('#goal-current')).to_contain_text('No goal recorded yet')
    expect(page.locator('#goal-note')).to_contain_text('once this version runs')
    tracker = GoalTime(store)
    now = time.time()
    long = 'Catch a Pikachu in Viridian Forest before the next Gym Leader rematch comes around again'
    tracker.observe(('heal', 'Heal at the Pokémon Center'), {}, 0, now=now)
    tracker.observe(('hunt', long), {}, 570, now=now)
    tracker.observe(('hunt', long), {STOOD_DOWN: {'hunt:25': 5}, STAND_DOWNS: {'hunt:25': 2}}, 600, now=now)
    tracker.flush(now=now)
    page.reload()
    expect(page.locator('#goal-current')).to_contain_text('Now: ' + long)
    expect(page.locator('[data-goal="heal"]')).to_contain_text('95%')
    expect(page.locator('[data-goal="hunt"]')).to_contain_text('5%')
    expect(page.locator('[data-stand-down="hunt:25"]')).to_contain_text('2 in a row')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


SAVED = 1796126400  # noon UTC on 1 Dec 2026, a day in every time zone
ADVENTURES = [
    {'id': 'example', 'name': 'Red', 'version': 'red', 'state': 'running', 'archived': False, 'summary': {
        'collection': {'registered': 151, 'dex_total': 151, 'level100_species': 40, 'shinies_held': 3,
                       'league_wins': 1204, 'as_of': SAVED}}},
    {'id': 'gold-one', 'name': 'Gold', 'version': 'gold', 'state': 'stopped', 'archived': False, 'summary': {
        'collection': {'registered': 219, 'dex_total': 251, 'level100_species': 2, 'shinies_held': 0,
                       'league_wins': 7, 'as_of': SAVED}}},
    {'id': 'blue-new', 'name': 'Blue', 'version': 'blue', 'state': 'stopped', 'archived': False, 'summary': {}},
    {'id': 'old', 'name': 'Archived', 'version': 'yellow', 'state': 'stopped', 'archived': True, 'summary': {
        'collection': {'registered': 9, 'dex_total': 151}}},
]


def managed_statistics(page, url, adventures, *, base='/games/example', viewer=False):
    """The Statistics page as a Library or a view link serves it, with this adventure list behind it."""
    from pokesim.web.pages import render_game_page
    html = render_game_page('statistics.html', base_path=base, adventure_id='example', adventure_name='Red',
                            viewer=viewer)
    page.route(f'**{base}/**', lambda route: route.continue_(url=route.request.url.replace(base + '/', '/')))
    page.route('**/managed-stats', lambda route: route.fulfill(body=html, content_type='text/html'))
    asked = []
    page.route('**/api/v1/adventures', lambda route: (asked.append(1), route.fulfill(json={'adventures': adventures})))
    page.goto(url + '/managed-stats')
    return asked


@pytest.mark.parametrize('width', [1280, 390])
def test_adventures_side_by_side_each_against_its_own_pokedex(page, game, width):
    url, _, _, _ = game
    page.set_viewport_size({'width': width, 'height': 900})
    managed_statistics(page, url, ADVENTURES)
    section = page.locator('#adventure-compare')
    expect(section).to_be_visible()
    rows = section.locator('tbody tr')
    # An archived adventure stays off, as in the switcher.
    expect(rows).to_have_count(3)
    current = rows.nth(0)
    expect(current).to_have_class('compare-row compare-row--current')
    expect(current.get_by_role('link', name='Red', exact=True)).to_have_attribute('aria-current', 'page')
    expect(current).to_contain_text('Current')
    expect(current).to_contain_text('Running')
    expect(current).to_contain_text('151/151')
    expect(current).to_contain_text('1,204')
    stopped = rows.nth(1)
    expect(stopped.get_by_role('link', name='Gold', exact=True)).to_have_attribute('href', '/games/gold-one/stats')
    expect(stopped).to_contain_text('Pokémon Gold')
    expect(stopped).to_contain_text('Last saved ')
    expect(stopped).to_contain_text('2026')
    expect(stopped).to_contain_text('219/251')
    expect(stopped).to_contain_text('87%')
    expect(stopped.locator('[data-label="Level 100 species"]')).to_have_text('2/251')
    expect(stopped.locator('[data-label="Shinies held"]')).to_have_text('0')
    expect(stopped.locator('[data-label="League wins"]')).to_have_text('7')
    expect(stopped.get_by_role('progressbar')).to_have_attribute('aria-label', 'Gold: 219 of 251 registered')
    expect(rows.nth(2)).to_contain_text('No figures read yet.')
    expect(rows.nth(2)).to_contain_text('Stopped')
    expect(section.locator('[aria-current]')).to_have_count(1)
    # Nothing ranks them.
    assert not re.search(r'\b(best|winner|rank|ranked|top|leader)\b', section.inner_text(), re.IGNORECASE)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('case', ['alone', 'view link', 'standalone'])
def test_adventures_side_by_side_hides_with_one_adventure_a_view_link_or_a_standalone_install(page, game, case):
    url, _, _, _ = game
    page.set_viewport_size({'width': 1280, 'height': 900})
    if case == 'standalone':
        asked = []
        page.route('**/api/v1/adventures', lambda route: (asked.append(1), route.fulfill(json={'adventures': ADVENTURES})))
        page.goto(url + '/stats')
    elif case == 'view link':
        asked = managed_statistics(page, url, ADVENTURES, base='/view/example', viewer=True)
    else:
        # The current adventure and an archived one: one to show, so nothing to set beside it.
        asked = managed_statistics(page, url, [ADVENTURES[0], ADVENTURES[3]])
    expect(page.locator('main')).to_be_visible()
    page.wait_for_load_state('networkidle')
    expect(page.locator('#adventure-compare')).to_be_hidden()
    expect(page.locator('#adventure-compare-rows tr')).to_have_count(0)
    # A view link and a standalone install never ask for the list.
    assert len(asked) == (1 if case == 'alone' else 0)
