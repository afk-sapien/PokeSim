"""The Stats overview reads top to bottom at phone and desktop sizes: right now, the long run, lately,
rare finds, then more detail closed until it is wanted."""
from dataclasses import replace
import re
import time

import pytest
from test_flows import expect

from pokesim.catches import CatchTracker
from pokesim.ram import PartyMon
from pokesim.statistics import StatisticsTracker


def fits(page):
    return page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def open_details(page, name):
    page.locator(f'#{name} > summary').click()
    expect(page.locator(f'#{name}')).to_have_attribute('open', '')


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
    # The goal still moving gets the big number, and the others wait in the strip below it.
    lead = page.locator('#stats-long-lead')
    expect(lead).to_have_attribute('data-goal', 'badges')
    expect(lead.locator('.ov-px40')).to_have_text('0/8')
    expect(page.locator('#stats-done [data-strip="owned"]')).to_have_attribute('data-state', 'open')
    expect(page.locator('#stats-done [data-strip="owned"]')).to_contain_text('Pokédex 1/151')
    assert page.locator('#events').count() == 0
    # Red, Blue and Yellow explain why wild shinies and perfect finds stay at zero with fair wild DVs off.
    expect(page.locator('#stats-wild-dv-note')).to_contain_text('only fishing, gifts and trades can be shiny or perfect')
    # One history chart, chosen from a list, in place of nineteen. An hour of Battle Power is too little to
    # open on, so it opens on the stat total, over the last 30 days.
    open_details(page, 'history')
    metric = page.locator('#history-metric')
    chart = page.locator('#history-chart')
    expect(metric).to_have_value('stats:collection_power')
    expect(chart).to_contain_text('Total collection Stat Power')
    expect(chart.locator('svg')).to_have_count(1)
    expect(page.locator('#history-period [aria-pressed="true"]')).to_have_text('30 days')
    # The stat-only strongest six stays in the data but leaves the list to Battle Power.
    assert metric.locator('option[value="stats:best_thirty_battle_power"]').count() == 1
    assert metric.locator('option[value="stats:strongest_six_power"]').count() == 0
    metric.select_option('stats:steps')
    expect(chart).to_contain_text('10,000,000,000')
    metric.select_option('stats:collection_power')
    expect(chart).to_contain_text('Total collection Stat Power')
    expect(chart.locator('svg')).to_have_count(1)
    # Identity values are not shown: no DV score and no Potential charts.
    expect(page.locator('main')).not_to_contain_text('DV score')
    assert metric.locator('option[value="stats:average_dv"], option[value="stats:high_quality_held"]').count() == 0
    # The type table names the weakest types in words and who answers each type best.
    expect(page.locator('#type-details')).to_be_visible()
    expect(page.locator('#type-summary')).to_contain_text('Weakest against')
    expect(page.locator('#rare-strong-foot')).to_contain_text('Weakest against')
    # The long lists wait in one closed list, and only the one opened here is open.
    assert page.locator('main details').count() == 9
    page.locator('#history > summary').click()
    assert page.locator('main details[open]').count() == 0
    assert fits(page)
    page.screenshot(path=f'/tmp/pokesim-journal-stats-{width}.png', full_page=True)
    page.get_by_role('navigation', name='Main navigation').get_by_role('link', name='Journal').click()
    expect(page.locator('#events')).to_contain_text('Caught a partner')


def test_the_type_table_claims_no_weakest_type_or_safety_it_cannot_show(page, game):
    """A Magikarp that knows only Splash ties every type at zero, so no weakest type is named, and a best hit
    under the cap is not proof against a one-hit knockout: accuracy lowers it too."""
    url, _, _, _ = game
    now = time.time()
    holder = {'name': 'MAGIKARP', 'species': 'MAGIKARP', 'dex': 129, 'level': 5, 'value': 0, 'box': None}
    types = [{'type': name, 'power': 0, 'holder': holder, 'best_percent': 0, 'at_cap': 0}
             for name in ('Normal', 'Fire', 'Water', 'Grass')]
    page.route('**/api/statistics', lambda route: route.fulfill(json={
        'started_at': now - 3600, 'updated_at': now, 'current': {'captures': 1},
        'history': [{'ts': now - 3600, 'captures': 1}, {'ts': now, 'captures': 1}],
        'highlights': {'battle': {**holder, 'partial': False}, 'strongest': [holder]},
        'types': {'types': types, 'weakest': [], 'partial': False}}))
    page.goto(url + '/stats')
    expect(page.locator('#type-details')).to_be_visible()
    expect(page.locator('#type-list tr')).to_have_count(4)
    expect(page.locator('#type-summary')).to_be_empty()
    expect(page.locator('#rare-strong-foot')).not_to_contain_text('Weakest')
    expect(page.locator('#type-list tr[data-type="Fire"] td').last).to_have_attribute(
        'title', 'No Pokémon held reaches 99.6%.')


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
    expect(page.locator('#marathon-records')).to_be_visible() if shown else expect(page.locator('#marathon-records')).to_be_hidden()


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
    open_details(page, 'history')
    page.locator('#history-metric').select_option('stats:steps')
    chart = page.locator('#history-chart')
    expect(chart).to_contain_text(label)
    expect(chart.locator('.ov-fig')).to_have_text('40')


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
    open_details(page, 'history')
    metric = page.locator('#history-metric')
    chart = page.locator('#history-chart')
    metric.select_option('stats:collection_power')
    expect(chart.locator('.ov-fig')).to_have_text('Not recorded')
    metric.select_option('stats:average_level')
    # The record is younger than the 30 days shown, so the change names the day it begins.
    expect(chart).to_contain_text('+1 (+3.3%) since ')
    expect(page.locator('#statistics-window')).to_contain_text('scale 29 to 32')


