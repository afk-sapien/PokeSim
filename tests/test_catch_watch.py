"""A wild catch target that leaves a Red, Blue or Yellow battle uncaught when the bag held balls at its start
logs one line: how the battle ended, the hunt that met it, the balls thrown and the balls left by class, and
nothing that names the target. A target the PC refuses, a hunt's or not, logs one line with the class of the
refusal, the hunt, the species and the roll."""
import logging
from dataclasses import replace

from pokesim import pcvalue
from pokesim.policies.battle import W_ENEMY_MON, Decision, choose_battle
from pokesim.policies.catch_watch import TALLY_CHECK, CatchWatch, gen1_name, hunt_label, hunt_name
from pokesim.policies.collection import Collection
from pokesim.planning.stance import HUNT
from pokesim.strategy_data import ITEMS, SPECIES
from test_collection import sid
from test_events import snap
from test_gen1_long_odds import HELPER, LEAD, chipper, decide, meeting
from test_level100_priority import individual, postgame
from test_strategy import mon

FISH = {'method': 'fish', 'species': 0x99, 'key': 'fish-key'}
BAG = ((ITEMS['POKE_BALL'], 5), (ITEMS['ULTRA_BALL'], 2), (ITEMS['POTION'], 3))


def test_a_decision_from_a_catch_rule_says_so():
    # A collection target's long shot, and a useful capture thrown at as it stands.
    state, enemy = meeting(114, (LEAD, HELPER))
    assert decide(state, enemy).catch
    useful, enemy = meeting(114, (chipper(20),), ball='GREAT_BALL')
    assert choose_battle(useful, useful.party[0], enemy, 0, kind=HUNT).catch
    # The same foe in a trainer battle is fought, and that decision is no catch.
    trainer = replace(state, in_battle=2)
    assert not choose_battle(trainer, trainer.party[0], enemy, 0, collect_missing=True).catch


def memory(foe_hp):
    mem = bytearray(65536)
    mem[W_ENEMY_MON + 1:W_ENEMY_MON + 3] = foe_hp.to_bytes(2, 'big')
    return mem


def battle(watch, *decisions, hunt='fish hunt', items=BAG):
    state = snap(party=(mon(),), in_battle=1, items=items, box_counts=(3,))
    for kind in decisions:
        watch.decided(state, Decision(kind, catch=kind != 'run'), hunt)
        watch.observe(state, memory(30))
    return state


def end(watch, foe_hp=30, party=None, boxed=3, items=BAG):
    # The battle's last step reads the foe's HP, and the line comes at the first step out of it.
    watch.observe(snap(party=(mon(),), in_battle=1, items=BAG, box_counts=(3,)), memory(foe_hp))
    return watch.observe(snap(party=party or (mon(),), items=items, box_counts=(boxed,)), memory(30))


def test_a_target_that_faints_flees_or_is_run_from_logs_one_line(caplog):
    watch = CatchWatch()
    battle(watch, 'fight')
    with caplog.at_level(logging.INFO, 'pokesim.policies.catch_watch'):
        line = end(watch, foe_hp=0)
    assert line == ('A wild catch target left the battle uncaught: fainted, fish hunt, 0 balls thrown, '
                    'balls left poke 5, great 0, ultra 2, master 0')
    assert [record.getMessage() for record in caplog.records] == [line]
    # One line a battle: the next step out of battle logs nothing.
    assert end(watch, foe_hp=0) is None
    battle(watch, 'item', 'run')
    assert end(watch, items=((ITEMS['POKE_BALL'], 4), (ITEMS['ULTRA_BALL'], 2))).startswith(
        'A wild catch target left the battle uncaught: ran, fish hunt, 1 balls thrown')
    battle(watch, 'item', 'item')
    assert ': fled, ' in end(watch)
    # Nothing in it names the target.
    assert SPECIES[0x99]['name'].lower() not in line.lower()


def test_a_battle_that_empties_the_bag_logs_the_line_and_a_bag_empty_from_the_start_does_not():
    potions = BAG[2:]
    watch = CatchWatch()
    battle(watch, 'item', 'run')
    assert end(watch, items=potions) == (
        'A wild catch target left the battle uncaught: ran, fish hunt, 7 balls thrown, '
        'balls left poke 0, great 0, ultra 0, master 0')
    battle(watch, 'fight', 'run', items=potions)
    assert end(watch, items=potions) is None


