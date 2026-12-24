"""From the third loss in a row to a Gen I leader the best matchup trains in waits, with a try after each
(planning/waits.py)."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.emulator import Emulator
from pokesim.planning import league, waits
from pokesim.planning import readiness as oracle
from pokesim.planning.losses import Losses
from pokesim.policies import progression, strategic
from pokesim.policies.errands import Heal
from pokesim.policies.progression import BOSS_TABLE, Goal, boss_training, gain_band, power, rest_first
from pokesim.policies.strategic import StrategicPolicy
from pokesim.runtime.policy import PolicyContext
from pokesim.runtime.supervision import NEVER_ENDED
from pokesim.store import Store
from pokesim.strategy_data import MAPS, MOVES, SPECIES
from test_battle_reload_repeat import red
from test_boss_losses import HARDEN, step_before
from test_events import snap
from test_screen import fake_mem
from test_strategy import mon

ACE = progression.OPPONENTS[64][2]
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
    """Each member's rested matchup score by nickname. One with half its HP or less scores half.

    A score under ``('real', name)`` counts only against the leader's real moves."""
    given = {}

    def readiness(s, bit=None, real=False):
        rows = []
        for i, p in enumerate(s.party):
            score = given.get(p.nick, 0)
            if real:
                score = given.get(('real', p.nick), score)
            rows.append({'index': i, 'score': score // (1 if p.hp * 2 > p.max_hp else 2)})
        best = max(rows, key=lambda row: row['score'])
        return {'score': best['score'], 'members': rows, 'lead': best['index']}
    monkeypatch.setattr(progression, 'readiness', readiness)
    return given


def before(party, here='CINNABAR_ISLAND', badges=63):
    return snap(map=MAPS[here], badges=badges, party=tuple(party))


def lose(losses, level=53, times=1):
    """Lose to Blaine ``times`` times in his gym with a best fighter at ``level``."""
    s = before((member('TOP', level),), here='CINNABAR_GYM')
    for _ in range(times):
        league.note_loss(BOSS_TABLE, losses, 'volcano', s.map, s, power)
        losses.battle_over()
    return losses


def beaten(level=53):
    """The losses of a run that lost to Blaine often enough to train in waits."""
    return lose(Losses(), level, 3)


def asked(party, losses, **where):
    """The member and level the wait before Blaine names, or None once the team goes in."""
    goal = boss_training(before(party, **where), BLAINE, losses)
    return goal and (goal.choice.mon.nick, goal.choice.level)


def test_below_three_losses_in_a_row_the_loss_bar_and_the_guessed_moves_decide(scores):
    scores.update({'TOP': 20, 'WATER': 71, ('real', 'WATER'): 90})
    top, water = member('TOP', 48), member('WATER', 36)
    # No loss: the score against the guessed moves is short, so the matchup rule trains, with no wait.
    losses = Losses()
    goal = boss_training(before((top, water)), BLAINE, losses)
    assert goal.key == 'train_volcano' and goal.choice is None and not goal.best_leads
    for _ in range(2):
        lose(losses, 48)
        goal = boss_training(before((top, water)), BLAINE, losses)
        assert goal.choice is None and goal.best_leads and 'level 50' in goal.reason
        assert waits.lead(losses, 'volcano', (water, top), power) == 1
        assert gain_band(before((top, water)), goal.key, 9, losses) == gain_band(before((top, water)), None, 9, losses)
        # Two levels on the team goes in, once its score is enough.
        scores['TOP'] = 80
        assert boss_training(before((replace(top, level=50), water)), BLAINE, losses) is None
        scores['TOP'] = 20
    # The third starts the wait.
    assert asked((top, water), lose(losses, 48)) == ('WATER', 41)
    assert gain_band(before((top, water)), 'train_volcano', 9, losses) == (0, ACE + oracle.MARGIN)


def test_the_real_moves_choose_who_trains(scores):
    scores.update({'TOP': 20, 'WATER': 71, 'GRASS': 40, ('real', 'WATER'): 30, ('real', 'GRASS'): 60})
    assert asked((member('TOP', 53), member('WATER', 36), member('GRASS', 38)), beaten()) == ('GRASS', 43)


def test_the_best_matchup_trains_five_levels_and_the_team_tries_again(scores):
    # A Yellow run lost to Blaine up to 30 times. Its Water member scored best at Lv 36 and never led, while
    # the training waited for the Lv 53 fighter, whose bar the losses had already met.
    scores.update(TOP=20, WATER=71)
    top, water = member('TOP', 53), member('WATER', 36)
    losses = beaten()
    assert asked((top, water), losses) == ('WATER', 41)
    # The choice holds while its member grows, and though another scores better by then.
    scores['TOP'] = 74
    assert asked((top, replace(water, level=40)), losses) == ('WATER', 41)
    # After the fifth level the team goes in, and a next loss starts the next wait from there.
    grown = replace(water, level=41)
    assert asked((top, grown), losses) is None
    assert asked((top, grown), losses) is None
    scores['TOP'] = 20
    assert asked((top, grown), lose(losses)) == ('WATER', 46)


def test_a_loss_at_the_same_level_still_starts_a_new_wait(scores):
    # The noted level only rises, and a try after a wait may lose with the same best fighter.
    scores['WATER'] = 90
    losses = beaten()
    top, water = member('TOP', 53), member('WATER', 41)
    assert asked((top, water), losses) == ('WATER', 46)
    grown = replace(water, level=44)
    lose(losses)
    assert losses.levels() == {'volcano': 53}
    assert asked((top, grown), losses) == ('WATER', 49)


def test_a_win_clears_the_count():
    policy = StrategicPolicy(1)
    policy.losses = losses = beaten()

    def step(badges):
        s = snap(map=MAPS['CINNABAR_ISLAND'], badges=badges, party=(member('TOP', 53),))
        policy.observed_map = s.map
        policy.step(PolicyContext(s, 0, fake_mem({})))
    step(63)
    assert waits.due(losses, 'volcano')
    step(63 | 64)
    assert losses.waits() == {}
    # A save from before the win counts from one again.
    lose(losses)
    step(63)
    assert losses.waits()['volcano']['losses'] == 1 and not waits.due(losses, 'volcano')


def test_only_a_loss_to_a_gym_leader_of_red_blue_and_yellow_counts():
    losses = Losses()
    for table, key, here in ((BOSS_TABLE, 'league_lance', 'LANCES_ROOM'),
                             (replace(BOSS_TABLE, generation=2), 'volcano', 'CINNABAR_GYM')):
        s = before((member('TOP', 53),), here=here, badges=255)
        for _ in range(3):
            league.note_loss(table, losses, key, s.map, s, power)
    assert losses.levels() == {'league': 53, 'volcano': 53}
    assert losses.waits() == {}


def test_a_member_near_the_cap_trains_to_it_and_the_next_best_takes_the_wait_after(scores):
    scores.update(WATER=80, NEXT=60, TOP=30)
    cap = ACE + oracle.MARGIN
    water, second, top = member('WATER', cap - 2), member('NEXT', 40), member('TOP', cap + 3)
    losses = beaten(cap + 3)
    assert asked((top, second, water), losses) == ('WATER', cap)
    done = replace(water, level=cap)
    assert asked((top, second, done), losses) is None
    # At the cap it cannot go on, so the next best takes the wait: a loss never sends the same team back in.
    lose(losses, cap + 3)
    assert asked((top, second, done), losses) == ('NEXT', 45)
    # Only with every able member at the cap does the team go in as it is.
    lose(losses, cap + 3)
    assert asked((top, replace(second, level=cap), done), losses) is None
    # A member the ground cannot train does not hold the team back then.
    assert asked((top, done, member('LOW', 5)), losses) is None


def test_no_wait_asks_for_more_than_level_100(scores, monkeypatch):
    monkeypatch.setattr(oracle, 'MARGIN', 60)
    scores['TOP'] = 40
    assert asked((member('TOP', 98),), beaten()) == ('TOP', 100)
    assert asked((member('TOP', 100),), beaten()) is None


def test_only_a_member_that_can_train_there_is_chosen(scores):
    # A Lv 5 catch with the right type faints on the mansion's floor, and one with no attack earns nothing.
    scores.update(LOW=95, IDLE=90, WATER=60)
    party = (member('LOW', 5), member('IDLE', 50, moves=(HARDEN, 0, 0, 0), pp=(30, 0, 0, 0)), member('WATER', 40),
             member('TOP', 53))
    losses = beaten()
    assert asked(party, losses) == ('WATER', 45)
    # When nobody is strong enough for the ground, the best fighter still trains.
    assert asked((member('LOW', 5), member('MORE', 9)), losses) == ('MORE', 14)


def test_equal_matchups_train_the_higher_level(scores):
    scores.update(LOW=60, HIGH=60)
    assert asked((member('LOW', 36), member('HIGH', 45)), beaten()) == ('HIGH', 50)


def test_the_count_the_choice_and_its_start_outlive_a_reload(scores, tmp_path):
    scores['WATER'] = 71
    store = Store(tmp_path)

    def reloaded():
        policy = StrategicPolicy(1)
        store.attach(policy, 1)
        return policy.losses
    top, water = member('TOP', 53), member('WATER', 36)
    lose(reloaded(), times=2)
    assert not waits.due(reloaded(), 'volcano')
    assert asked((top, water), lose(reloaded())) == ('WATER', 41)
    # Three levels on, moved to the front: five levels stay five, not eight.
    assert asked((replace(water, level=39), top), reloaded()) == ('WATER', 41)
    # A finished wait stays finished through a reload too.
    assert asked((replace(water, level=41), top), reloaded()) is None
    assert asked((replace(water, level=41), top), reloaded()) is None
    store.close()


def test_an_owner_restart_keeps_the_store_and_forgets_the_old_games_losses(scores, tmp_path):
    scores['WATER'] = 71
    store = Store(tmp_path)
    policy = StrategicPolicy(1)
    store.attach(policy, 1)
    policy.losses.note('rocket_boss', 32, ace=29)
    lose(policy.losses, times=3)
    assert asked((member('TOP', 53), member('WATER', 36)), policy.losses) == ('WATER', 41)
    store.restart(1, {})
    policy.reset()
    assert (policy.losses.levels(), policy.losses.aces(), policy.losses.waits()) == ({}, {}, {})
    policy.losses.note('boulder', 9)
    again = StrategicPolicy(1)
    store.attach(again, 1)
    assert again.losses.levels() == {'boulder': 9}
    store.close()


TEAM = (member('TOP', 53), member('WATER', 41))
DOWN = tuple(replace(mon, hp=0) for mon in TEAM)


def gym_step(policy, party, in_battle=2, here='CINNABAR_GYM', badges=63):
    """One decision in a leader's gym."""
    s = snap(map=MAPS[here], x=3, y=5, badges=badges, in_battle=in_battle, party=party)
    policy.observed_map = s.map
    policy.step(PolicyContext(s, 0, fake_mem({})))
    return s


def lost(policy, key='volcano'):
    return policy.losses.waits().get(key, {}).get('losses', 0)


def test_one_blackout_is_one_loss_however_many_decisions_it_lasts():
    policy = StrategicPolicy(1)
    for in_battle, party, count in ((2, TEAM, 0), (2, DOWN, 1), (2, DOWN, 1), (0, DOWN, 1), (0, TEAM, 1), (2, TEAM, 1),
                                    (2, DOWN, 2), (2, DOWN, 2)):
        gym_step(policy, party, in_battle)
        assert lost(policy) == count


def test_a_goal_that_catches_up_during_a_blackout_gets_its_loss():
    # A save restored in Misty's gym can still hold an older goal while the last member faints.
    policy = StrategicPolicy(1)
    for key in ('thunder', 'cascade', 'cascade'):
        policy.goal = SimpleNamespace(key=key, title='', targets=())
        gym_step(policy, DOWN, here='CERULEAN_GYM', badges=1)
    assert policy.losses.levels()['cascade'] == 53 and lost(policy, 'cascade') == 1


def test_a_worker_resumed_in_a_blackout_does_not_count_it_again(tmp_path):
    store = Store(tmp_path)
    for _ in range(2):
        policy = StrategicPolicy(1)
        store.attach(policy, 1)
        gym_step(policy, DOWN)
        assert lost(policy) == 1
    gym_step(policy, TEAM, 0)
    gym_step(policy, DOWN)
    assert lost(policy) == 2
    store.close()


@pytest.mark.parametrize('party', [TEAM, DOWN])
def test_a_battle_the_guard_gives_up_on_is_one_loss_through_every_hold(monkeypatch, party):
    emu, _, bundles = red(monkeypatch, MAPS['CINNABAR_GYM'])
    for _ in range(4):
        emu.snapshot = gym_step(emu.policy, party)
        Emulator._unstick(emu, 0, NEVER_ENDED)
        assert lost(emu.policy) == 1
    assert emu.supervisor.stalled and bundles
    # The battle ends in a blackout after all, which is the same loss.
    gym_step(emu.policy, DOWN)
    assert lost(emu.policy) == 1
    gym_step(emu.policy, TEAM, 0)
    gym_step(emu.policy, DOWN)
    assert lost(emu.policy) == 2


def test_the_real_moves_choose_the_lead_in_the_gym_from_the_third_loss(scores, monkeypatch):
    # The guessed moves put the other member in front of the one the wait had trained.
    scores.update({'WATER': 39, 'OTHER': 90, ('real', 'WATER'): 80, ('real', 'OTHER'): 3})
    party = (member('WATER', 41), member('OTHER', 40))
    monkeypatch.setattr(strategic, 'readiness', progression.readiness)
    monkeypatch.setattr(StrategicPolicy, '_boss_check', lambda *args: None)

    def lead(times):
        losses = lose(Losses(), 41, times)
        if times == 3:
            losses.keep_wait('volcano', {'who': waits.who(party[0]), 'level': 36})
        monkeypatch.setattr(strategic, 'Losses', lambda store=None: losses)
        monkeypatch.setattr(strategic, 'boss_training', lambda *args: None)
        return step_before(monkeypatch, party, BLAINE, 63, at=('CINNABAR_GYM', 3, 5))
    assert lead(2) == ('volcano', 1)
    assert lead(3) == ('volcano', 0)


def test_the_choice_is_dropped_when_its_member_leaves_or_can_no_longer_train(scores):
    scores.update(WATER=71, NEXT=50)
    top, water, second = member('TOP', 53), member('WATER', 36), member('NEXT', 42)
    losses = beaten()
    assert asked((top, water, second), losses) == ('WATER', 41)
    # Boxed: the next best starts a wait of its own.
    assert asked((top, second), losses) == ('NEXT', 47)
    losses = beaten()
    assert asked((top, water, second), losses) == ('WATER', 41)
    # Its last attack was replaced.
    idle = replace(water, moves=(HARDEN, 0, 0, 0), pp=(30, 0, 0, 0))
    assert asked((top, idle, second), losses) == ('NEXT', 47)
    # One that fainted or spent its PP only needs a heal, so its choice stays.
    losses = beaten()
    assert asked((top, water, second), losses) == ('WATER', 41)
    assert asked((top, replace(water, hp=0, pp=(0, 0, 0, 0)), second), losses) == ('WATER', 41)


def test_an_older_save_trains_the_levels_it_took_back(scores):
    scores.update(WATER=71, NEXT=50)
    top, water, second = member('TOP', 53), member('WATER', 39), member('NEXT', 42)
    losses = beaten()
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
    losses = beaten()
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
    losses = beaten()
    assert asked((top, water), losses) == ('WATER', 40)
    evolved = replace(water, species=BLASTOISE, level=36)
    assert waits.slot(losses, 'volcano', (evolved, top)) == 0
    assert asked((evolved, top), losses) == ('WATER', 40)
    assert waits.slot(losses, 'volcano', (top,)) is None


def lead_in_a_wait(monkeypatch, party):
    """The goal and the slot moved to the lead in one step after the loss that starts the waits."""
    monkeypatch.setattr(strategic, 'Losses', lambda store=None: beaten())
    return step_before(monkeypatch, party, BLAINE, 63)


def test_a_member_whose_only_attack_is_night_shade_trains_and_leads(scores, monkeypatch):
    # The move table gives Night Shade no power, and its damage is the user's level.
    scores['GHOST'] = 71
    top, ghost = member('TOP', 53), member('GHOST', 36, moves=(NIGHT_SHADE, 0, 0, 0), pp=(15, 0, 0, 0))
    assert asked((top, ghost), beaten()) == ('GHOST', 41)
    assert lead_in_a_wait(monkeypatch, (top, ghost)) == ('train_volcano', 1)


def test_a_reload_inside_the_gym_trains_too(scores):
    scores['WATER'] = 71
    assert asked((member('WATER', 36),), beaten(36), here='CINNABAR_GYM') == ('WATER', 41)


def test_the_member_of_the_wait_leads_the_training_and_steps_back_when_it_cannot_fight(scores, monkeypatch):
    # The fighter in front earns the experience, so the wait and the lead must name the same member.
    scores['WATER'] = 71
    top, water = member('TOP', 53), member('WATER', 36)
    assert lead_in_a_wait(monkeypatch, (top, water)) == ('train_volcano', 1)
    assert lead_in_a_wait(monkeypatch, (water, top)) == ('train_volcano', 0)
    monkeypatch.setattr(StrategicPolicy, '_boss_check', lambda *args: None)
    monkeypatch.setattr(Heal, 'offer', lambda *args: (None, None))
    assert lead_in_a_wait(monkeypatch, (replace(water, hp=0), top)) == ('train_volcano', 1)


def test_a_finished_wait_goes_in_rested(scores):
    # The member that trained comes off the grass hurt, and its rested score is what chose it.
    scores['WATER'] = 71
    losses, water = beaten(), member('WATER', 36)
    hurt = replace(water, level=41, hp=15)
    assert asked((water,), losses) == ('WATER', 41)
    # No heal ends a wait.
    assert not rest_first(before((replace(water, hp=15),)), 'volcano', losses)
    assert asked((hurt,), losses) is None
    assert rest_first(before((hurt,)), 'volcano', losses)
    assert not rest_first(before((replace(water, level=41),)), 'volcano', losses)
    # Inside the gym the team carries on.
    assert not rest_first(before((hurt,), here='CINNABAR_GYM'), 'volcano', losses)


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
