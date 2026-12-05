"""Filler that yields nothing gives way (docs/design/finished-adventures.md sections 2.a to 2.f): the
rematch is worth what its experience buys, a dry filler key cools down, a party trainee with no new best
stops keeping the boxed ones in, and the planner says when an adventure is finished.

tests/filler-draws.json holds the first draw of two adventures at the money cap that looped the rematch,
d8571b and 97d34c, each run on its own patched cartridge. It keeps the priced options and which trainees
are boxed, with keys and trainees renamed, and no species, levels, seeds or cartridge bytes.
"""
import json
import random
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim import progress_events, tm_shop
from pokesim.adapter import Gen1Adapter
from pokesim.events import ELITE_FOUR, RunMemory
from pokesim.invariants import PURSE_CAP, REPEAT_LIMIT, Invariants, Repeats, attach, decided
from pokesim.planning import arbiter, cost, values
from pokesim.planning.arbiter import Candidate, Tier
from pokesim.planning.cost import CHAMPION_CLASS, WildOdds
from pokesim.policies import collection as collection_module, marathon, strategic
from pokesim.policies.collection import (Collection, cooled, level_after, party_first, stale_keys)
from pokesim.runtime.headless import RunClock
from pokesim.state.journal import progress_rows
from pokesim.store import Store
from pokesim.strategy_data import SPECIES
from test_collection import state
from test_next_activity import full_postgame
from test_strategy import mon

DRAWS = json.loads(Path(__file__).with_name('filler-draws.json').read_text(encoding='utf-8'))
REMATCH, TRAIN, MARATHON = '3:rematch:LORELEIS_ROOM', '2:train:BULBASAUR', '6:marathon:route'
# Sixty game hours, the soak's judging window.
SOAK = 12_960_000


def draw(name):
    """The fixture's priced options, the project of each key and the party trainees as stale_keys takes
    them, each trainee_key with a stand-in for the Pokémon its level rows name."""
    options, projects, party = [], {}, []
    for key, tier, value, frames, boxed, trainee in DRAWS[name]['options']:
        method = key.split(':')[0]
        options.append(Candidate(key, Tier[tier], value, frames))
        projects[key] = {'method': method, 'box': 1 if boxed else None, 'trainee_key': trainee}
        if method == 'train' and not boxed:
            party.append((trainee, ('trainee', trainee)))
    return options, projects, party


class Drawing:
    """A policy's collection as a decision's count reads it: the running project, with no hunt."""
    repeats = project = project_key = None

    def hunt(self, snapshot):
        return None

    def take_activity_events(self):
        return []


def worker(tmp_path):
    """A live worker as Emulator wires it, its count attached to the policy (invariants.attach), and
    how it decides and how its PlayClock moves on."""
    host = SimpleNamespace(store=Store(tmp_path), policy=SimpleNamespace(collection=Drawing()),
                           play_clock=SimpleNamespace(frames=0), invariants=Invariants(1))
    attach(host, host.policy)

    def ahead(frames):
        host.play_clock.frames += frames
    return host, lambda snapshot: decided(host, snapshot, RunMemory()), ahead


class Run(SimpleNamespace):
    """What a headless run's decisions read: its store, its count and its frame, which stands in for
    the PlayClock as HeadlessRun's RunClock reads it."""

    def __init__(self, **fields):
        super().__init__(**fields)
        self.play_clock = RunClock(self)


def headless(tmp_path, monkeypatch):
    """A Red run as HeadlessRun and Gen1Adapter wire it, with the policy's cartridge reads stubbed, and
    how it decides and how its frame moves on."""
    monkeypatch.setattr(strategic, 'StrategicPolicy', lambda seed: SimpleNamespace(collection=Drawing()))
    monkeypatch.setattr(cost, 'wild_odds', lambda rom, version: None)
    monkeypatch.setattr(tm_shop, 'cartridge_data', lambda raw: ((), ()))
    adapter = Gen1Adapter(b'', '')
    adapter.rom = SimpleNamespace(read_bytes=bytes)
    run = Run(store=Store(tmp_path), frame=0, invariants=Invariants(1), memory=RunMemory())
    run.policy = adapter.new_policy(run, 7)

    def ahead(frames):
        run.frame += frames
    return run, lambda snapshot: adapter.decided(run, snapshot), ahead


