"""A loss to a boss raises the level the best fighter trains to before the next try, in both generations."""
from dataclasses import replace
from types import SimpleNamespace

from pokesim.planning import league
from pokesim.planning.losses import Losses, best_level, lead_slot
from pokesim.planning.readiness import MATCHUP, Boss, loss_bar
from pokesim.play_clock import PlayClock
from pokesim.policies import strategic
from pokesim.policies.errands import Heal
from pokesim.policies.progression import BOSS_TABLE, Goal, boss_training, power, training_goal
from pokesim.policies.strategic import StrategicPolicy
from pokesim.runtime.policy import PolicyContext
from pokesim.runtime.supervision import Supervisor
from pokesim.store import Store
from pokesim.strategy_data import MAPS
from shortcut_fakes import Recorder
from test_events import snap
from test_strategy import flags, mon

TACKLE, HARDEN = 33, 106


def step_before(monkeypatch, party, story, badges, lost=None, trained=None):
    """One overworld step toward the boss goal ``story``, as (goal key, slot moved to the lead).

    ``lost`` is the level an earlier try there lost at, and ``trained`` a training goal in place of the real one."""
    policy = StrategicPolicy(1)
    if lost is not None:
        policy.losses.note(story.key, lost)
    monkeypatch.setattr(strategic, 'story_goal', lambda *args: story)
    if trained is not None:
        monkeypatch.setattr(strategic, 'boss_training', lambda *args: trained)
    shortcuts = Recorder.on(policy)
    s = snap(map=MAPS['VIRIDIAN_CITY'], x=20, y=20, frame=1000, badges=badges, party=party)
    policy.observed_map = s.map
    policy.step(PolicyContext(s, 0, policy.mem))
    moved = [machine.first for machine in shortcuts.started if machine.kind == 'reorder_party']
    return policy.goal.key, moved[0] if moved else 0


def step_after_loss(monkeypatch, party, trained=None):
    """One step before Giovanni's gym after a loss there at Lv 48."""
    story = Goal('earth', 'Challenge Giovanni', 'Win the last badge')
    return step_before(monkeypatch, party, story, 127, 48, trained)


def test_the_fighter_the_loss_bar_measures_leads_the_training(monkeypatch):
    # A Yellow run waited for its Lv 58 fighter to reach Lv 60 while a Lv 31 member led 449,603 training frames.
    low, best, idle = mon(level=31), mon(level=48), mon(level=70, moves=(HARDEN, 0, 0, 0), pp=(30, 0, 0, 0))
    key, slot = step_after_loss(monkeypatch, party := (low, best, idle))
    assert (key, slot) == ('train_earth', 1)
    assert party[slot].level == best_level(party, power)
    # Once it leads, and with an equal beside it, the order stays.
    assert step_after_loss(monkeypatch, (best, low)) == ('train_earth', 0)
    assert step_after_loss(monkeypatch, (best, low, best)) == ('train_earth', 0)


def test_a_best_fighter_that_cannot_fight_steps_back(monkeypatch):
    # With no attack PP left it gives the lead to the best member that can fight.
    low, next_best = mon(level=31), mon(level=40)
    spent = mon(level=48, moves=(TACKLE, HARDEN, 0, 0), pp=(0, 30, 0, 0))
    monkeypatch.setattr(StrategicPolicy, '_boss_check', lambda *args: None)
    monkeypatch.setattr(Heal, 'offer', lambda *args: (None, None))
    assert step_after_loss(monkeypatch, (spent, low, next_best)) == ('train_earth', 2)
    assert step_after_loss(monkeypatch, (mon(level=48, hp=0), low, next_best)) == ('train_earth', 2)
    # With nobody able to fight the order stays.
    assert step_after_loss(monkeypatch, (spent, spent)) == ('train_earth', 0)