def test_history_chart_shows_the_change_over_30_days_7_days_or_the_whole_record(page, game):
    url, _, _, _ = game
    now = time.time()
    day = 86400
    # Battle Power is recorded only from 10 days ago, and the stat total from the first day.
    samples = [(90, 1000, None), (40, 2000, None), (20, 3000, None), (10, 3500, 500), (3, 3600, 550), (0, 4000, 600)]
    # The second visit asks for the window since the first, so the route takes any query.
    page.route('**/api/statistics*', lambda route: route.fulfill(json={
        'started_at': now - 90 * day, 'updated_at': now,
        'current': {'collection_power': 4000, 'best_thirty_battle_power': 600},
        'history': [{'ts': now - ago * day, 'collection_power': power, 'best_thirty_battle_power': battle}
                    for ago, power, battle in samples],
    }))
    page.goto(url + '/journal/stats')
    open_details(page, 'history')
    metric = page.locator('#history-metric')
    chart = page.locator('#history-chart')
    note = page.locator('#history-note')
    # Battle Power opens first, and its change starts on its own first day, not the record's.
    expect(metric).to_have_value('stats:best_thirty_battle_power')
    expect(chart).to_contain_text('+100 (+20%) since ')
    expect(note).to_contain_text('Battle Power sums the 30 strongest held')
    expect(note).to_contain_text('This line starts on')
    expect(page.locator('#history-span')).to_contain_text('Best 30 Battle Power, +100 (+20%) since ')
    # The stat total over 30 days starts from the value it held as the period opened.
    metric.select_option('stats:collection_power')
    expect(chart).to_contain_text('+2,000 (+100%) in 30 days')
    expect(note).not_to_contain_text('This line starts on')
    period = page.locator('#history-period')
    period.get_by_role('button', name='7 days').click()
    expect(period.locator('[aria-pressed="true"]')).to_have_text('7 days')
    expect(chart).to_contain_text('+500 (+14.3%) in 7 days')
    period.get_by_role('button', name='All', exact=True).click()
    expect(chart).to_contain_text('+3,000 (+300%) since ')
    # The series picked is kept for the next visit.
    page.reload()
    open_details(page, 'history')
    expect(metric).to_have_value('stats:collection_power')


def test_history_chart_opens_on_battle_power_once_it_has_7_days_of_samples(page, game):
    url, _, _, _ = game
    now = time.time()
    day = 86400
    answer = {}

    def battle_power_since(days):
        answer.update({'started_at': now - 30 * day, 'updated_at': now,
                       'current': {'collection_power': 4000, 'best_thirty_battle_power': 600},
                       'history': [{'ts': now - 30 * day, 'collection_power': 3000, 'best_thirty_battle_power': None},
                                   {'ts': now - days * day, 'collection_power': 3500, 'best_thirty_battle_power': 600},
                                   {'ts': now, 'collection_power': 4000, 'best_thirty_battle_power': 600}]})

    page.route('**/api/statistics*', lambda route: route.fulfill(json=answer))
    battle_power_since(6)
    page.goto(url + '/journal/stats')
    open_details(page, 'history')
    metric = page.locator('#history-metric')
    # Six days of Battle Power samples are too few, so the chart stays on the stat total.
    expect(metric).to_have_value('stats:collection_power')
    # Once the line spans 7 days it opens on Battle Power by itself.
    battle_power_since(8)
    page.reload()
    open_details(page, 'history')
    expect(metric).to_have_value('stats:best_thirty_battle_power')
    # A flat line reads as no change since the day it starts.
    expect(page.locator('#history-span')).to_contain_text(', no change since ')
    expect(page.locator('#history-note')).to_contain_text('This line starts on ')
    # A series the reader picked stays picked.
    metric.select_option('stats:collection_power')
    page.reload()
    open_details(page, 'history')
    expect(metric).to_have_value('stats:collection_power')


def test_a_goal_with_no_recorded_value_reads_as_not_recorded(page, game):
    url, _, _, _ = game
    page.route('**/api/progress', lambda route: route.fulfill(json=[
        {'ts': time.time() - 60, 'badges': 0, 'owned': 1, 'level100': None, 'perfect': None, 'league': 0}]))
    page.goto(url + '/stats')
    # No level 100 count was ever recorded, so the strip names none rather than a zero.
    expect(page.locator('#stats-done [data-strip="owned"]')).to_be_visible()
    expect(page.locator('#stats-done [data-strip="level100"]')).to_have_count(0)
    open_details(page, 'history')
    page.locator('#history-metric').select_option('progress:level100')
    chart = page.locator('#history-chart')
    expect(chart.locator('.ov-fig')).to_have_text('Not recorded')
    expect(chart.locator('svg')).to_have_count(0)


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
    # Right now, the long run, lately, rare finds and more detail, in that order at every width.
    ids = ['stats-now', 'stats-progress', 'stats-recent', 'collection-details', 'stats-more']
    tops = [page.locator(f'#{name}').bounding_box()['y'] for name in ids]
    assert tops == sorted(tops), tops
    # The party sits beside the goal on a wide screen and under it on a phone.
    goal = page.locator('.ov-goal').bounding_box()
    party = page.locator('#stats-party-section').bounding_box()
    if width >= 1280:
        assert party['x'] > goal['x'] and abs(party['y'] - goal['y']) < 1, (goal, party)
    else:
        assert party['y'] >= goal['y'] + goal['height'] - 1, (goal, party)
    assert fits(page)


