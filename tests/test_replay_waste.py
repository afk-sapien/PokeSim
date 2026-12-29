"""The gate reports the span trace and the bounded join of docs/design/waste-measure.md, and never judges by them."""
from types import SimpleNamespace

from pokesim.replay import waste
from pokesim.replay.waste import SpanTrace, bounded, met, objective, unresolved


def _span(row, start, frames, objective=0, done=None, events=(), closed='switch', key=None):
    return {'row': row, 'key': key or row.split(' ', 1)[0], 'start': start, 'end': start + frames, 'frames': frames,
            'events': [list(event) for event in events], 'progressed': bool(events), 'closed': closed,
            'objective': objective, 'done': done}


def _back(row, start, frames, done, objective=0):
    """A return of ``row`` whose goal event shows its objective done at frame ``done``."""
    return _span(row, start, frames, objective, done, events=[(done, 'flag')])


def test_a_hunt_that_had_its_turn_is_no_waste_and_one_given_up_early_is():
    from pokesim.planning.jobs import SHINY, TRAIN
    from pokesim.planning.rotation import HUNT_TURN, Rotation, Work
    from pokesim.replay.rung import HuntTurns
    rotation, hunts = Rotation(), HuntTurns()
    policy = SimpleNamespace(turns=SimpleNamespace(rotation=rotation))
    hunt, train = SimpleNamespace(key='collection_hunt'), SimpleNamespace(key='collection_train')
    early, first, last, other = (['row', 100, False, {'closed': how}] for how in ('switch', 'switch', None, None))
    wasted = {'row': 200}
    rotation.begin(Work(SHINY, 1))
    assert hunts.look(policy, hunt, early) == []
    rotation.kind = None
    rotation.begin(Work(SHINY, 2))
    assert hunts.look(policy, hunt, first) == []
    rotation.charge(HUNT_TURN)
    # A visit cut the turn's hunt in two.
    assert hunts.look(policy, train, other) == [] and hunts.look(policy, hunt, last) == []
    rotation.begin(Work(TRAIN, 3))
    hunts.credit(policy, train, other, wasted)
    # The closed piece leaves the waste it was booked as, and the one still open never becomes any.
    assert [each[2] for each in (early, first, last, other)] == [False, True, True, False] and wasted == {'row': 100}
    assert hunts.look(SimpleNamespace(), None, other) == []


def test_a_single_dry_try_is_found_when_its_row_returns_and_shows_the_objective_done():
    # A hideout elevator span that closed with no event, then the same row came back and the guard was gone.
    spans = [_span('elevator', 0, 500), _back('elevator', 600, 300, 850)]
    assert bounded(spans) == (0, [0], 0)


def test_two_dry_tries_before_the_success_credit_neither():
    spans = [_span('elevator', 0, 500), _span('elevator', 600, 400), _back('elevator', 1100, 300, 1300)]
    assert bounded(spans) == (900, [], 0)


def test_a_return_that_does_not_show_the_objective_done_credits_nothing():
    # An item picked up while fishing is a goal event on the row, but the fish is not caught.
    spans = [_span('rod', 0, 500), _span('rod', 600, 300, events=[(700, 'item')])]
    assert bounded(spans) == (500, [], 0)
    assert bounded([_span('rod', 0, 500), _back('rod', 600, 300, 800, objective=1)]) == (500, [], 0)


def test_a_dry_span_with_no_objective_is_never_credited():
    # A goal outside the story tables, a row with no done_when, or one the read cannot judge.
    spans = [_span('hunt', 0, 500, objective=None), _span('hunt', 600, 300, objective=None, events=[(700, 'dex')])]
    assert bounded(spans) == (500, [], 0)


def test_a_supply_stop_in_between_neither_credits_nor_resets_and_another_row_that_progresses_blocks():
    heal = _span('heal', 500, 100, objective=None, events=[(550, 'healed')])
    spans = [_span('elevator', 0, 500), heal, _back('elevator', 600, 300, 850)]
    assert bounded(spans) == (0, [0], 0)
    battle = _span('train', 500, 100, objective=None, events=[(550, 'experience')])
    spans = [_span('elevator', 0, 500), battle, _back('elevator', 600, 300, 850)]
    assert bounded(spans) == (500, [], 0)


def test_a_battle_that_pauses_the_return_and_progresses_blocks_the_credit():
    # The return opens, a wild battle pauses it and earns experience, and the objective shows done after.
    back = _back('elevator', 600, 300, 880)
    spans = [_span('elevator', 0, 500), back, _span('wild', 700, 100, objective=None, events=[(750, 'experience')],
                                                    closed='resume')]
    assert bounded(spans) == (500, [], 0)