def dry_picks(name, frames, host, step2=True):
    """Draw from the fixture for ``frames`` with nothing ever progressing, in the worker's order, on
    ``host`` (worker or headless), and return the keys picked and the pick_repeat report.

    Each decision draws (the collection's pick), then counts and the goal watch notes the running project
    (invariants.decided). Between two projects one decision runs with none, as after a League run, and the
    goal watch writes the ended project's goal row there, so the count reads it after the next draw.
    ``step2`` False draws as main did, with no cooldown and no stale trainees.
    """
    options, projects, party = draw(name)
    run, decide, ahead = host
    repeats, money, picked = run.policy.collection.repeats, PURSE_CAP, []

    def decision(key):
        run.policy.collection.project_key = key
        decide(SimpleNamespace(party=(), in_battle=0, valid=True, started=True, money=money))

    decision(None)
    while run.play_clock.frames < frames:
        clock = run.play_clock.frames
        if step2:
            repeats.ended(money, clock)
        kept = party_first(options, projects, stale_keys(repeats, party) if step2 else ())
        if step2:
            kept = cooled(kept, repeats.dry, clock)
        pick = arbiter.choose(kept)
        if step2:
            repeats.began(pick.key, money)
        picked.append(pick.key)
        decision(pick.key)
        ahead(round(pick.expected_frames))
        decision(None)
    decision(None)
    return picked, run.invariants.report()['pick_repeat']


def rows(store):
    with store.reading() as db:
        return list(progress_rows(db))


@pytest.mark.parametrize('name', sorted(DRAWS))
def test_a_headless_run_makes_the_workers_picks_and_rows_over_the_captured_draws(tmp_path, monkeypatch, name):
    """The ladder gate and the stuck replays play headless, so they count what the live worker counts:
    the same picks, the same pick_repeat and the same progress rows over sixty game hours."""
    played, live = headless(tmp_path / 'headless', monkeypatch), worker(tmp_path / 'worker')
    run = played[0]
    assert run.policy.collection.repeats is run.invariants.repeats
    assert run.goal_watch is run.store.goal_watch is run.policy.goal_watch
    assert dry_picks(name, SOAK, played) == dry_picks(name, SOAK, live)
    assert rows(run.store) == rows(live[0].store)


def rematch_frames(name):
    return next(frames for key, _, _, frames, _, _ in DRAWS[name]['options'] if key.startswith('rematch'))


@pytest.mark.parametrize('name', sorted(DRAWS))
def test_main_loops_the_rematch_on_both_draws_and_step_2_picks_it_twice(tmp_path, name):
    budget = (REPEAT_LIMIT + 1) * rematch_frames(name)
    picked, worst = dry_picks(name, budget, worker(tmp_path / 'main'), step2=False)
    assert set(picked) == {'rematch:1'} and worst == [REPEAT_LIMIT + 1, 'rematch']
    picked, worst = dry_picks(name, budget, worker(tmp_path / 'step2'))
    # A dry rematch cools for a marathon interval, so it comes back once in the same frames.
    assert worst == [2, 'rematch'] and picked[0] == 'rematch:1' and picked.count('rematch:1') == 2
    assert len(set(picked)) > 2


def test_on_d8571b_the_party_trainee_trains_before_the_boxed_ones_come_out(tmp_path):
    options, projects, party = draw('d8571b')
    picked, _ = dry_picks('d8571b', (REPEAT_LIMIT + 1) * rematch_frames('d8571b'), worker(tmp_path))
    assert party == [('t1', ('trainee', 't1'))] and picked[1] == 'train:1'
    # train:1 has no new best in REPEAT_LIMIT picks, so the boxed trainees it kept in may come out.
    picked, _ = dry_picks('d8571b', SOAK, worker(tmp_path / 'soak'))
    first = next(number for number, key in enumerate(picked) if projects[key]['box'])
    assert first >= REPEAT_LIMIT