@pytest.mark.parametrize('progress, health, text', [
    ({'state': 'stalled', 'quiet_game_minutes': 42}, 'warn', 'Stuck? No progress for 42 game minutes.'),
    ({'state': 'making_progress'}, 'ok', 'Healthy. Making progress.'),
])
def test_right_now_says_how_the_adventure_runs_from_the_live_state(page, game, monkeypatch, progress, health, text):
    url, _, emu, _ = game
    original = emu.status
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'progress': progress})
    page.goto(url + '/stats')
    expect(page.locator('#stats-health')).to_have_attribute('data-health', health)
    expect(page.locator('#stats-health-text')).to_have_text(text)
    # No stall history is kept, so the line never claims a quiet week.
    expect(page.locator('#stats-health')).not_to_contain_text('days')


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
    expect(page.locator('#stats-place-row')).to_be_hidden()
    assert fits(page)
    # A hunt that could not read its key's earlier counts when it began says its counts are not known.
    store.goal_watch.base = [None, None]
    page.reload()
    expect(page.locator('#stats-hunt-count')).to_have_text('Wild encounters not known · 2h 14m of game time')
    # A stopped adventure runs no hunt, so the last one is not shown as running, and the save's map comes back.
    original = emu.status
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'stopped': True})
    page.reload()
    expect(page.locator('#stats-playback')).to_have_text('Stopped')
    expect(hunt).to_be_hidden()
    expect(page.locator('#stats-place-row')).to_be_visible()
    expect(page.locator('#stats-place-label')).to_have_text('Saved in')
    expect(page.locator('#stats-place')).to_have_text(emu.snapshot.map_name)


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
    value = page.locator('#stats-goal-meter-value')
    expect(page.locator('#stats-goal')).to_have_text('Train to level 30')
    # The level comes from the party, so it moves with every level up, and the move in battle never shows.
    expect(value).to_have_text(f'Lv {level} / 30')
    expect(page.locator('#stats-goal-meter')).to_have_attribute('aria-label', f'Level {level} of 30')
    expect(detail).to_have_text('')
    plan.update(reason=f'Level {level - 1} of 30. Stay with this partner while training is productive')
    page.reload()
    expect(value).to_have_text(f'Lv {level} / 30')
    expect(detail).to_have_text('')
    # A trainee that passed its goal before the next decision never reads as more than the meter holds.
    plan.update(trainee_goal=level - 1)
    page.reload()
    expect(value).to_have_text(f'Lv {level} / {level - 1}')
    expect(page.locator('#stats-goal-meter')).to_have_attribute('aria-valuenow', str(level - 1))
    plan.update(trainee_goal=30)
    # Outside training a bare move is left to Live, and a reason that explains the goal stays.
    plan.update(trainee=None, trainee_goal=None, reason='Use THUNDERBOLT')
    page.reload()
    expect(page.locator('#stats-goal')).to_have_text('Train to level 30')
    expect(page.locator('#stats-goal-meter-row')).to_be_hidden()
    expect(detail).to_have_text('')
    plan.update(reason='Use Moon Stone')
    page.reload()
    expect(detail).to_have_text('Use Moon Stone')
    assert fits(page)


def test_a_long_stopped_adventure_dates_its_last_achievement_in_days_then_by_date(page, game, monkeypatch):
    url, _, emu, _ = game
    original = emu.status
    age = [5 * 3600]
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'stopped': True, 'progress': {
        **(original().get('progress') or {}), 'last_achievement': {'title': 'Caught Scyther!', 'age_seconds': age[0]}}})
    line = page.locator('#stats-achievement')
    page.goto(url + '/stats')
    expect(page.locator('#stats-achievement-row')).to_be_visible()
    expect(line).to_have_text('Caught Scyther!, 5h ago')
    age[0] = 518 * 3600
    page.reload()
    expect(line).to_have_text('Caught Scyther!, 21 days ago')
    # Past about two months the line names the day, never hundreds of hours or days.
    age[0] = 90 * 86400
    page.reload()
    day = page.evaluate("new Date(Date.now() - 90 * 86400000).toLocaleDateString(undefined, "
                        "{year: 'numeric', month: 'short', day: 'numeric'})")
    expect(line).to_have_text(f'Caught Scyther!, on {day}')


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
    rows = page.locator('#stats-party > li')
    expect(page.locator('#stats-party-count')).to_have_text('1 of 6, all able to battle')
    expect(rows).to_have_count(1)
    top = rows.first.locator('.ov-mon-top')
    expect(top.locator('.ov-px16').first).to_have_text(name)
    expect(top.locator('.ov-num')).to_have_text(f"Lv {mon['level']}")
    # The species sits beside the nickname as on Live, alone: no types, status or Pokédex number.
    assert name != mon['name']
    expect(top.locator('.ov-label')).to_have_text(mon['name'])
    expect(top.locator('.ov-label')).to_be_visible()
    # Experience is the only meter: no health, moves, DVs or details button, even in titles or labels.
    expect(rows.first.locator('[role="meter"]')).to_have_attribute('aria-label', f'{name} progress to next level')
    expect(page.locator('#stats-party').locator('.move, .mon-moves, .dv, .mon-open, [data-partner]')).to_have_count(0)
    html = page.locator('#stats-party').inner_html()
    assert not any(word in html for word in ('Tackle', 'DV', 'health')), html
    assert fits(page)
    # An Egg shows its cycles and the steps they take, 256 a cycle, and keeps its species and level to itself.
    party.append(egg)
    page.reload()
    expect(rows).to_have_count(2)
    expect(page.locator('#stats-party-count')).to_have_text('2 of 6, 1 Egg')
    expect(rows.nth(1)).to_contain_text('7 egg cycles')
    expect(rows.nth(1)).to_contain_text('About 1,792 steps')
    expect(rows.nth(1).locator('img, .ov-num')).to_have_count(0)
    # No partner yet: the one placeholder, not six empty bays.
    party.clear()
    page.reload()
    expect(page.locator('#stats-party-count')).to_have_text('No party yet')
    expect(rows).to_have_count(1)
    expect(rows.first).to_have_text('The first partner will appear here.')
    # Live keeps the full bay: health, moves, DV lamps, the details button and a bay per slot.
    party.append(mon)
    page.goto(url + '/')
    expect(page.locator('#party > li')).to_have_count(6)
    expect(page.locator('#party .mon-open')).to_have_count(1)
    expect(page.locator('#party .move .nm')).to_have_text('Tackle')
    expect(page.locator('#party .dv')).to_have_attribute('aria-label', 'DV rating 3 of 4')
    expect(page.locator('#party [role="meter"]')).to_have_count(2)


def test_stats_party_shows_a_partner_on_the_naming_screen_as_joining(page, game, monkeypatch):
    url, _, emu, _ = game
    # Red, Blue and Yellow count a new partner before the cartridge writes its stats: species 0, level 0.
    monkeypatch.setattr(emu, 'snapshot', replace(emu.snapshot, party=emu.snapshot.party + (PartyMon(0, 0, 0, 0, ''),)))
    page.goto(url + '/stats')
    rows = page.locator('#stats-party > li')
    expect(rows).to_have_count(2)
    joining = rows.nth(1)
    expect(joining).to_contain_text('Joining the team')
    # Live shows the slot as arriving. It is no Egg and no level 0 Pokémon.
    expect(joining.locator('.ov-spr--egg')).to_have_count(0)
    expect(joining).not_to_contain_text('Lv 0')