def test_a_try_after_the_objective_was_last_shown_done_counts_alone():
    spans = [_span('elevator', 0, 100, done=80, events=[(80, 'flag')]), _span('elevator', 200, 300, objective=0),
             _back('elevator', 600, 300, 850)]
    # The first span showed objective 0 done, so the next try at objective 0 is the only one since.
    assert bounded(spans) == (0, [1], 0)


def test_the_open_and_paused_spans_stay_unjudged_and_a_span_that_shows_its_objective_done_is_found():
    spans = [_span('elevator', 0, 500, done=400), _span('walk', 500, 200, closed='paused'),
             _span('heal', 700, 100, closed='open')]
    assert bounded(spans) == (0, [], 1)
    assert unresolved(spans) == 300


def _read(badges, valid=True):
    return SimpleNamespace(badges=badges, party=(), items=(), valid=valid)


def test_the_objective_is_the_first_story_row_not_yet_done(monkeypatch):
    rows = ({'done_when': {'badges': 1}}, {'done_when': {'badges': 2}}, {'done_when': {'badges': 4}})
    monkeypatch.setattr(waste.story, 'rows', lambda generation, game, key: rows if key == 'gym' else
                        (_ for _ in ()).throw(KeyError(key)))
    assert objective(2, 'gold', 'gym', _read(1)) == 1
    assert objective(2, 'gold', 'gym', _read(7)) is None
    assert objective(2, 'gold', 'hunt', _read(1)) is None
    assert objective(2, 'gold', 'gym', _read(1, valid=False)) is None
    assert met(2, {'pokegear': 2}, _read(0)) is None
    assert met(1, {'flags': ['{fossil}']}, _read(0)) is None
    assert met(2, {}, _read(0)) is None


def _on(name, x, y):
    ids = {'ICE_PATH_B1F': 1, 'ICE_PATH_1F': 2, 'GOLDENROD_UNDERGROUND_WAREHOUSE': 3}
    return SimpleNamespace(map=ids[name], x=x, y=y, badges=0, party=(), valid=True, data=SimpleNamespace(map_ids=ids),
                           event=lambda flag: False)


def test_a_done_test_by_place_reads_the_map_and_its_bounds():
    # The Ice Path climb is done on B1F below row 20.
    climb = {'at': [{'map': 'ICE_PATH_B1F', 'y_min': 21}]}
    assert met(2, climb, _on('ICE_PATH_B1F', 11, 26)) is True
    assert met(2, climb, _on('ICE_PATH_B1F', 3, 14)) is False
    assert met(2, climb, _on('ICE_PATH_1F', 11, 26)) is False
    leave = {'off': ['GOLDENROD_UNDERGROUND_WAREHOUSE']}
    assert met(2, leave, _on('ICE_PATH_1F', 0, 0)) is True
    assert met(2, leave, _on('GOLDENROD_UNDERGROUND_WAREHOUSE', 0, 0)) is False


def test_every_story_step_has_a_done_test_and_ends_where_its_test_by_place_holds():
    # A step ends on its own tile, or where "then" puts the player.
    for generation, games in ((1, ('red', 'yellow')), (2, ('gold', 'silver', 'crystal'))):
        for game in games:
            for row in waste.story.steps(generation, game):
                need = row['done_when']
                assert need, (game, row['key'])
                if 'at' in need or 'off' in need:
                    end = row.get('then', row)
                    assert all(waste.places(need, {end['map']}.__contains__, end['x'], end['y'])), (game, row['key'])


def test_the_trace_marks_the_frame_its_objective_shows_done(monkeypatch):
    rows = ({'done_when': {'badges': 1}}, {'done_when': {'badges': 2}})
    monkeypatch.setattr(waste.story, 'rows', lambda generation, game, key: rows)
    trace = SpanTrace(2, 'gold', 1000)
    record = trace.open('gym', 'gym', 1000, _read(1))
    trace.step(record, 1100, 100, [], _read(1))
    trace.step(record, 1250, 150, [SimpleNamespace(kind='badge')], _read(3))
    trace.step(record, 1300, 50, [], _read(0))
    trace.close(record, 'switch')
    assert record == {'row': 'gym', 'key': 'gym', 'start': 0, 'end': 300, 'frames': 300, 'events': [[250, 'badge']],
                      'progressed': True, 'closed': 'switch', 'objective': 1, 'done': 250}