def test_a_best_fighter_the_ledger_would_send_to_heal_does_not_take_the_lead(monkeypatch):
    # The heal walk wants LEAD_PP attack uses on the lead, so one with a single use left would lead straight to it.
    low, last_use = mon(level=31), mon(level=48, moves=(TACKLE, 0, 0, 0), pp=(1, 0, 0, 0))
    assert step_after_loss(monkeypatch, (low, last_use, mon(level=48))) == ('train_earth', 2)
    # A legendary expedition takes the strongest with any attack left.
    assert lead_slot((low, last_use, mon(level=48)), power) == 1


def test_the_best_fighter_leads_the_training_for_a_matchup(monkeypatch):
    # A Yellow run trained for Sabrina and Koga for 18 hours with a member an errand had put in front, more than
    # five levels under its best fighter. That lead kept the battles, and the training waited on the best level.
    sabrina = Goal('marsh', 'Challenge Sabrina', 'Win the badge')
    assert step_before(monkeypatch, (mon(level=33), mon(level=41)), sabrina, 31) == ('train_marsh', 1)
    # Before Brock too, where a Lv 7 Squirtle one level from Bubble would match up sooner than a Lv 9 Pidgey.
    brock = Goal('boulder', 'Challenge Brock', 'Win the first badge')
    weak = {'hp': 23, 'max_hp': 23, 'attack': 11, 'defense': 13, 'speed': 11, 'special': 12}
    squirtle = mon(species=177, level=7, types=(21, 21), moves=(TACKLE, 39, 0, 0), pp=(35, 30, 0, 0), **weak)
    pidgey = mon(species=36, level=9, types=(0, 2), moves=(16, 28, 0, 0), pp=(35, 15, 0, 0), **weak)
    assert step_before(monkeypatch, (squirtle, pidgey), brock, 0) == ('train_boulder', 1)
    # And before the League, whose training also ends on the best level.
    league_run = Goal('league_entrance', 'Challenge the Pokémon League', 'Become the Champion')
    party = (mon(level=50), mon(level=57))
    verdict = league.training(BOSS_TABLE, snap(map=MAPS['VIRIDIAN_CITY'], badges=255, party=party), league_run.key,
                              MAPS['VIRIDIAN_CITY'], power, Losses(), lambda bit: 0).verdict
    assert verdict.reason == MATCHUP
    assert step_before(monkeypatch, party, league_run, 255) == ('train_league', 1)


def test_a_partner_errand_and_the_training_swap_the_lead_once(monkeypatch):
    # The errand starts on a story walk only and keeps its partner in front to its end. Then the training puts
    # the best fighter in front once, and an errand still under way when the training starts ends there.
    policy = StrategicPolicy(3)
    shortcuts = Recorder.on(policy)
    route = MAPS['ROUTE_1']
    policy.observed_map, policy.rng.random = route, lambda: 0.0
    monkeypatch.setattr(Heal, 'offer', lambda *args: (None, None))
    walk = Goal('silph_scope', 'Walk on', 'Walk on', ((route, 10, 30),))
    train = Goal('marsh', 'Challenge Sabrina', 'Win the badge')
    party, frame, fronts = [mon(level=41, nick='BEST', experience=60000), mon(level=30, nick='LOW', experience=20000)], 1000, []

    def play(story, steps):
        nonlocal frame
        monkeypatch.setattr(strategic, 'story_goal', lambda *args: story)
        for _ in range(steps):
            frame += 20
            s = snap(map=route, x=10, y=12, frame=frame, badges=31, party=tuple(party))
            started = len(shortcuts.started)
            policy.step(PolicyContext(s, 0, policy.mem))
            if len(shortcuts.started) > started:
                machine = shortcuts.last
                assert machine.kind == 'reorder_party'
                party[0], party[machine.first] = party[machine.first], party[0]
                fronts.append(party[0].nick)
                shortcuts.finish(clock=frame)

    policy.collection.wild = SimpleNamespace(battle_experience=lambda map_id: 5000)
    play(walk, 3)
    assert fronts == ['LOW'] and policy.detour.developing
    # The partner gains its level, so the errand is over. No new one starts for a while.
    party[0] = replace(party[0], level=31, experience=21000)
    play(walk, 5)
    assert fronts == ['LOW'] and not policy.detour.developing
    play(train, 20)
    assert policy.goal.key == 'train_marsh'
    assert fronts == ['LOW', 'BEST'] and not policy.detour.developing