@pytest.mark.parametrize('width, rows', [(1440, [2, 2, 2]), (1280, [2, 2, 2]), (700, [1] * 6), (390, [1] * 6)])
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
    boxes = cards.evaluate_all('cards => cards.map(card => card.getBoundingClientRect().toJSON())')
    tops = [round(box['y']) for box in boxes]
    # A full party never wraps 5 and 1: two abreast beside the goal, one a row on a phone.
    assert [tops.count(top) for top in sorted(set(tops))] == rows, tops
    # Every row is the same height, so the six line up with the goal beside them.
    assert len({round(box['height']) for box in boxes}) == 1, boxes
    assert fits(page)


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
    # Only the partner the planner names carries the mark and the signal edge, after its species.
    expect(cards.nth(1)).to_have_class(re.compile(r'\bis-training\b'))
    expect(cards.nth(1).locator('.ov-mon-top .ov-label')).to_have_text(f"{first['name']}, training")
    expect(page.locator('#stats-party .is-training')).to_have_count(1)
    assert fits(page)
    # An Egg never trains, no slot is in training, and a stopped adventure trains no one.
    for trainee, stopped in ((2, False), (None, False), (1, True)):
        state.update(trainee=trainee, stopped=stopped)
        page.reload()
        expect(page.locator('#stats-playback')).to_have_text('Stopped' if stopped else 'Running')
        expect(cards).to_have_count(3)
        expect(page.locator('#stats-party .is-training')).to_have_count(0)
        expect(page.locator('#stats-party')).not_to_contain_text('training')


@pytest.mark.parametrize('width', [1280, 390])
def test_the_long_run_gives_the_big_number_to_the_goal_still_moving(page, game, monkeypatch, width):
    url, _, emu, _ = game
    original = emu.status
    badges = ['Boulder', 'Cascade', 'Thunder', 'Rainbow', 'Soul', 'Marsh', 'Volcano', 'Earth']
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'league_rewards': {'wins': 1204},
                                               'game': {**original()['game'], 'badges': badges, 'owned': 151}})
    level100 = [40]
    page.route('**/api/progress', lambda route: route.fulfill(json=[
        {'ts': time.time() - 60, 'badges': 8, 'owned': 151, 'level100': level100[0], 'perfect': None, 'league': 1204}]))
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    lead = page.locator('#stats-long-lead')
    # Badges and the Pokédex are done, so level 100 takes the big slot and the done ones shrink to ticks.
    expect(lead).to_have_attribute('data-goal', 'level100')
    expect(lead.locator('.ov-px40')).to_have_text('40/151')
    expect(lead).to_contain_text('111 to go')
    for key, text in (('badges', 'Badges 8/8'), ('owned', 'Pokédex 151/151')):
        strip = page.locator(f'#stats-done [data-strip="{key}"]')
        expect(strip).to_have_attribute('data-state', 'done')
        expect(strip).to_contain_text(text)
    expect(page.locator('#stats-league')).to_have_text('1,204')
    assert fits(page)
    # Every goal that ends has ended, so the League wins that keep growing take the big slot.
    level100[0] = 151
    page.reload()
    expect(lead).to_have_attribute('data-goal', 'league')
    expect(lead.locator('#stats-league.ov-px40')).to_have_text('1,204')
    expect(page.locator('#stats-long-a')).to_contain_text('Catches and gifts')
    expect(page.locator('#stats-done [data-strip="level100"]')).to_contain_text('Level 100 species 151/151')
    expect(page.locator('#stats-done [data-state="open"]')).to_have_count(0)
    assert fits(page)


def test_the_long_run_settles_when_progress_holds_no_level_100_count(page, game, monkeypatch):
    url, _, emu, _ = game
    original = emu.status
    badges = ['Boulder', 'Cascade', 'Thunder', 'Rainbow', 'Soul', 'Marsh', 'Volcano', 'Earth']
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'league_rewards': {'wins': 12},
                                               'game': {**original()['game'], 'badges': badges, 'owned': 151}})
    # Rows rebuilt from an old journal, or from before the long goals were kept, have no level 100 count.
    page.route('**/api/progress', lambda route: route.fulfill(json=[
        {'ts': time.time() - 60, 'badges': 8, 'owned': 151, 'level100': None, 'perfect': None, 'league': 12}]))
    with page.expect_response('**/api/progress'):
        page.goto(url + '/stats')
    expect(page.locator('#stats-league')).to_have_text('12')
    expect(page.locator('#stats-done [data-strip="owned"]')).to_contain_text('Pokédex 151/151')
    # The progress answer came, so the lead no longer holds the dash it shows while one is on its way.
    expect(page.locator('#stats-long-lead')).not_to_contain_text('—')


def test_recent_progress_offers_a_window_since_the_last_visit(page, game):
    url, *_ = game
    asked = []
    page.on('request', lambda request: asked.append(request.url))
    page.goto(url + '/stats')
    # A first visit has no last visit to count from, so the choice is not offered and nothing is sent.
    expect(page.locator('#recent-note')).not_to_be_empty()
    expect(page.locator('#recent-period button:visible')).to_have_count(3)
    expect(page.locator('#recent-period [data-period="last"]')).to_be_hidden()
    expect(page.locator('#recent-period [aria-pressed="true"]')).to_have_text('7 days')
    assert not any('since=' in seen for seen in asked)
    first = page.evaluate("Object.entries(localStorage).find(([key]) => key.startsWith('pokesim:stats-visit:'))")
    assert first and int(first[1]) <= time.time()
    # The next visit counts from the first. The moment goes only to this page's statistics request.
    page.evaluate(f"localStorage.setItem('{first[0]}', '{int(first[1]) - 3600}')")
    asked.clear()
    page.reload()
    key = page.get_by_role('button', name='Since last visit')
    key.click()
    expect(key).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#recent-title')).to_have_text('Totals since your last visit')
    expect(page.locator('#recent-note')).to_contain_text('Since your last visit,')
    expect(page.locator('#recent-list li')).to_have_count(5)
    sent = [seen for seen in asked if 'since=' in seen]
    assert sent and all(f'/api/statistics?since={int(first[1]) - 3600}' in seen for seen in sent), sent
    # A view the server answered moves the last visit on to now.
    assert int(page.evaluate(f"localStorage.getItem('{first[0]}')")) >= int(first[1])