def test_on_97d34c_every_trainee_is_boxed_so_one_comes_out_after_the_rematch(tmp_path):
    _, projects, party = draw('97d34c')
    picked, _ = dry_picks('97d34c', (REPEAT_LIMIT + 1) * rematch_frames('97d34c'), worker(tmp_path))
    assert party == [] and projects[picked[1]]['method'] == 'train' and projects[picked[1]]['box']


@pytest.mark.parametrize('name', sorted(DRAWS))
def test_a_fully_dry_draw_stays_under_the_limit_for_sixty_game_hours(tmp_path, name):
    _, worst = dry_picks(name, SOAK, worker(tmp_path))
    assert worst[1] == 'rematch' and worst[0] < REPEAT_LIMIT


def options(*rows):
    return [Candidate(key, tier, values.SMALL, frames) for key, tier, frames in rows]


def test_a_dry_filler_key_sits_out_a_marathon_interval_unless_all_filler_is_cooling():
    drawn = options((REMATCH, Tier.FILLER, 100), (TRAIN, Tier.FILLER, 300), (MARATHON, Tier.RACE, 200))
    assert [o.key for o in cooled(drawn, {REMATCH: 1000}, 1000)] == [TRAIN, MARATHON]
    assert cooled(drawn, {REMATCH: 1000}, 1000 + marathon.INTERVAL) == drawn
    # Only filler cools, and when every filler key is cooling the planner picks as it would without.
    assert cooled(drawn, {REMATCH: 0, TRAIN: 0}, 10) == drawn
    assert cooled(drawn, {MARATHON: 0}, 10) == drawn


def test_a_stale_party_trainee_keeps_no_boxed_trainee_in():
    drawn = options(('party', Tier.FILLER, 300), ('boxed', Tier.FILLER, 100))
    projects = {'party': {'method': 'train', 'box': None, 'trainee_key': 'p'},
                'boxed': {'method': 'train', 'box': 1, 'trainee_key': 'b'}}
    assert [o.key for o in party_first(drawn, projects)] == ['party']
    assert party_first(drawn, projects, {'p'}) == drawn
    repeats = Repeats()
    repeats.goals = REPEAT_LIMIT
    repeats.best_at[(1, 'a')] = 1
    assert stale_keys(repeats, [('p', (1, 'a')), ('q', (2, 'b')), (None, (3, 'c'))]) == {'q'}


def collection(milestones=()):
    c = Collection()
    c.milestones = {'level_100': list(milestones)}
    return c


BULBASAUR = 0x99


def test_the_rematch_at_the_cap_is_worth_what_its_experience_buys_the_party():
    party = (mon(level=50), mon(level=100))
    c = collection()
    # Nobody below 100 can attack, so nobody gains anything.
    assert c.league_gain(state(party=(mon(level=100), mon(level=50, moves=(0, 0, 0, 0))))) == 0
    # Without the cartridge's League parties the run is filler.
    assert c.league_gain(state(party=party)) == values.SMALL
    # The run's experience is shared by both fighters, the one at 100 included.
    c.wild = SimpleNamespace(league_experience=400000)
    growth = SPECIES[BULBASAUR].get('growth')
    assert c.league_gain(state(party=party)) == pytest.approx(values.level_step(50, level_after(50, growth, 200000)))
    assert c.league_gain(state(party=party)) > values.SMALL
    # A family that holds its level 100 credit gains nothing the Pokédex counts.
    assert collection(range(1, 152)).league_gain(state(party=party)) == values.SMALL


class Trainers(dict):
    """A trainer table that counts its walks."""
    walks = 0

    def values(self):
        self.walks += 1
        return super().values()


def test_the_league_runs_experience_walks_the_trainer_table_once_per_cartridge():
    party = [{'species': 1, 'level': 50}]
    trainers = Trainers({number: {'class': kind, 'party': party}
                         for number, kind in enumerate([*ELITE_FOUR, CHAMPION_CLASS])})
    odds = WildOdds(SimpleNamespace(species={1: {'base_exp': 70}}, trainers=trainers))
    # Four Elite Four parties and the mean of one Champion party, each at 70 * 50 / 7, half again.
    assert odds.league_experience == pytest.approx(5 * 70 * 50 / 7 * 1.5)
    assert odds.league_experience == odds.league_experience
    assert trainers.walks == 1