def test_the_battle_wants_the_foe_while_its_latest_decision_is_a_catch():
    """The battle backstop's run stage reads this (policies/still.py, gen2/policy/still.py)."""
    watch = CatchWatch()
    state = battle(watch, 'item')
    assert watch.wanted
    # A catch rule's own run, or a decision from no catch rule, such as one past the ball limit, gives it up.
    watch.decided(state, Decision('run', catch=True), 'fish hunt')
    assert not watch.wanted
    watch.decided(state, Decision('item', catch=True), 'fish hunt')
    watch.decided(state, Decision('fight'), 'fish hunt')
    assert not watch.wanted
    # The step out of the battle and a load clear it.
    watch.decided(state, Decision('item', catch=True), 'fish hunt')
    end(watch)
    assert not watch.wanted
    battle(watch, 'item')
    watch.reset()
    assert not watch.wanted


def test_a_target_the_ball_limit_gave_up_logs_limit_and_not_fainted(caplog, monkeypatch):
    # A kept capture every move knocks out gets a ball as it stands, but only 5. After the fifth the battle
    # fights on, and a Red replay logged that knockout as fainted, the class of a target knocked out by mistake.
    from pokesim.policies.battle import W_BATTLE_MON
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.screen import Screen
    from shortcut_fakes import Recorder
    from test_collection import state as owned_state
    from test_disabled_moves import battler
    from test_strategy import menu
    from test_wanted_wild_foe import OWNED, PIDGEY, STRONG_TACKLE as strong
    memory = menu({14: '          FIGHT PKMN', 16: '          ITEM  RUN'}, (9, 14))
    battler(memory, W_BATTLE_MON, strong)
    battler(memory, W_ENEMY_MON, PIDGEY)
    wild = owned_state(in_battle=1, owned=OWNED, party=(strong,), items=BAG, enemy_species=PIDGEY.species,
                       enemy_level=PIDGEY.level)
    policy = StrategicPolicy(1)
    Recorder.on(policy)
    monkeypatch.setattr(policy, '_keeps', lambda *args: lambda: True)
    policy.battle_key = (PIDGEY.species, PIDGEY.level, PIDGEY.max_hp)
    policy.catch_attempts = 4
    policy._dispatch(wild, Screen(memory), 'battle', memory)
    assert (policy.intent.kind, policy.intent.catch) == ('item', True)
    policy.intent, policy.catch_attempts = None, 5
    policy._dispatch(wild, Screen(memory), 'battle', memory)
    assert not policy.intent.catch
    memory[W_ENEMY_MON + 1:W_ENEMY_MON + 3] = bytes(2)
    with caplog.at_level(logging.INFO, 'pokesim.policies.catch_watch'):
        line = policy.catch_watch.observe(replace(wild, in_battle=0, items=BAG[1:]), memory)
    assert line == ('A wild catch target left the battle uncaught: limit, no hunt, 5 balls thrown, '
                    'balls left poke 0, great 0, ultra 2, master 0')
    # A battle that leaves the catch rule for any other reason keeps its end class.
    battle(watch := CatchWatch(), 'item', 'fight')
    assert ': fainted, ' in end(watch, foe_hp=0)


def test_a_catch_the_catch_rule_would_leave_anyway_is_no_limit(monkeypatch):
    # After the fifth ball the foe's next hit would knock out the catcher, so with no ball thrown the catch
    # rule would run too (the throw band's safety run). The ball limit gave nothing up.
    from pokesim.policies.battle import W_BATTLE_MON
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.screen import Screen
    from shortcut_fakes import Recorder
    from test_collection import state as owned_state
    from test_disabled_moves import battler
    from test_strategy import menu
    from test_wanted_wild_foe import HURT, OWNED
    strong = mon(level=50, hp=150, max_hp=150, attack=250, special=250, speed=120)
    memory = menu({14: '          FIGHT PKMN', 16: '          ITEM  RUN'}, (9, 14))
    battler(memory, W_ENEMY_MON, HURT)
    policy = StrategicPolicy(1)
    Recorder.on(policy)
    monkeypatch.setattr(policy, '_keeps', lambda *args: lambda: True)
    policy.battle_key = (HURT.species, HURT.level, HURT.max_hp)
    decisions = []
    for catcher, attempts in ((strong, 4), (replace(strong, hp=5), 5)):
        battler(memory, W_BATTLE_MON, catcher)
        wild = owned_state(in_battle=1, owned=OWNED, party=(catcher,), items=BAG, enemy_species=HURT.species,
                           enemy_level=HURT.level)
        policy.intent, policy.catch_attempts = None, attempts
        policy._dispatch(wild, Screen(memory), 'battle', memory)
        decisions.append((policy.intent.kind, policy.intent.catch))
    assert decisions[0] == ('item', True) and not decisions[1][1]
    assert not policy.catch_watch.battle['limit']


