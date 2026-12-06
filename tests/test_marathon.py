import json
import random
from dataclasses import replace

from pokesim.policies import marathon
from pokesim.policies.collection import Collection, candidate
from pokesim.policies.director import AdventureDirector, category, new_entry
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.strategy_data import MAPS
from test_collection import state
from test_journal_shots import game, scene
from test_strategy import mon


def race():
    collection = Collection()
    collection.project = dict(marathon.candidate(), key='race')
    collection.remaining = marathon.BUDGET
    collection.completed_champion = True
    return collection


def journal(events):
    """The journal entries, without the progress rows queued with them for each checkpoint."""
    return [event for event in events if not isinstance(event, dict)]


def checkpoint(index, frame=0, **kwargs):
    map_id, x, y = marathon.COURSE[index]
    return state(map=map_id, x=x, y=y, frame=frame, **kwargs)


def test_course_is_navigable_in_both_directions_without_surf():
    nav = Navigator()
    nav.update_story(checkpoint(0, badges=255, saffron_open=True,
                                party=(mon(moves=(15,), pp=(30,)),)))
    for source, target in zip(marathon.COURSE, marathon.COURSE[1:]):
        assert nav.route(source, (target,), 0) is not None, (source, target)
    assert marathon.COURSE[0] == marathon.COURSE[-1]


def test_start_line_and_ordered_checkpoints_are_required():
    c = race()
    c.observe(checkpoint(3))
    assert c.project['checkpoint'] == 0
    c.observe(checkpoint(0, 60), overworld=False)
    assert c.project['checkpoint'] == 0
    c.observe(checkpoint(0, 120))
    assert c.project['checkpoint'] == 1
    assert c.project['race_frames'] == 0
    assert len(c.take_activity_events()) == 1
    c.observe(checkpoint(11, 180))
    assert c.project['checkpoint'] == 1
    assert not c.marathon_records
    assert not c.take_activity_events()


def test_release_visit_frames_do_not_idle_out_the_marathon():
    # A release visit suspends the marathon but it is still observed. A visit of over two minutes
    # deferred it as idle once the PC list could reach every slot. Its race clock still runs.
    kept = {}
    for suspended in (True, False):
        c = race()
        c.observe(checkpoint(0, 0))
        frame = 0
        while frame < 9000 and c.project is not None:
            frame += 120
            c.observe(checkpoint(0, frame), suspended=suspended)
        kept[suspended] = c.project is not None
        if suspended:
            assert c.project['race_frames'] == 9000
    assert kept == {True: True, False: False}


def test_finish_report_and_personal_best_are_saved_and_journaled(tmp_path):
    c = race()
    for index in range(len(marathon.COURSE)):
        c.observe(checkpoint(index, index * 60))
    assert c.project is None
    assert c.director.completed['recreation'] == 1
    assert c.marathon_records['completed'] == 1
    assert c.marathon_records['best_frames'] == 660
    assert c.marathon_records['last']['checkpoints'] == 11
    events = journal(c.take_activity_events())
    assert len(events) == 2
    assert events[-1].title == 'Kanto Marathon finished!'
    assert '11/11 checkpoints' in events[-1].body
    assert '0:11 game time' in events[-1].body
    emu = game(tmp_path, [scene()])
    emu._handle_events(events, checkpoint(11))
    assert len(emu.store.events()) == 2
    assert all((emu.store.shots / row['shot']).is_file() for row in emu.store.events())
    restored = Collection()
    restored.load(json.loads(json.dumps(c.state_dict())))
    assert restored.marathon_records == c.marathon_records
    assert restored.next_marathon == c.clock + marathon.INTERVAL
    assert restored.take_activity_events() == []


def test_counts_adjacent_movement_and_battle_entries_without_warps_or_idle_credit():
    c = race()
    start = checkpoint(0)
    c.observe(start)
    c.observe(replace(start, x=start.x + 1, frame=60))
    c.observe(replace(start, x=start.x + 1, frame=120))
    c.observe(replace(start, x=start.x + 10, frame=180))
    c.observe(checkpoint(2, 240))
    c.observe(checkpoint(2, 300, in_battle=1))
    c.observe(checkpoint(2, 360, in_battle=1))
    c.observe(checkpoint(2, 420))
    c.observe(checkpoint(2, 480, in_battle=1))
    assert c.project['gains']['steps'] == 1
    assert c.project['gains']['battles'] == 2
    assert c.project['checkpoint'] == 1