def said_unverified(caplog):
    return sum('cooldown: unverified' in record.getMessage() for record in caplog.records)


def test_a_postgame_draw_with_no_count_attached_says_once_that_its_cooldown_is_unverified(monkeypatch, caplog):
    monkeypatch.setattr(collection_module, '_UNVERIFIED', [])
    for _ in range(2):
        c, s, nav = full_postgame()
        c.pick(s, nav, random.Random(3), SimpleNamespace(key='story'))
    assert said_unverified(caplog) == 1
    # The live worker attaches its count, so it never says it.
    monkeypatch.setattr(collection_module, '_UNVERIFIED', [])
    caplog.clear()
    c, s, nav = full_postgame()
    c.repeats = Repeats()
    c.pick(s, nav, random.Random(3), SimpleNamespace(key='story'))
    assert said_unverified(caplog) == 0


def rematches(c, s, nav):
    drawn, projects, *_ = c.offers(s, nav, random.Random(3))
    return [o for o in drawn if projects[o.key]['method'] == 'rematch']


def test_a_full_party_at_100_is_offered_no_rematch_at_the_cap():
    c, s, nav = full_postgame()
    assert [o.tier for o in rematches(c, s, nav)] == [Tier.FILLER]
    s = replace(s, party=tuple(replace(member, level=100) for member in s.party))
    assert rematches(c, s, nav) == []


def finished(c, owned=151, worth=values.SMALL):
    drawn = options((REMATCH, Tier.FILLER, 100), ('grass', Tier.FILLER, 300))
    drawn.append(Candidate('hunt', Tier.UPGRADE, worth, 100))
    projects = {REMATCH: {'method': 'rematch'}, 'grass': {'method': 'grass'}, 'hunt': {'method': 'grass'}}
    return c.finished_test(state(owned=frozenset(range(1, owned + 1))), drawn, projects)


def test_an_adventure_with_everything_held_and_only_small_filler_left_is_finished():
    assert finished(collection(range(1, 152)))
    assert not finished(collection(range(1, 151)))
    assert not finished(collection(range(1, 152)), owned=150)
    assert not finished(collection(range(1, 152)), worth=values.SMALL * 2)
    c = collection(range(1, 152))
    c.peer_demand, c.demand_until = {BULBASAUR: 1}, c.clock + 1
    assert not finished(c)


def write(store, kind, goal, net=None, identity=None, score=None):
    with store.transaction() as db:
        progress_events.record(db, kind, frame=0, goal=goal, net=net, species=1, identity=identity, score=score)


def test_a_draw_cools_the_project_the_last_draw_started_when_its_run_made_no_progress(tmp_path):
    store = Store(tmp_path)
    repeats = Repeats()
    repeats.store = store
    write(store, 'level', TRAIN, identity='a', score=50)
    repeats.began(REMATCH, 10000)
    write(store, 'league', REMATCH, net=1)
    write(store, 'level', REMATCH, identity='a', score=50)
    repeats.ended(10000, 700)
    # A lap and a level at the Pokémon's best are no progress.
    assert repeats.dry == {REMATCH: 700} and repeats.run is None
    repeats.began(TRAIN, 10000)
    write(store, 'level', TRAIN, identity='a', score=51)
    repeats.ended(10000, 800)
    repeats.began(MARATHON, 10000)
    repeats.ended(40000, 900)
    # A new best and a purse rise are, and a draw with no run started before it cools nothing.
    repeats.ended(10000, 1000)
    assert repeats.dry == {REMATCH: 700}


def test_with_no_store_or_one_that_fails_a_draw_cools_nothing(tmp_path, caplog):
    repeats = Repeats()
    repeats.began(REMATCH, 10000)
    repeats.ended(10000, 700)
    assert repeats.dry == {} and repeats.run is None

    class Broken:
        def reading(self):
            raise OSError('gone')

    repeats.store = Broken()
    repeats.began(REMATCH, 10000)
    repeats.ended(10000, 700)
    assert repeats.dry == {} and repeats.failed and caplog.text.count('cannot read the progress rows') == 1