def test_healing_goes_before_the_training_lead(monkeypatch):
    assert step_after_loss(monkeypatch, (mon(level=31), mon(level=48, hp=0))) == ('heal', 0)
    assert step_after_loss(monkeypatch, (mon(level=31, hp=1), mon(level=48))) == ('heal', 0)


def test_other_training_keeps_its_own_lead(monkeypatch):
    # The League's second battler is the member that needs the levels, not the best fighter.
    party = (mon(level=65), mon(species=19, level=31))
    assert league.partner(party, BOSS_TABLE.partner) == 1
    league_run = Goal('league_entrance', 'Challenge the Pokémon League', 'Become the Champion')
    assert step_before(monkeypatch, party, league_run, 255) == ('train_league_partner', 1)
    # The walk that only waits for a full bag to empty keeps its lead.
    waiting = training_goal('bag_full_thunder', 'Train', 'Train', 'ROUTE_1')
    assert step_after_loss(monkeypatch, (mon(level=31), mon(level=48)), waiting) == ('train_bag_full_thunder', 0)


def test_only_a_pokemon_with_a_damaging_move_is_a_fighter():
    power = {TACKLE: 35}.get
    party = (SimpleNamespace(level=13, moves=(HARDEN, 0)), SimpleNamespace(level=9, moves=(TACKLE,)),
             SimpleNamespace(level=30, egg=True, moves=(TACKLE,)))
    assert best_level(party, power) == 9
    assert best_level(party[:1], power) == 0


def test_a_bar_rises_two_over_the_level_that_lost_up_to_ten_over_the_ace():
    losses, falkner = Losses(), Boss('zephyr', 9, floor=12)
    assert loss_bar(falkner, losses) == 12
    losses.note('zephyr', 12)
    losses.note('zephyr', 11)
    assert loss_bar(falkner, losses) == 14
    losses.note('zephyr', 30)
    assert loss_bar(falkner, losses) == 19


def test_a_gen1_level_cap_counts_only_fighters():
    # A Lv 30 Metapod with only Harden left a Lv 12 starter's cap met: Brock's gym took the team in.
    party = (mon(level=12), mon(level=60, moves=(HARDEN, 0, 0, 0), pp=(30, 0, 0, 0)))
    s = snap(map=MAPS['ROUTE_24'], badges=1, party=party)
    assert boss_training(s, SimpleNamespace(key='cascade'), Losses()).key == 'train_cascade'


def test_a_gen1_loss_to_misty_trains_on_her_route_and_outlives_the_reload(tmp_path):
    store = Store(tmp_path)
    policy = StrategicPolicy(1)
    store.attach(policy, 1)
    party = (mon(level=24, hp=0),)
    policy.goal = SimpleNamespace(key='cascade')
    policy.note_boss_loss(snap(map=MAPS['CERULEAN_GYM'], badges=1, party=party))
    # A blackout on the way is no loss to Misty.
    policy.goal = SimpleNamespace(key='thunder')
    policy.note_boss_loss(snap(map=MAPS['ROUTE_6'], badges=3, party=party))
    reloaded = StrategicPolicy(1)
    store.attach(reloaded, 1)
    assert reloaded.losses.levels() == {'cascade': 24}
    s = snap(map=MAPS['CERULEAN_CITY'], badges=1, party=(mon(level=25),))
    goal = boss_training(s, SimpleNamespace(key='cascade'), reloaded.losses)
    assert goal.key == 'train_cascade' and 'level 26' in goal.reason
    # At the bar the matchup rule judges next, and a fighter that matches up with Starmie goes in.
    ready = mon(level=26, hp=60, max_hp=60, attack=40, defense=40, special=55)
    assert boss_training(snap(map=MAPS['CERULEAN_CITY'], badges=1, party=(ready,)),
                         SimpleNamespace(key='cascade'), reloaded.losses) is None
    store.close()


