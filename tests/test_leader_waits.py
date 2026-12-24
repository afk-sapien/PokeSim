"""Before a Gen I leader the best matchup trains in waits of a few levels, with a try after each (planning/waits.py)."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.planning import readiness as oracle
from pokesim.planning import waits
from pokesim.planning.losses import Losses
from pokesim.policies import progression, strategic
from pokesim.policies.errands import Heal
from pokesim.policies.progression import BOSS_TABLE, Goal, boss_training, rest_first
from pokesim.policies.strategic import StrategicPolicy
from pokesim.runtime.policy import PolicyContext
from pokesim.store import Store
from pokesim.strategy_data import MAPS, MOVES, SPECIES
from test_boss_losses import HARDEN, step_before
from test_events import snap
from test_screen import fake_mem
from test_strategy import mon

ACE = BOSS_TABLE.row('volcano').ace
BLAINE = Goal('volcano', 'Challenge Blaine', 'Win the badge')
WARTORTLE, BLASTOISE = (next(sid for sid, data in SPECIES.items() if data['name'] == name)
                        for name in ('WARTORTLE', 'BLASTOISE'))
NIGHT_SHADE = next(mid for mid, data in MOVES.items() if data['name'] == 'NIGHT_SHADE')


def member(name, level, **changes):
    """A party Pokémon of its own: its DVs and nickname tell it from the others through a level or a reorder."""
    dvs = (sum(map(ord, name)) % 16, 1, 2, 3, 4)
    return mon(level=level, nick=name, trainer_id=7, dvs=dvs, **changes)


@pytest.fixture(autouse=True)
def scores(monkeypatch):
    """Each member's rested matchup score by nickname. One with half its HP or less scores half."""
    given = {}

    def readiness(s, bit=None):
        rows = [{'index': i, 'score': given.get(p.nick, 0) // (1 if p.hp * 2 > p.max_hp else 2)}
                for i, p in enumerate(s.party)]
        return {'score': max((row['score'] for row in rows), default=0), 'members': rows, 'lead': 0}
    monkeypatch.setattr(progression, 'readiness', readiness)
    return given


def before(party, here='CINNABAR_ISLAND', badges=63):
    return snap(map=MAPS[here], badges=badges, party=tuple(party))


def asked(party, losses, **where):
    """The member and level the training before Blaine names, or None once the team goes in."""
    goal = boss_training(before(party, **where), BLAINE, losses)
    return goal and (goal.choice.mon.nick, goal.choice.level)


def test_the_best_matchup_trains_five_levels_and_the_team_tries_again(scores):
    # A Yellow run lost to Blaine up to 30 times. Its Water member scored best at Lv 36 and never led, while
    # the training waited for the Lv 53 fighter, whose bar the losses had already met.
    scores.update(TOP=20, WATER=71)
    top, water = member('TOP', 53), member('WATER', 36)
    losses = Losses()
    losses.note('volcano', 53)
    assert asked((top, water), losses) == ('WATER', 41)
    # The choice holds while its member grows, and though another scores better by then.
    scores['TOP'] = 74
    assert asked((top, replace(water, level=40)), losses) == ('WATER', 41)
    # After the fifth level the team goes in, and a next loss starts the next wait from there.
    grown = replace(water, level=41)
    assert asked((top, grown), losses) is None
    assert asked((top, grown), losses) is None
    scores['TOP'] = 20
    losses.note('volcano', 53)
    assert asked((top, grown), losses) == ('WATER', 46)


def test_a_loss_at_the_same_level_still_starts_a_new_wait(scores):
    # The noted level only rises, and a try after a wait may lose with the same best fighter.
    scores['WATER'] = 90
    losses = Losses()
    losses.note('volcano', 53)
    top, water = member('TOP', 53), member('WATER', 41)
    assert asked((top, water), losses) == ('WATER', 46)
    grown = replace(water, level=44)
    losses.note('volcano', 53)
    assert losses.levels() == {'volcano': 53}
    assert asked((top, grown), losses) == ('WATER', 49)


def test_before_a_loss_a_wait_also_ends_once_the_matchup_is_enough(scores):
    scores['WATER'] = 71
    losses, party = Losses(), (member('TOP', 53), member('WATER', 36))
    assert asked(party, losses) == ('WATER', 41)
    scores['WATER'] = oracle.READY
    assert asked(party, losses) is None
    # After a loss the score that lost does not end the wait.
    losses.note('volcano', 53)
    assert asked(party, losses) == ('WATER', 41)


def test_a_wait_before_any_loss_is_as_long_as_one_after(scores):
    scores['WATER'] = 40
    losses, water = Losses(), member('WATER', 36)
    assert asked((water,), losses) == ('WATER', 41)
    assert asked((replace(water, level=41),), losses) is None


def test_a_member_near_the_cap_trains_to_it_and_the_next_best_takes_the_wait_after(scores):
    scores.update(WATER=80, NEXT=60, TOP=30)
    cap = ACE + oracle.MARGIN
    water, second, top = member('WATER', cap - 2), member('NEXT', 40), member('TOP', cap + 3)
    losses = Losses()
    losses.note('volcano', cap + 3)
    assert asked((top, second, water), losses) == ('WATER', cap)
    done = replace(water, level=cap)
    assert asked((top, second, done), losses) is None
    # At the cap it cannot go on, so the next best takes the wait: a loss never sends the same team back in.
    losses.note('volcano', cap + 3)
    assert asked((top, second, done), losses) == ('NEXT', 45)
    # Only with every able member at the cap does the team go in as it is.
    losses.note('volcano', cap + 3)
    assert asked((top, replace(second, level=cap), done), losses) is None
    # A member the ground cannot train does not hold the team back then.
    assert asked((top, done, member('LOW', 5)), losses) is None


def test_no_wait_asks_for_more_than_level_100(scores, monkeypatch):
    monkeypatch.setattr(oracle, 'MARGIN', 60)
    scores['TOP'] = 40
    assert asked((member('TOP', 98),), Losses()) == ('TOP', 100)
    assert asked((member('TOP', 100),), Losses()) is None


def test_only_a_member_that_can_train_there_is_chosen(scores):
    # A Lv 5 catch with the right type faints on the mansion's floor, and one with no attack earns nothing.
    scores.update(LOW=95, IDLE=90, WATER=60)
    party = (member('LOW', 5), member('IDLE', 50, moves=(HARDEN, 0, 0, 0), pp=(30, 0, 0, 0)), member('WATER', 40),
             member('TOP', 53))
    losses = Losses()
    losses.note('volcano', 53)
    assert asked(party, losses) == ('WATER', 45)
    # When nobody is strong enough for the ground, the best fighter still trains.
    assert asked((member('LOW', 5), member('MORE', 9)), losses) == ('MORE', 14)


def test_equal_matchups_train_the_higher_level(scores):
    scores.update(LOW=60, HIGH=60)
    assert asked((member('LOW', 36), member('HIGH', 45)), Losses()) == ('HIGH', 50)


def test_the_choice_and_its_start_outlive_a_reload(scores, tmp_path):
    scores['WATER'] = 71
    store = Store(tmp_path)
    policy = StrategicPolicy(1)
    store.attach(policy, 1)
    policy.losses.note('volcano', 53)
    top, water = member('TOP', 53), member('WATER', 36)
    assert asked((top, water), policy.losses) == ('WATER', 41)
    reloaded = StrategicPolicy(1)
    store.attach(reloaded, 1)
    # Three levels on, moved to the front: five levels stay five, not eight.
    grown = replace(water, level=39)
    assert asked((grown, top), reloaded.losses) == ('WATER', 41)
    assert asked((replace(water, level=41), top), reloaded.losses) is None
    # A finished wait stays finished through a reload too.
    again = StrategicPolicy(1)
    store.attach(again, 1)
    assert asked((replace(water, level=41), top), again.losses) is None
    store.close()


def test_an_owner_restart_keeps_the_store_and_forgets_the_old_games_losses(scores, tmp_path):
    scores['WATER'] = 71
    store = Store(tmp_path)
    policy = StrategicPolicy(1)
    store.attach(policy, 1)
    policy.losses.note('volcano', 53, ace=47)
    assert asked((member('TOP', 53), member('WATER', 36)), policy.losses) == ('WATER', 41)
    store.restart(1, {})
    policy.reset()
    assert (policy.losses.levels(), policy.losses.aces(), policy.losses.waits()) == ({}, {}, {})
    policy.losses.note('boulder', 9)
    again = StrategicPolicy(1)
    store.attach(again, 1)
    assert again.losses.levels() == {'boulder': 9}
    store.close()


def test_one_blackout_is_one_loss_however_many_decisions_it_lasts(monkeypatch):
    policy, noted = StrategicPolicy(1), []
    monkeypatch.setattr(policy, 'note_boss_loss', noted.append)
    party = (member('TOP', 53), member('WATER', 41))
    down = tuple(replace(mon, hp=0) for mon in party)
    for in_battle, team in ((2, party), (2, down), (2, down), (2, down), (0, party), (2, party), (2, down), (2, down)):
        s = snap(map=MAPS['CINNABAR_GYM'], x=3, y=5, badges=63, in_battle=in_battle, party=team)
        policy.observed_map = s.map
        policy.step(PolicyContext(s, 0, fake_mem({})))
    assert len(noted) == 2


def test_the_choice_is_dropped_when_its_member_leaves_or_can_no_longer_train(scores):
    scores.update(WATER=71, NEXT=50)
    top, water, second = member('TOP', 53), member('WATER', 36), member('NEXT', 42)
    losses = Losses()
    assert asked((top, water, second), losses) == ('WATER', 41)
    # Boxed: the next best starts a wait of its own.
    assert asked((top, second), losses) == ('NEXT', 47)
    losses = Losses()
    assert asked((top, water, second), losses) == ('WATER', 41)
    # Its last attack was replaced.
    idle = replace(water, moves=(HARDEN, 0, 0, 0), pp=(30, 0, 0, 0))
    assert asked((top, idle, second), losses) == ('NEXT', 47)
    # One that fainted or spent its PP only needs a heal, so its choice stays.
    losses = Losses()
    assert asked((top, water, second), losses) == ('WATER', 41)
    assert asked((top, replace(water, hp=0, pp=(0, 0, 0, 0)), second), losses) == ('WATER', 41)


def test_an_older_save_trains_the_levels_it_took_back(scores):
    scores.update(WATER=71, NEXT=50)
    top, water, second = member('TOP', 53), member('WATER', 39), member('NEXT', 42)
    losses = Losses()
    losses.note('volcano', 53)
    assert asked((top, water, second), losses) == ('WATER', 44)
    assert asked((top, replace(water, level=44), second), losses) is None
    # The save from before the wait: its levels are gone, so the wait is no longer finished.
    assert asked((top, water, second), losses) == ('WATER', 44)
    # A save from further back starts the five levels from there.
    assert asked((top, replace(water, level=36), second), losses) == ('WATER', 41)
    assert asked((top, replace(water, level=41), second), losses) is None


def test_a_member_that_leaves_after_its_wait_and_returns_swaps_nothing(scores):
    scores.update(WATER=71, NEXT=50)
    top, water, second = member('TOP', 53), member('WATER', 36), member('NEXT', 42)
    losses = Losses()
    losses.note('volcano', 53)
    assert asked((top, water, second), losses) == ('WATER', 41)
    done, grown = replace(water, level=41), replace(second, level=47)
    assert asked((top, done, second), losses) is None
    # The team that finished the wait is gone, so the next best trains, and it keeps the wait from there on.
    assert asked((top, second), losses) == ('NEXT', 47)
    assert asked((top, done, second), losses) == ('NEXT', 47)
    assert asked((top, done, grown), losses) is None
    assert asked((top, grown), losses) is None


def test_the_member_evolving_or_moving_keeps_the_wait(scores):
    scores['WATER'] = 71
    top, water = member('TOP', 53), member('WATER', 35, species=WARTORTLE)
    losses = Losses()
    assert asked((top, water), losses) == ('WATER', 40)
    evolved = replace(water, species=BLASTOISE, level=36)
    assert waits.slot(losses, 'volcano', (evolved, top)) == 0
    assert asked((evolved, top), losses) == ('WATER', 40)
    assert waits.slot(losses, 'volcano', (top,)) is None


def test_a_member_whose_only_attack_is_night_shade_trains_and_leads(scores, monkeypatch):
    # The move table gives Night Shade no power, and its damage is the user's level.
    scores['GHOST'] = 71
    top, ghost = member('TOP', 53), member('GHOST', 36, moves=(NIGHT_SHADE, 0, 0, 0), pp=(15, 0, 0, 0))
    assert asked((top, ghost), Losses()) == ('GHOST', 41)
    assert step_before(monkeypatch, (top, ghost), BLAINE, 63, lost=53) == ('train_volcano', 1)


def test_a_reload_inside_the_gym_after_a_loss_trains_and_before_one_goes_on(scores):
    scores['WATER'] = 71
    losses, party = Losses(), (member('WATER', 36),)
    assert asked(party, losses, here='CINNABAR_GYM') is None
    losses.note('volcano', 36)
    assert asked(party, losses, here='CINNABAR_GYM') == ('WATER', 41)


def test_the_member_of_the_wait_leads_the_training_and_steps_back_when_it_cannot_fight(scores, monkeypatch):
    # The fighter in front earns the experience, so the wait and the lead must name the same member.
    scores['WATER'] = 71
    top, water = member('TOP', 53), member('WATER', 36)
    assert step_before(monkeypatch, (top, water), BLAINE, 63) == ('train_volcano', 1)
    assert step_before(monkeypatch, (top, water), BLAINE, 63, lost=53) == ('train_volcano', 1)
    assert step_before(monkeypatch, (water, top), BLAINE, 63, lost=53) == ('train_volcano', 0)
    monkeypatch.setattr(StrategicPolicy, '_boss_check', lambda *args: None)
    monkeypatch.setattr(Heal, 'offer', lambda *args: (None, None))
    assert step_before(monkeypatch, (replace(water, hp=0), top), BLAINE, 63) == ('train_volcano', 1)


def test_a_finished_wait_goes_in_rested(scores):
    # The member that trained comes off the grass hurt, and its rested score is what chose it.
    scores['WATER'] = 71
    losses, water = Losses(), member('WATER', 36)
    losses.note('volcano', 53)
    hurt = replace(water, level=41, hp=15)
    assert asked((water,), losses) == ('WATER', 41)
    # No heal ends a wait after a loss.
    assert not rest_first(before((replace(water, hp=15),)), 'volcano', losses)
    assert asked((hurt,), losses) is None
    assert rest_first(before((hurt,)), 'volcano', losses)
    assert not rest_first(before((replace(water, level=41),)), 'volcano', losses)
    # Inside the gym the team carries on.
    assert not rest_first(before((hurt,), here='CINNABAR_GYM'), 'volcano', losses)


def test_a_party_that_a_heal_makes_ready_starts_no_wait(scores):
    scores['WATER'] = 80
    losses, hurt = Losses(), (member('WATER', 36, hp=15),)
    assert boss_training(before(hurt), BLAINE, losses, lambda: True) is None
    assert losses.waits() == {}
    # With its heal trips spent it trains after all.
    assert boss_training(before(hurt), BLAINE, losses, lambda: False).choice.level == 41


def test_the_league_and_a_story_goal_keep_the_loss_bar():
    losses = Losses()
    losses.note('league', 55)
    losses.note('rocket_boss', 32)
    s = before((member('TOP', 55),), here='INDIGO_PLATEAU_LOBBY', badges=255)
    goal = boss_training(s, SimpleNamespace(key='league_lorelei', title='Challenge Lorelei'), losses)
    assert goal.choice is None and 'level 57' in goal.reason
    s = before((member('TOP', 32),), here='ROCKET_HIDEOUT_B4F', badges=15)
    goal = boss_training(s, SimpleNamespace(key='rocket_boss', title='Defeat Giovanni'), losses)
    assert goal.choice is None and 'level 34' in goal.reason
    assert losses.waits() == {}
    assert strategic.BOSS_TABLE is BOSS_TABLE