def saved_visit(page):
    """The key and value of the visit the page saves once its first answer is drawn."""
    return page.wait_for_function(
        "() => Object.entries(localStorage).find(([key]) => key.startsWith('pokesim:stats-visit:'))").json_value()


def test_a_refresh_on_another_period_does_not_send_the_last_visit_again(page, game):
    url, *_ = game
    page.clock.install()
    page.goto(url + '/stats')
    visit = saved_visit(page)
    since = int(visit[1]) - 3600
    page.evaluate(f"localStorage.setItem('{visit[0]}', '{since}')")
    statistics = lambda request: '/api/statistics' in request.url
    with page.expect_request(statistics) as first:
        page.reload()
    assert f'since={since}' in first.value.url
    expect(page.locator('#recent-period [aria-pressed="true"]')).to_have_text('7 days')
    # The 30 second refresh, with the 7 days view still chosen, has no use for the last visit's window.
    with page.expect_request(statistics) as refresh:
        page.clock.fast_forward('00:31')
    assert 'since=' not in refresh.value.url, refresh.value.url


def test_choosing_a_period_asks_for_fresh_totals(page, game):
    """A period's totals come from the last answer, which can be up to 30 seconds old, so a choice asks again
    at once, or as soon as a request under way ends. Since last visit sends the visit with that request."""
    url, *_ = game
    page.clock.install()
    page.goto(url + '/stats')
    visit = saved_visit(page)
    since = int(visit[1]) - 3600
    page.evaluate(f"localStorage.setItem('{visit[0]}', '{since}')")
    statistics = lambda request: '/api/statistics' in request.url
    with page.expect_request(statistics):
        page.reload()
    # The answer to the reload's own request saves a newer visit.
    page.wait_for_function(f"() => localStorage.getItem('{visit[0]}') !== '{since}'")
    with page.expect_request(statistics, timeout=5000) as day:
        page.get_by_role('button', name='24 hours').click()
    assert 'since=' not in day.value.url, day.value.url
    expect(page.locator('#recent-title')).to_have_text('Totals for the last 24 hours')
    # Chosen while the 24 hours request may still be under way.
    with page.expect_request(lambda request: statistics(request) and 'since=' in request.url, timeout=5000) as last:
        page.get_by_role('button', name='Since last visit').click()
    assert f'since={since}' in last.value.url, last.value.url


def test_only_a_choice_asks_again_once_a_slow_answer_ends(page, game):
    """On a server that takes longer than the 30 second refresh to answer, a refresh that queued another
    request would keep the page asking without a pause."""
    url, *_ = game
    page.clock.install()
    held, passing = [], []
    page.route('**/api/statistics*', lambda route: route.continue_() if passing else held.append(route))
    statistics = lambda request: '/api/statistics' in request.url
    with page.expect_request(statistics):
        page.goto(url + '/stats')
    page.clock.fast_forward('00:31')
    assert len(held) == 1
    held[0].continue_()
    saved_visit(page)
    page.wait_for_timeout(300)
    assert len(held) == 1, 'the refresh that came due during the request asked again'
    with page.expect_request(statistics):
        page.clock.fast_forward('00:31')
    page.get_by_role('button', name='24 hours').click()
    assert len(held) == 2
    passing.append(True)
    with page.expect_request(statistics, timeout=5000):
        held[1].continue_()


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
    # Seven days is the period the page opens on.
    expect(moments).to_have_count(2)
    expect(moments.first).to_contain_text('Caught Scyther!')
    assert moments.first.get_attribute('href').endswith(f'/events/{caught}')
    expect(moments.first.locator('img')).to_have_attribute('src', re.compile(r'/sprites/123\.png'))
    expect(moments.nth(1)).to_contain_text('Boulder Badge')
    # A badge is about no Pokémon, so its row keeps the titles in line and draws no empty tile.
    expect(moments.nth(1).locator('img')).to_have_count(0)
    expect(moments.nth(1).locator('.ov-spr')).to_have_css('background-color', 'rgba(0, 0, 0, 0)')
    expect(page.locator('#recent-moments-empty')).to_be_hidden()
    page.get_by_role('button', name='24 hours').click()
    expect(moments).to_have_count(1)
    expect(page.locator('#recent-title')).to_have_text('Totals for the last 24 hours')
    assert fits(page)
    # A period with nothing to name says so.
    key = page.evaluate("Object.keys(localStorage).find((key) => key.startsWith('pokesim:stats-visit:'))")
    page.evaluate(f"localStorage.setItem('{key}', '{int(now) - 60}')")
    page.reload()
    page.get_by_role('button', name='Since last visit').click()
    expect(page.locator('#recent-moments')).to_be_hidden()
    expect(page.locator('#recent-moments-empty')).to_have_text('No new recorded milestones since your last visit.')


def test_lately_sets_each_total_against_the_period_before(page, game):
    url, _, _, _ = game
    now = time.time()
    week = {'since': now - 7 * 86400, 'until': now, 'progress_since': now - 30 * 86400, 'catches_since': now - 30 * 86400,
            'partial': False, 'moments': [], 'catches': 30, 'league': 3, 'registered': 2, 'level100': 0, 'shinies': 0,
            'previous': {'catches': 20, 'league': 1, 'registered': 2, 'level100': 0, 'shinies': 1}}
    day = {**week, 'since': now - 86400, 'previous': None, 'catches': 4}
    page.route('**/api/statistics', lambda route: route.fulfill(json={
        'started_at': now - 30 * 86400, 'updated_at': now, 'recent': {'day': day, 'week': week}}))
    page.goto(url + '/stats')
    delta = lambda key: page.locator(f'#recent-list [data-total="{key}"] .ov-delta')
    value = lambda key: page.locator(f'#recent-list [data-total="{key}"] .ov-val')
    expect(page.locator('#recent-against')).to_have_text('against the 7 days before')
    # Large counts read as a share, small ones as a difference, and a rise is marked.
    expect(delta('catches')).to_have_text('up 50%')
    expect(delta('catches')).to_have_class(re.compile(r'\bis-up\b'))
    expect(delta('league')).to_have_text('2 more')
    expect(delta('registered')).to_have_text('same')
    expect(delta('shinies')).to_have_text('1 fewer')
    expect(delta('shinies')).not_to_have_class(re.compile(r'\bis-up\b'))
    # Pokédex and level 100 are net changes, so a gain carries its sign.
    expect(value('registered')).to_have_text('+2')
    expect(value('level100')).to_have_text('0')
    # No record covers the day before, so nothing is compared.
    page.get_by_role('button', name='24 hours').click()
    expect(value('catches')).to_have_text('4')
    for key in ('catches', 'league', 'registered', 'level100', 'shinies'):
        expect(delta(key)).to_have_text('')
    # Thirty days were never answered, so the totals say they were not recorded.
    page.get_by_role('button', name='30 days').click()
    expect(value('catches')).to_have_text('Not recorded')
    expect(page.locator('#recent-note')).to_have_text('Recent history is not available yet.')