def test_a_loss_saved_while_training_for_brock_loads_under_the_new_key(tmp_path):
    # Red, Blue and Yellow trained for Brock under 'train_brock' before every gym trained under
    # 'train_' and its key. A loss to the rival on Route 22 during that walk noted the old key.
    store = Store(tmp_path)
    store.set('boss_losses', {'train_brock': 12, 'cascade': 24})
    store.set('boss_aces', {'train_brock': 9})
    policy = StrategicPolicy(1)
    store.attach(policy, 1)
    assert policy.losses.levels() == {'train_boulder': 12, 'cascade': 24}
    assert policy.losses.aces() == {'train_boulder': 9}
    # The bar the old loss raised holds under the new key: Lv 13 trains, Lv 14 goes on.
    goal = SimpleNamespace(key='train_boulder', title='Prepare for Brock')
    assert boss_training(snap(map=MAPS['ROUTE_2'], party=(mon(level=13),)), goal, policy.losses)
    assert boss_training(snap(map=MAPS['ROUTE_2'], party=(mon(level=14),)), goal, policy.losses) is None
    # A new loss on the walk raises the renamed bar, and the store then keeps only the new key.
    policy.losses.note('train_boulder', 13)
    assert store.get('boss_losses') == {'train_boulder': 13, 'cascade': 24}
    store.close()


def test_an_owner_restart_forgets_the_old_games_losses_and_saves_the_new_ones(tmp_path):
    store = Store(tmp_path)
    policy = StrategicPolicy(1)
    store.attach(policy, 1)
    policy.losses.note('rocket_boss', 32, ace=29)
    store.restart(1, {})
    policy.reset()
    assert (policy.losses.levels(), policy.losses.aces()) == ({}, {})
    policy.losses.note('boulder', 9)
    reloaded = StrategicPolicy(1)
    store.attach(reloaded, 1)
    assert reloaded.losses.levels() == {'boulder': 9}
    store.close()


def test_an_old_and_a_new_key_for_one_boss_keep_the_higher_level():
    losses = Losses()
    losses._write('boss_losses', {'train_brock': 15, 'train_boulder': 12})
    assert losses.levels() == {'train_boulder': 15}
    losses._write('boss_losses', {'train_boulder': 16, 'train_brock': 12})
    assert losses.levels() == {'train_boulder': 16}


def test_a_gen1_stall_reload_inside_a_boss_battle_counts_as_a_loss_and_the_team_trains(tmp_path):
    # A battle with Misty that only ran long reloaded with no one fainted. Without a loss noted the
    # reload went straight back into the same fight.
    from pokesim.emulator import Emulator
    from pokesim.checkpoints import CheckpointStore
    saves = CheckpointStore(tmp_path / 'saves')
    saves.write_checkpoint(b'before', {'policy_state': {}, 'run_memory': {}})
    store = Store(tmp_path)
    policy = StrategicPolicy(1)
    store.attach(policy, 1)
    policy.goal = SimpleNamespace(key='cascade')
    restored = []
    game = SimpleNamespace(store=SimpleNamespace(autosaves=saves.autosaves, state_path=saves.state_path,
                                                 checkpoint_metadata=saves.checkpoint_metadata), reloads=0, frame=0,
                           policy=policy, snapshot=snap(map=MAPS['CERULEAN_GYM'], badges=1, in_battle=2,
                                                        party=(mon(level=24, hp=30),)),
                           _restore_first_valid=lambda paths: restored.append(paths[0].name), _tick=lambda n: None,
                           _behind_barrier=lambda metadata: False, _state_bytes=lambda: b'',
                           play_clock=PlayClock(), adventure_seed=7, supervisor=Supervisor())
    Emulator._unstick(game, 0, 'battle never ended')
    assert restored and policy.losses.levels() == {'cascade': 24}
    # The reload builds a new policy from the store, and its next goal trains before Misty.
    reloaded = StrategicPolicy(1)
    store.attach(reloaded, 1)
    s = snap(map=MAPS['CERULEAN_CITY'], badges=1, party=(mon(level=24),))
    assert boss_training(s, SimpleNamespace(key='cascade'), reloaded.losses).key == 'train_cascade'
    # A stall in a battle with a trainer outside the gym is no loss.
    other = StrategicPolicy(1)
    other.goal = SimpleNamespace(key='cascade')
    game.policy, game.snapshot = other, snap(map=MAPS['ROUTE_24'], badges=1, in_battle=2, party=(mon(level=24),))
    Emulator._unstick(game, 0, 'battle never ended')
    assert other.losses.levels() == {}
    store.close()