def test_a_catch_a_wipe_or_a_battle_with_no_catch_rule_logs_nothing():
    watch = CatchWatch()
    battle(watch, 'item')
    assert end(watch, boxed=4) is None
    # The last ball in the bag can be the one that caught it.
    battle(watch, 'item')
    assert end(watch, boxed=4, items=BAG[2:]) is None
    battle(watch, 'fight')
    watch.observe(snap(party=(mon(hp=0),), in_battle=1, items=BAG, box_counts=(3,)), memory(30))
    assert end(watch) is None
    # A battle whose decisions never came from a catch rule.
    state = snap(party=(mon(),), in_battle=1, items=BAG, box_counts=(3,))
    watch.decided(state, Decision('fight'), 'no hunt')
    assert end(watch, foe_hp=0) is None
    # A load drops the battle being watched.
    battle(watch, 'fight')
    watch.reset()
    assert end(watch, foe_hp=0) is None


def test_the_hunt_is_named_by_its_method_and_kind_only_when_it_hunts_the_foe():
    assert hunt_label(FISH, 0x99) == 'fish hunt'
    assert hunt_label({**FISH, 'comeback': True, 'dv_hunt': True}, 0x99) == 'fish comeback DV hunt'
    assert hunt_label(FISH, 0x24) == hunt_label(None, 0x99) == 'no hunt'


def test_a_target_the_pc_refuses_logs_the_class_of_the_refusal_its_species_and_roll_once_a_battle(caplog):
    watch = CatchWatch()
    wild = snap(party=(mon(),), in_battle=1, items=BAG, box_counts=(3,), enemy_species=sid(16))
    pidgey = SPECIES[sid(16)]['name']
    with caplog.at_level(logging.INFO, 'pokesim.policies.catch_watch'):
        line = watch.decided(wild, Decision('fight'), 'fish hunt', pcvalue.PUSHES_OUT, roll=0.01234)
        watch.observe(wild, memory(30))
        # Each later decision of the battle refuses it again and logs nothing.
        assert watch.decided(wild, Decision('run'), 'fish hunt', pcvalue.PUSHES_OUT, roll=0.01234) is None
        # The battle ends with no catch decision, so no uncaught line follows.
        assert end(watch) is None
    # The roll is the met copy's DV rarity (pcvalue.Worth.rarity), to three figures.
    assert line == f'A wild hunt target was refused: rarer copy, fish hunt, {pidgey}, roll 0.0123'
    assert [record.getMessage() for record in caplog.records] == [line]
    for reason, name in ((pcvalue.SPARE, 'spare'), (pcvalue.UPGRADE_ONLY, 'reserve'),
                         ('Not rare enough', 'other'), (pcvalue.STORY_FIRST, 'other')):
        assert watch.decided(wild, Decision('fight'), 'fish DV hunt', reason, roll=0.5) == (
            f'A wild hunt target was refused: {name}, fish DV hunt, {pidgey}, roll 0.5')
        end(watch)
    # A copy whose rarity cannot be told says so.
    assert watch.decided(wild, Decision('fight'), 'fish hunt', pcvalue.SPARE) == (
        f'A wild hunt target was refused: spare, fish hunt, {pidgey}, roll unknown')
    end(watch)
    # A target no hunt is for, a returned legendary or a DV hunt's other species on its map, is counted (the
    # next test), unless it is shiny or a catch rule wants it (CatchWatch.wanted): those log the same line.
    assert watch.decided(wild, Decision('fight'), 'no hunt', pcvalue.SPARE, roll=0.25) is None
    end(watch)
    assert watch.decided(replace(wild, enemy_shiny=True), Decision('fight'), 'no hunt', pcvalue.SPARE, roll=0.25) == (
        f'A wild hunt target was refused: spare, no hunt, {pidgey}, roll 0.25')
    end(watch)
    assert watch.decided(wild, Decision('item', catch=True), 'no hunt', pcvalue.SPARE, roll=0.25) == (
        f'A wild hunt target was refused: spare, no hunt, {pidgey}, roll 0.25')
    end(watch)
    # A kept target and a trainer's copy log nothing.
    assert watch.decided(wild, Decision('item', catch=True), 'fish hunt', None) is None
    end(watch, boxed=4)
    assert watch.decided(replace(wild, in_battle=2), Decision('fight'), 'fish hunt', pcvalue.SPARE) is None