def test_lately_names_no_catch_record_start_when_catches_are_not_recorded(page, game):
    url, store, _, _ = game
    # An unverified Red, Blue or Yellow cartridge still plays, but its catches are not recorded.
    CatchTracker(store, 'unverified')
    page.goto(url + '/stats')
    expect(page.locator('#recent-list [data-total="catches"] .ov-val')).to_have_text('Not recorded')
    expect(page.locator('#recent-note')).to_contain_text('Partial history.')
    expect(page.locator('#recent-note')).not_to_contain_text('Catch records from')


@pytest.mark.parametrize('width', [1280, 390])
def test_a_stopped_new_adventure_names_no_goal_and_draws_no_one_point_history(page, game, monkeypatch, width):
    url, _, emu, _ = game
    original = emu.status
    # A stopped adventure reports its start-up goal, which is not the goal it last worked on.
    monkeypatch.setattr(emu, 'status', lambda: {**original(), 'stopped': True, 'strategy': {
        'collection': {'version': 'red'}, 'goal': {'key': 'boot', 'title': 'Start the adventure'},
        'reason': 'Wait for the game to become ready'}})
    now = time.time()
    window = {'until': now, 'catches': 0, 'catches_since': now, 'progress_since': None, 'partial': True,
              'league': None, 'registered': None, 'level100': None}
    page.route('**/api/progress', lambda route: route.fulfill(json=[]))
    page.route('**/api/statistics', lambda route: route.fulfill(json={
        'started_at': now, 'updated_at': now, 'marathon': {}, 'current': {'captures': 0},
        'history': [{'ts': now, 'captures': 0}],
        'recent': {'day': {**window, 'since': now - 86400}, 'week': {**window, 'since': now - 7 * 86400}}}))
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    expect(page.locator('#stats-playback')).to_have_text('Stopped')
    expect(page.locator('#stats-health')).to_have_attribute('data-health', 'off')
    expect(page.locator('#stats-goal')).to_have_text('Not playing right now.')
    # One sample is not a history yet, so no flat line stands in for one.
    expect(page.locator('#history-note')).to_have_text('History appears once the adventure starts moving.')
    expect(page.locator('#history-picker')).to_be_hidden()
    expect(page.locator('#history-chart svg')).to_have_count(0)
    # No collection record exists yet, so the note says so instead of naming an unknown date.
    expect(page.locator('#recent-note')).to_contain_text('No collection records yet.')
    expect(page.locator('#recent-note')).not_to_contain_text('Date unknown')
    expect(page.locator('#recent-list [data-total="registered"] .ov-val')).to_have_text('Not recorded')
    assert fits(page)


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
    open_details(page, 'event-returns')
    row = page.locator('#event-return-list [data-return=legendary]')
    expect(row).to_be_visible()
    expect(row.locator('td.ov-r')).to_have_text('750,000 of 1,000,000')
    expect(row.locator('.ov-tag')).to_have_text('Ready')
    expect(row.locator('[role="meter"]')).to_have_attribute('aria-label', 'Legendary returns: 250,000 of 1,000,000 steps')
    expect(page.locator('#event-return-note')).to_contain_text('Mewtwo available again.')
    assert page.locator('#legendary-returns').count() == 0
    assert fits(page)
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
    # Closed, the row still names the best time.
    expect(page.locator('#marathon-summary')).to_have_text('Best 20:56')
    open_details(page, 'marathon-records')
    expect(page.locator('#marathon-best')).to_have_text('20:56')
    expect(page.locator('#marathon-current')).to_have_text('1:01')
    expect(page.locator('#marathon-checkpoints')).to_have_text('4 of 11')
    expect(page.locator('#marathon-last')).to_have_text('20:56')
    expect(page.locator('#marathon-result')).to_have_text('The last attempt finished with a personal best.')
    assert fits(page)
    page.screenshot(path=f'/tmp/pokesim-marathon-records-{width}.png', full_page=True)
    collection.marathon_records['last'] = {'frames': 3600, 'finished': False}
    collection.project = None
    page.reload()
    expect(page.locator('#marathon-best')).to_have_text('20:56')
    expect(page.locator('#marathon-current')).to_have_text('Not racing')
    expect(page.locator('#marathon-result')).to_have_text('The last attempt did not finish.')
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
    expect(page.locator('#event-return-summary')).to_have_text('4 of 7 ready to revisit')
    open_details(page, 'event-returns')
    expect(page.locator('[data-return="dojo"]')).to_contain_text('Ready')
    expect(page.locator('[data-return="fossil"]')).to_contain_text('Waiting for the game')
    expect(page.locator('[data-return="fossil"]')).not_to_contain_text('Ready')
    expect(page.locator('[data-return="eevee"] [role="meter"]')).to_have_attribute(
        'aria-label', 'Eevee: 75,000 of 100,000 steps')
    expect(page.locator('[data-return="mew"] [role="meter"]')).to_have_attribute(
        'aria-label', 'Mew: 734,225 of 1,000,000 steps')
    assert fits(page)
    page.locator('#event-returns').screenshot(path=f'/tmp/pokesim-return-cards-{width}.png')
    page.get_by_role('button', name='Dark', exact=True).click()
    page.locator('#event-returns').screenshot(path=f'/tmp/pokesim-return-cards-{width}-dark.png')
    data['mew_returns'].update(league_required=True, remaining=0)
    page.reload()
    expect(page.locator('[data-return="mew"]')).to_contain_text('League win')
    expect(page.locator('[data-return="mew"] [role="meter"]')).to_have_attribute(
        'aria-label', 'Mew: 1,000,000 of 1,000,000 steps')
    data['mew_returns'].update(first_gift=True, league_required=False)
    page.reload()
    expect(page.locator('[data-return="mew"]')).to_contain_text('Become Champion')
    expect(page.locator('[data-return="mew"] [role="meter"]')).to_have_count(0)
    expect(page.locator('#event-return-note')).to_contain_text('The first Mew waits for a League win.')
    data['event_returns'].update(activities=[])
    data['mew_returns'].update(enabled=False)
    page.reload()
    expect(page.locator('#event-return-list')).to_contain_text('Complete original events')
    data['event_returns'].update(enabled=False)
    page.reload()
    expect(page.locator('#event-returns')).to_be_hidden()
    data['legendary_returns'] = {'enabled': True, 'available': True, 'ready': [],
                                 'remaining': 750000, 'interval': 1000000}
    page.reload()
    expect(page.locator('#event-returns')).to_be_visible()
    expect(page.locator('#event-return-list tr')).to_have_count(1)
    expect(page.locator('[data-return="legendary"] td.ov-r')).to_have_text('750,000 of 1,000,000')
    expect(page.locator('[data-return="legendary"]')).to_contain_text('Walking')
    expect(page.locator('#event-return-summary')).to_have_text('0 of 1 ready to revisit')
    data['legendary_returns']['available'] = False
    page.reload()
    expect(page.locator('#event-returns')).to_be_hidden()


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
    assert fits(page)
    page.screenshot(path=f'/tmp/pokesim-collection-dex-{width}.png', full_page=True)
    page.goto(url + '/journal/stats')
    expect(page.locator('#catch-list [data-key="catches"] dd')).to_have_text('42')
    expect(page.locator('#catch-summary')).to_contain_text('42 caught or given')
    expect(page.locator('#stats-perfect')).to_have_text('1+')
    expect(page.locator('#stats-shiny-seen')).to_have_text('7')
    expect(page.locator('#stats-shiny-acquired')).to_have_text('4')
    expect(page.locator('#stats-shiny-held')).to_have_text('1')
    assert fits(page)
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
    expect(page.locator('#stats-playtime')).to_have_text('277h+')
    expect(page.locator('#stats-long-b')).to_contain_text('At least this much')
    expect(page.locator('#ov-subline')).to_contain_text('277 simulated hours so far.')
    expect(page.locator('#stats-league')).to_have_text('123')
    expect(page.locator('[data-milestone="first_badge"]')).to_contain_text('2h 3m')
    expect(page.locator('[data-milestone="champion"]')).to_contain_text('Not reached')
    # The strongest Pokémon stays, with the weakest types under it. The DV score card is gone because
    # identity values are not shown.
    links = page.locator('#stats-highlights a')
    expect(links).to_have_text(['Ranked list', 'Each type'])
    assert links.first.get_attribute('href').startswith('/pc?scope=all')
    links.nth(1).click()
    expect(page.locator('#type-details')).to_have_attribute('open', '')
    expect(page.locator('#type-list tr')).not_to_have_count(0)
    expect(page.locator('#stats-highlights')).not_to_contain_text('DV')
    expect(page.locator('#recent-note')).to_contain_text('Partial history')
    expect(page.locator('#recent-list')).to_contain_text('Catches and gifts')
    expect(page.locator('#stats-shiny-held')).to_be_visible()
    # Milestones show how many are reached while closed, and the travel list opens on request.
    expect(page.locator('#milestone-summary')).to_have_text('1 of 7 reached')
    expect(page.locator('#tally-list')).to_be_hidden()
    open_details(page, 'tally-details')
    expect(page.locator('#tally-list')).to_be_visible()
    expect(page.locator('#tally-list [data-key="steps"]')).to_contain_text('123,456')
    expect(page.locator('#tally-list [data-key="trainer_win_rate"]')).to_contain_text('No battles yet')
    page.evaluate('scrollTo(0, 0)')
    assert fits(page)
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
    tally = lambda key: page.locator(f'#tally-list [data-key="{key}"] dd')
    expect(tally('trainers_defeated')).to_have_text('2')
    expect(tally('trainer_win_rate')).to_have_text('66.7%')
    expect(tally('blackouts')).to_have_text('1')
    expect(tally('faints')).to_have_text('1')
    expect(tally('evolutions')).to_have_text('1')
    expect(tally('releases')).to_have_text('0')
    expect(page.locator('#tally-summary')).to_have_text('2 trainers defeated, 66.7% won')
    expect(page.locator('#tally-note')).to_contain_text('kept when old entries are pruned')
    assert fits(page)