def test_a_gen1_stall_reload_in_a_rival_battle_counts_against_the_goal_under_way(tmp_path):
    # The rival fights on the S.S. Anne, no gym, so the trainer, not the room, names the boss.
    from pokesim.emulator import Emulator
    from pokesim.checkpoints import CheckpointStore
    saves = CheckpointStore(tmp_path / 'saves')
    saves.write_checkpoint(b'before', {'policy_state': {}, 'run_memory': {}})
    policy = StrategicPolicy(1)
    goal = SimpleNamespace(key='cut', title='Visit the ship’s captain')
    policy.goal = goal
    rival = snap(map=MAPS['SS_ANNE_2F'], badges=3, in_battle=2, opponent=200 + 42, enemy_level=20,
                 party=(mon(level=18, hp=30),))
    game = SimpleNamespace(store=SimpleNamespace(autosaves=saves.autosaves, state_path=saves.state_path,
                                                 checkpoint_metadata=saves.checkpoint_metadata), reloads=0, frame=0,
                           policy=policy, snapshot=rival, _restore_first_valid=lambda paths: None, _tick=lambda n: None,
                           _behind_barrier=lambda metadata: False, _state_bytes=lambda: b'',
                           play_clock=PlayClock(), adventure_seed=7, supervisor=Supervisor())
    Emulator._unstick(game, 0, 'battle never ended')
    assert policy.losses.levels() == {'cut': 18} and policy.losses.aces() == {'cut': 20}
    # The next goal trains on the route before Lt. Surge, the next gym, until the best fighter is Lv 20.
    s = snap(map=MAPS['VERMILION_CITY'], badges=3, party=(mon(level=19),))
    training = boss_training(s, goal, policy.losses)
    assert training.key == 'train_cut' and 'level 20' in training.reason
    assert MAPS['ROUTE_11'] in {target[0] for target in training.targets}
    assert boss_training(snap(map=MAPS['VERMILION_CITY'], badges=3, party=(mon(level=20),)), goal, policy.losses) is None
    # A stall against a Youngster on the way is no loss.
    other = StrategicPolicy(1)
    other.goal = goal
    game.policy, game.snapshot = other, snap(map=MAPS['ROUTE_6'], badges=3, in_battle=2, opponent=200 + 1,
                                             enemy_level=20, party=(mon(level=18, hp=30),))
    Emulator._unstick(game, 0, 'battle never ended')
    assert other.losses.levels() == {}