def test_healing_counts_one_restoration_per_center_visit_and_not_party_swaps():
    c = race()
    c.observe(checkpoint(0))
    hurt = state(frame=60, map=MAPS['VIRIDIAN_POKECENTER'], party=(mon(hp=10, max_hp=100),))
    c.observe(hurt)
    c.observe(replace(hurt, frame=120, party=(mon(hp=30, max_hp=100),)))
    c.observe(replace(hurt, frame=180, party=(mon(hp=100, max_hp=100),)))
    assert c.project['gains']['healing_stops'] == 1
    c.observe(checkpoint(1, 240))
    c.observe(replace(hurt, frame=300))
    c.observe(replace(hurt, frame=360, party=(mon(hp=100, max_hp=100, nick='OTHER'),)))
    assert c.project['gains']['healing_stops'] == 1


def test_restart_preserves_race_and_does_not_count_a_gap_or_repeat_start():
    c = race()
    c.observe(checkpoint(0))
    c.take_activity_events()
    c.observe(checkpoint(1, 60))
    restored = Collection()
    restored.load(json.loads(json.dumps(c.state_dict())))
    restored.observe(checkpoint(1, 300, in_battle=1))
    assert restored.project['gains']['battles'] == 0
    assert restored.project['race_frames'] == 60
    assert not journal(restored.take_activity_events())
    assert restored.goal(checkpoint(1)).targets == (marathon.COURSE[2],)
    assert restored.goal(checkpoint(1)).title == 'Kanto Marathon'
    assert 'Pewter City' in restored.goal(checkpoint(1)).reason


def test_clock_includes_detours_but_stationary_runs_end_without_a_finish():
    c = race()
    c.observe(checkpoint(0))
    c.observe(checkpoint(0, 120), suspended=True)
    assert c.project['race_frames'] == 120
    for frame in range(240, 7440, 120):
        c.observe(checkpoint(0, frame))
    assert c.project is None
    assert c.marathon_records['last']['finished'] is False
    assert 'best_frames' not in c.marathon_records
    assert c.take_activity_events()[-1].title == 'Kanto Marathon called off'


def test_absolute_budget_stops_a_moving_race():
    c = race()
    c.observe(checkpoint(0))
    c.remaining = 60
    c.observe(replace(checkpoint(0, 60), x=10))
    assert c.project is None
    assert not c.marathon_records['last']['finished']
    assert c.next_marathon > c.clock


def test_marathon_never_displaces_missing_entries_or_urgent_supplies():
    recreation = dict(marathon.candidate(), key='race')
    missing = {'method': 'grass', 'species': 1, 'key': 'missing'}
    supplies = {'method': 'rematch', 'key': 'supplies'}
    assert category(recreation) == 'recreation'
    assert not new_entry(recreation)

    def pick(*projects, short=False):
        options = [candidate(project, 0, {}, short, set()) for project in projects]
        return AdventureDirector.select(options, {project['key']: project for project in projects})
    assert pick(recreation, missing) == missing
    assert pick(recreation, supplies, short=True) == supplies
    # Nothing else to do, so the race runs.
    assert pick(recreation) == recreation


def test_candidate_requires_postgame_prior_work_cut_open_gates_and_cooldown():
    class Selector(AdventureDirector):
        def __init__(self):
            super().__init__()
            self.candidates = []
            self.completed = {'training': 4}

        def select(self, candidates, projects):
            self.candidates = list(projects.values())
            return next((p for p in self.candidates if p['method'] == 'marathon'), self.candidates[0])

    for eligible, champion, cut, gates, completed, deadline in (
            (True, True, True, True, 4, 0),
            (False, True, False, True, 4, 0),
            (False, True, True, False, 4, 0),
            (False, True, True, True, 3, 0),
            (False, True, True, True, 4, 60000)):
        c = Collection()
        c.completed_champion = champion
        c.director = Selector()
        c.director.completed['training'] = completed
        c.next_marathon = deadline
        s = checkpoint(0, badges=255, saffron_open=gates, money=50000,
                       owned=frozenset(range(1, 152)), party=(mon(level=100, moves=(15,) if cut else (33,)),))
        nav = Navigator()
        nav.update_story(s)
        c.choose(s, nav, random.Random(1), Goal('collect_plan', 'Next', 'Next'))
        assert any(p['method'] == 'marathon' for p in c.director.candidates) is eligible
        if eligible:
            assert c.project['method'] == 'marathon'
            assert c.remaining == marathon.BUDGET
            assert c.next_marathon == marathon.INTERVAL


def test_legacy_state_and_invalid_observations_are_safe():
    c = Collection()
    c.next_marathon = 90000
    c.marathon_records = {'completed': 1, 'best_frames': 123}
    c.activity_events = [{'type': 'marathon', 'title': 'Old race'}]
    c.load({'elapsed': 123})
    assert c.marathon_records == {} and c.next_marathon == 0
    assert c.take_activity_events() == []
    c = race()
    c.observe(checkpoint(0))
    c.observe(checkpoint(1, 60, party=(mon(level=101),)))
    assert c.project['checkpoint'] == 1
    assert c.project['gains']['steps'] == 0