@pytest.mark.parametrize('width', [1280, 320])
def test_shiny_log_lists_each_shiny_newest_first_with_its_date(page, game, width):
    from pokesim import shiny
    url, store, _, _ = game
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    expect(page.locator('#tally-note')).not_to_be_empty()
    expect(page.locator('#shiny-log')).to_be_hidden()
    with store.lock, store.db:
        shiny.initialize(store.db)
        # A receipt kept before dates were recorded.
        store.db.execute("INSERT INTO shiny_receipts(kind, fingerprint, dex) VALUES ('seen', 'old', 129)")
        shiny.record(store.db, 'acquired', 'new', 25)
    page.reload()
    open_details(page, 'shiny-log')
    rows = page.locator('#shiny-log-list tr')
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text('Acquired')
    expect(rows.first).to_have_attribute('data-dex', '25')
    expect(rows.last).to_contain_text('Seen')
    expect(rows.last).to_contain_text('Date unknown')
    assert fits(page)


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
    # Rare finds show the newest three, and their link opens the whole log.
    expect(page.locator('#rare-shiny-list li')).to_have_count(3)
    expect(page.locator('#rare-shiny-list li').first).to_contain_text('acquired')
    expect(page.locator('#shiny-log-count')).to_have_text('13 entries, 2 species')
    page.get_by_role('link', name='Full shiny log').click()
    expect(page.locator('#shiny-log')).to_have_attribute('open', '')
    rows = page.locator('#shiny-log-list tr')
    expect(rows).to_have_count(5)
    expect(rows.first).to_contain_text('Acquired')
    summary = page.locator('#shiny-species tr')
    expect(summary).to_have_count(2)
    expect(summary.first).to_have_attribute('data-dex', '129')
    expect(summary.first.locator('td').nth(1)).to_have_text('8')
    expect(summary.last.locator('td').nth(1)).to_have_text('4')
    expect(summary.last.locator('td').nth(2)).to_have_text('1')
    more = page.locator('#shiny-log-more')
    expect(more).to_be_visible()
    more.click()
    expect(rows).to_have_count(13)
    expect(rows.last).to_have_attribute('data-dex', '25')
    expect(more).to_be_hidden()
    assert fits(page)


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
    money = lambda key: page.locator(f'#money-list [data-key="{key}"]')
    expect(money('earned')).to_contain_text('Not tracked')
    expect(page.locator('#money-note')).to_contain_text('once this version runs')
    tracker = StatisticsTracker(store)
    now = time.time()
    party = tuple(replace(mon, hp=0) for mon in emu.snapshot.party)
    for frame, amount, in_battle, fainted in ((10, 3000, 0, False), (40, 12_003_000, 2, False),
                                              (70, 12_002_000, 0, False), (100, 12_002_000, 0, True),
                                              (130, 6_001_000, 0, False)):
        snapshot = replace(emu.snapshot, frame=frame, money=amount, in_battle=in_battle,
                           party=party if fainted else emu.snapshot.party)
        tracker.observe(snapshot, now=now)
    tracker.flush(now=now)
    page.reload()
    expect(money('earned')).to_contain_text('₽12,000,000')
    expect(money('spent')).to_contain_text('₽6,002,000')
    expect(money('net')).to_contain_text('₽5,998,000')
    expect(money('shops')).to_contain_text('₽1,000')
    expect(money('blackouts')).to_contain_text('₽6,001,000')
    expect(money('other')).to_contain_text('₽0')
    assert fits(page)