def test_a_gen1_story_loss_also_trains_where_the_last_boss_won_trained():
    # A Red run lost to Giovanni in the Rocket Hideout with four badges. Koga's Route 15, the next
    # boss's ground, lies past the Snorlax the Poké Flute wakes, and the flute needs the Silph Scope
    # Giovanni holds. The walk found no route there, stood down four times and the stall watch fired.
    losses = Losses()
    losses.note('rocket_boss', 32)
    goal = SimpleNamespace(key='rocket_boss', title='Defeat Giovanni in the Rocket Hideout')
    s = snap(map=MAPS['ROCKET_HIDEOUT_B4F'], badges=15, party=(mon(level=30),))
    training = boss_training(s, goal, losses)
    assert training.key == 'train_rocket_boss' and 'level 34' in training.reason
    # Erika's Route 7 is in reach, so the walk takes it while Route 15 is closed.
    assert {target[0] for target in training.targets} == {MAPS['ROUTE_15'], MAPS['ROUTE_7']}
    # With no boss won yet, only the next boss's ground is left.
    s = snap(map=MAPS['VIRIDIAN_CITY'], badges=0, party=(mon(level=6),))
    losses.note('parcel', 6)
    training = boss_training(s, SimpleNamespace(key='parcel', title='Collect Oak’s parcel'), losses)
    assert {target[0] for target in training.targets} == {MAPS['ROUTE_2'], MAPS['VIRIDIAN_FOREST']}


def test_a_gen1_story_loss_holds_on_the_steps_back_to_its_boss():
    # A Red run lost to Giovanni and blacked out. The ride back down the Rocket Hideout lift is a story
    # step of its own, and with no loss of its own it rode down, found the training on B4F, rode up and
    # down again for 51,206 frames of a gate rung.
    losses = Losses()
    losses.note('rocket_boss', 32)
    ride = SimpleNamespace(key='hideout_elevator', title='Take the lift to Giovanni’s floor')
    s = snap(map=MAPS['ROCKET_HIDEOUT_ELEVATOR'], badges=15, party=(mon(level=30),), event_flags=flags())
    training = boss_training(s, ride, losses)
    assert training.key == 'train_rocket_boss' and 'level 34' in training.reason
    # Once Giovanni is beaten the loss is behind the run, so the ride back for the Silph Scope trains for nothing.
    s = replace(s, event_flags=flags('EVENT_BEAT_ROCKET_HIDEOUT_GIOVANNI'))
    assert boss_training(s, ride, losses) is None


def test_a_gen1_loss_to_the_rival_in_oaks_lab_is_no_loss():
    # The game lets the player lose the first rival fight and the story carries on, so the parcel
    # goal does not wait on a win the game never asks for.
    policy = StrategicPolicy(1)
    policy.goal = SimpleNamespace(key='parcel', title='Collect Oak’s parcel')
    policy.note_boss_loss(snap(map=MAPS['OAKS_LAB'], badges=0, in_battle=2, opponent=200 + 25, enemy_level=5,
                               party=(mon(level=5, hp=0),)))
    assert policy.losses.levels() == {}
    s = snap(map=MAPS['VIRIDIAN_CITY'], badges=0, party=(mon(level=5),))
    assert boss_training(s, policy.goal, policy.losses) is None


def test_a_gen1_loss_right_after_a_reload_into_the_battle_counts_by_the_room():
    # A reload into the battle leaves no boss goal yet, so the gym names the boss.
    policy = StrategicPolicy(1)
    policy.goal = None
    policy.note_boss_loss(snap(map=MAPS['CERULEAN_GYM'], badges=1, party=(mon(level=25, hp=0),)))
    policy.note_boss_loss(snap(map=MAPS['ROUTE_24'], badges=1, party=(mon(level=30, hp=0),)))
    assert policy.losses.levels() == {'cascade': 25}


def test_the_gen1_league_rooms_share_one_bar_and_never_turn_back():
    losses = Losses()
    policy = StrategicPolicy(1)
    policy.losses = losses
    policy.goal = SimpleNamespace(key='league_agatha')
    policy.note_boss_loss(snap(map=MAPS['LANCES_ROOM'], badges=255, party=(mon(level=58, hp=0),)))
    assert losses.levels() == {'league': 58}
    lobby = snap(map=MAPS['INDIGO_PLATEAU_LOBBY'], badges=255, party=(mon(level=59),))
    assert boss_training(lobby, SimpleNamespace(key='league_lorelei'), losses).key == 'train_league'
    room = snap(map=MAPS['BRUNOS_ROOM'], badges=255, party=(mon(level=59),))
    assert boss_training(room, SimpleNamespace(key='league_bruno'), losses) is None