def test_refusals_of_foes_no_hunt_is_for_are_one_line_each_once_the_hunt_ends(caplog):
    # A DV hunt's other species on its map logged one refused line a battle. They are counted by species and
    # reason while the hunt runs, and each count is one line once it ends or stands down.
    running = ['fish DV hunt for Rattata']
    watch = CatchWatch(hunt=lambda: running[0])
    pidgey, spearow = SPECIES[sid(16)]['name'], SPECIES[sid(21)]['name']

    def meet(species, reason, roll=None):
        wild = snap(party=(mon(),), in_battle=1, items=BAG, box_counts=(3,), enemy_species=sid(species))
        line = watch.decided(wild, Decision('fight'), 'no hunt', reason, roll=roll)
        end(watch)
        return line

    def step(frame):
        watch.observe(snap(party=(mon(),), items=BAG, box_counts=(3,), frame=frame), memory(30))

    with caplog.at_level(logging.INFO, 'pokesim.policies.catch_watch'):
        assert {meet(16, pcvalue.SPARE, 0.5), meet(16, pcvalue.SPARE, 0.01234), meet(16, pcvalue.SPARE, 0.25),
                meet(16, pcvalue.PUSHES_OUT, 0.03), meet(21, pcvalue.SPARE)} == {None}
        # While the hunt runs nothing is written, however long it runs.
        step(10 * TALLY_CHECK)
        assert not caplog.records
        running[0] = None
        step(11 * TALLY_CHECK)
    assert [record.getMessage() for record in caplog.records] == [
        f'Wild foes were refused over a hunt: spare, fish DV hunt for Rattata, {pidgey}, count 3, rolls 0.0123 to 0.5',
        f'Wild foes were refused over a hunt: rarer copy, fish DV hunt for Rattata, {pidgey}, count 1, '
        'rolls 0.03 to 0.03',
        f'Wild foes were refused over a hunt: spare, fish DV hunt for Rattata, {spearow}, count 1, rolls unknown']
    caplog.clear()
    # A count starts again with the next hunt, and a refusal that meets a new hunt writes the old one's first.
    with caplog.at_level(logging.INFO, 'pokesim.policies.catch_watch'):
        meet(16, pcvalue.SPARE, 0.5)
        running[0] = 'surf DV hunt for Tentacool'
        meet(16, pcvalue.SPARE, 0.75)
        assert [record.getMessage() for record in caplog.records] == [
            f'Wild foes were refused over a hunt: spare, no hunt, {pidgey}, count 1, rolls 0.5 to 0.5']
        # A load keeps the count: the hunt it belongs to has not ended.
        watch.reset()
        running[0] = None
        step(12 * TALLY_CHECK + 1)
    assert caplog.records[-1].getMessage() == (
        f'Wild foes were refused over a hunt: spare, surf DV hunt for Tentacool, {pidgey}, count 1, rolls 0.75 to 0.75')


def test_the_running_hunt_is_named_by_its_label_and_species():
    assert hunt_name(None, gen1_name) is None
    assert hunt_name(FISH, gen1_name) == f'fish hunt for {SPECIES[0x99]["name"]}'
    # A shiny session names no species: any shiny on its map is its target.
    assert hunt_name({'method': 'grass', 'shiny': True, 'species': None}, gen1_name) == 'grass shiny hunt'