@pytest.mark.parametrize('width', [1280, 320])
def test_goal_panel_shows_the_current_goal_shares_and_stand_downs(page, game, width):
    from pokesim.goal_time import GoalTime
    from pokesim.planning.monitor import STAND_DOWNS, STOOD_DOWN
    url, store, _, _ = game
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/stats')
    expect(page.locator('#goal-shares')).to_contain_text('Nothing counted yet.')
    expect(page.locator('#goal-note')).to_contain_text('once this version runs')
    tracker = GoalTime(store)
    now = time.time()
    long = 'Catch a Pikachu in Viridian Forest before the next Gym Leader rematch comes around again'
    tracker.observe(('heal', 'Heal at the Pokémon Center'), {}, 0, now=now)
    tracker.observe(('hunt', long), {}, 570, now=now)
    tracker.observe(('hunt', long), {STOOD_DOWN: {'hunt:25': 5}, STAND_DOWNS: {'hunt:25': 2}}, 600, now=now)
    tracker.flush(now=now)
    page.reload()
    open_details(page, 'money-details')
    expect(page.locator('#goal-current')).to_contain_text('Now: ' + long)
    expect(page.locator('#goal-shares [data-goal="heal"]')).to_contain_text('95%')
    expect(page.locator('#goal-shares [data-goal="hunt"]')).to_contain_text('5%')
    expect(page.locator('[data-stand-down="hunt:25"]')).to_contain_text('2 in a row')
    expect(page.locator('#money-summary')).to_contain_text('Heal at the Pokémon Center: 95% of play')
    assert fits(page)


def gen2_statistics(page, url):
    """The Statistics page as a Gold, Silver or Crystal adventure serves it."""
    from pokesim.web.pages import GEN2_CONTEXT, render_game_page
    html = render_game_page('statistics.html', adventure_name='Gold', **GEN2_CONTEXT)
    page.route('**/gen2-stats', lambda route: route.fulfill(body=html, content_type='text/html'))
    page.goto(url + '/gen2-stats')


def test_gold_silver_and_crystal_use_their_own_words(page, game):
    url, _, _, _ = game
    gen2_statistics(page, url)
    # Johto has sixteen badges and 251 Pokémon, counts every step, and has no wild DV limit to explain.
    expect(page.locator('#stats-long-lead .ov-px40')).to_have_text('0/16')
    expect(page.locator('#stats-done [data-strip="owned"]')).to_contain_text('Pokédex 1/251')
    expect(page.locator('#tally-list [data-key="steps"] dt')).to_have_text('Steps walked')
    expect(page.locator('#marathon-records summary')).to_contain_text('Johto Marathon')
    expect(page.locator('#stats-wild-dv-note')).to_be_hidden()


def managed_statistics(page, url, *, base='/games/example', viewer=False):
    """The Statistics page as a Library or a view link serves it."""
    from pokesim.web.pages import render_game_page
    html = render_game_page('statistics.html', base_path=base, adventure_id='example', adventure_name='Red',
                            viewer=viewer)
    page.route(f'**{base}/**', lambda route: route.continue_(url=route.request.url.replace(base + '/', '/')))
    page.route('**/managed-stats', lambda route: route.fulfill(body=html, content_type='text/html'))
    page.route('**/api/v1/adventures', lambda route: route.fulfill(json={'adventures': []}))
    page.goto(url + '/managed-stats')


@pytest.mark.parametrize('viewer', [False, True])
def test_the_overview_stays_on_one_adventure(page, game, viewer):
    url, _, _, _ = game
    page.set_viewport_size({'width': 1280, 'height': 900})
    managed_statistics(page, url, base='/view/example' if viewer else '/games/example', viewer=viewer)
    expect(page.locator('#stats-long-lead .ov-px40')).to_have_text('0/8')
    # Other adventures are out of scope here, so no table sets this one beside them.
    expect(page.locator('#adventure-compare, script[src*="adventure-compare"]')).to_have_count(0)
    expect(page.locator('main')).not_to_contain_text('side by side')
    expect(page.locator('#ov-subline')).to_have_text(re.compile(r'^Red\b'))
    expect(page.get_by_role('navigation', name='Stats pages').get_by_role('link')).to_have_count(3)