def test_only_a_faster_finished_race_replaces_personal_best():
    c = race()
    for frames, finished, expected_best, record in (
            (1200, True, 1200, True),
            (1800, True, 1200, False),
            (1200, True, 1200, False),
            (600, False, 1200, False),
            (900, True, 900, True)):
        c.project = dict(marathon.candidate(), race_frames=frames)
        c.finish_marathon(finished)
        assert c.marathon_records['best_frames'] == expected_best
        assert c.marathon_records['last']['personal_best'] is record
        event = c.take_activity_events()[-1]
        assert ('personal best' in event.body) is record
    assert '0:05 faster' in event.body
    assert c.marathon_records['completed'] == 4
    restored = Collection()
    restored.load(json.loads(json.dumps(c.state_dict())))
    assert restored.details()['marathon']['best_frames'] == 900


def test_marathon_details_distinguish_preparation_running_and_inactive():
    c = race()
    assert c.details()['marathon']['current'] == {'started': False, 'frames': 0, 'checkpoints': 0}
    c.observe(checkpoint(0))
    c.observe(checkpoint(1, 60))
    details = c.details()['marathon']
    assert details['current'] == {'started': True, 'frames': 60, 'checkpoints': 1}
    assert details['total_checkpoints'] == 11
    c.project = None
    assert c.details()['marathon']['current'] is None


def run(emu, c, indexes, monkeypatch):
    """Reach the checkpoints at ``indexes``, writing what each decision queued as the worker does
    (invariants.decided). The decision count is not under test."""
    from types import SimpleNamespace

    from pokesim import invariants
    monkeypatch.setattr(invariants, 'count', lambda *args: None)
    host = SimpleNamespace(store=emu.store, policy=SimpleNamespace(collection=c))
    for index in indexes:
        c.observe(checkpoint(index, index * 60))
        emu._handle_events(invariants.decided(host, checkpoint(index), SimpleNamespace(championships=0)),
                           checkpoint(index))


def written(emu):
    """The race's journal titles and checkpoint scores, oldest first."""
    titles = [row['title'] for row in reversed(emu.store.events())]
    scores = [score for (score,) in emu.store.db.execute(
        "SELECT score FROM progress_events WHERE kind = 'checkpoint' ORDER BY id")]
    return titles, scores


def test_a_reload_to_a_mid_race_save_writes_no_row_of_that_race_again(tmp_path, monkeypatch):
    """The race keeps its number in the save, so the rows it wrote before the reload are not written again. Its
    records still count the finish (docs/design/trained-out-adventure.md, item 3)."""
    emu = game(tmp_path, [scene()])
    c = race()
    run(emu, c, range(3), monkeypatch)
    save = json.loads(json.dumps(c.state_dict()))
    run(emu, c, range(3, len(marathon.COURSE)), monkeypatch)
    restored = Collection()
    restored.load(save)
    run(emu, restored, range(3, len(marathon.COURSE)), monkeypatch)
    assert written(emu) == (['The Kanto Marathon is on!', 'Kanto Marathon finished!'],
                            list(range(1, len(marathon.COURSE))))
    assert restored.marathon_records['completed'] == 1


def test_a_rewind_past_a_restart_writes_the_rest_of_its_race(tmp_path, monkeypatch):
    """An owner restart keeps the journal and the game before it as a save to rewind to, so it keeps the race
    marks too. Marks the restart emptied gave the new game's first race the old race's number, and the rows
    that race wrote under it dropped the rest of the old race's rows after a rewind to it."""
    emu = game(tmp_path, [scene()])
    c = race()
    run(emu, c, range(3), monkeypatch)
    save = json.loads(json.dumps(c.state_dict()))
    emu.store.restart(1, {})
    run(emu, race(), range(len(marathon.COURSE)), monkeypatch)
    restored = Collection()
    restored.load(save)
    run(emu, restored, range(3, len(marathon.COURSE)), monkeypatch)
    # The restart empties the checkpoint scores, and the journal keeps every race's titles.
    assert written(emu) == (['The Kanto Marathon is on!'] * 2 + ['Kanto Marathon finished!'] * 2,
                            list(range(1, len(marathon.COURSE))) + list(range(3, len(marathon.COURSE))))


def test_a_reload_to_before_the_start_runs_a_new_race_that_writes_its_own_rows(tmp_path, monkeypatch):
    emu = game(tmp_path, [scene()])
    c = race()
    save = json.loads(json.dumps(c.state_dict()))
    run(emu, c, range(len(marathon.COURSE)), monkeypatch)
    restored = Collection()
    restored.load(save)
    run(emu, restored, range(len(marathon.COURSE)), monkeypatch)
    assert written(emu) == (['The Kanto Marathon is on!', 'Kanto Marathon finished!'] * 2,
                            list(range(1, len(marathon.COURSE))) * 2)