def test_a_park_hunt_target_the_pc_refuses_logs_the_class_of_the_refusal(caplog, monkeypatch):
    # The park battle's menu left the battle before the only refusal line, so its hunts logged none.
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.screen import Screen
    from test_capture_diversity import collection
    from test_strategy import menu
    monkeypatch.setattr(pcvalue, 'verdict', lambda *args, **kwargs: pcvalue.Worth(False, pcvalue.SPARE, 0.25))
    policy = StrategicPolicy(7)
    state = collection(enemy_species=sid(67), enemy_level=41)
    policy.collection.project = {'species': sid(67), 'method': 'safari', 'repeat': True, 'map': state.map,
                                 'key': 'safari-key'}
    memory = menu({12: 'BALL', 14: 'ROCK'}, (1, 12), top=(1, 12))
    with caplog.at_level(logging.INFO, 'pokesim.policies.catch_watch'):
        policy._dispatch(state, Screen(memory), 'safari', memory)
        policy._dispatch(state, Screen(memory), 'safari', memory)
    assert [record.getMessage() for record in caplog.records] == [
        f'A wild hunt target was refused: spare, safari hunt, {SPECIES[sid(67)]["name"]}, roll 0.25']


def test_a_catch_of_a_target_the_keep_test_took_is_one_receipt():
    watch = CatchWatch()
    wild = snap(party=(mon(),), in_battle=1, items=BAG, box_counts=(3,), enemy_species=0x99)
    caught = replace(wild, box_counts=(4,))
    watch.target_kept(wild)
    assert watch.receipt(wild) is None
    # The catch's copy shows while the battle is still on, before the PC can release an older one.
    assert watch.receipt(caught) == 0x99
    # One receipt a catch: the next read and the step out of battle give none.
    assert watch.receipt(caught) is None
    assert watch.receipt(replace(caught, in_battle=0)) is None
    # A copy that shows first at the step out of the battle is the catch's too.
    watch.target_kept(wild)
    assert watch.receipt(replace(caught, in_battle=0)) == 0x99
    # A battle that ends with no catch gives none, and neither does the next battle's read.
    watch.target_kept(wild)
    assert watch.receipt(replace(wild, in_battle=0)) is None
    assert watch.receipt(caught) is None
    # A catch the keep test never took, a load and a trainer's copy give none.
    assert CatchWatch().receipt(caught) is None
    watch.target_kept(wild)
    watch.reset()
    assert watch.receipt(caught) is None
    watch.target_kept(replace(wild, in_battle=2))
    assert watch.receipt(replace(caught, in_battle=2)) is None


def test_a_park_hunt_target_the_keep_test_takes_gives_a_receipt_on_its_catch(monkeypatch):
    from pokesim.policies.strategic import StrategicPolicy
    from pokesim.screen import Screen
    from test_capture_diversity import collection
    from test_strategy import menu
    monkeypatch.setattr(pcvalue, 'verdict', lambda *args, **kwargs: pcvalue.Worth(True, 'Better copy'))
    policy = StrategicPolicy(7)
    state = collection(enemy_species=sid(67), enemy_level=41)
    policy.collection.project = {'species': sid(67), 'method': 'safari', 'repeat': True, 'map': state.map,
                                 'key': 'safari-key'}
    memory = menu({12: 'BALL', 14: 'ROCK'}, (1, 12), top=(1, 12))
    policy._dispatch(state, Screen(memory), 'safari', memory)
    assert policy.catch_watch.receipt(replace(state, party=state.party * 2)) == sid(67)


def test_a_hunt_that_refuses_its_target_gives_the_refusal():
    c = Collection()
    c.project = {'species': sid(13), 'method': 'grass', 'repeat': True, 'map': 51}
    s = postgame(party=(individual(100, 1), individual(5, 2, 13)), in_battle=1)
    assert c.repeat_target(sid(13), 51, s, (0, 0, 0, 0, 0)) is None
    assert c.refusal == pcvalue.SPARE
    assert c.repeat_target(sid(13), 51, s, (15, 15, 15, 15, 15)) == sid(13)
    assert c.refusal is None
    # A foe the hunt is not for has no refusal.
    c.repeat_target(sid(13), 51, s, (0, 0, 0, 0, 0))
    c.repeat_target(sid(16), 51, s, (0, 0, 0, 0, 0))
    assert c.refusal is None
