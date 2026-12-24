"""Report rows in the replay audit: one goal key can cover many hunts, so each hunt kind and target gets its own row."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim.randomized import ENV
from pokesim.replay.rung import _goal_events, describe, randomize, row
from pokesim.replay.audit import ALL_TARGETS, load, report


def test_gold_silver_and_crystal_hunts_split_by_kind_and_target():
    assert row('collection_hunt', 'Search for a stronger Girafarig in Route 43') == \
        ('collection_hunt quality Girafarig', 'Search for a stronger Girafarig')
    assert row('collection_hunt', 'Search for a stronger Larvitar in Silver Cave Room 1') == \
        ('collection_hunt quality Larvitar', 'Search for a stronger Larvitar')
    assert row('collection_fish', 'Search for Remoraid in Route 44') == \
        ('collection_fish completion Remoraid', 'Search for Remoraid')
    assert row('collection_hunt', "Search for Farfetch'd holding Stick in Route 38") == \
        ("collection_hunt item Farfetch'd", "Search for Farfetch'd holding Stick")


def test_every_shiny_session_shares_one_row_of_its_own():
    first = row('collection_hunt', 'Search for a shiny in Route 38')
    assert first == row('collection_hunt', 'Search for a shiny in Silver Cave Outside')
    assert first == ('collection_hunt shiny', 'Search for a shiny')


def test_red_blue_and_yellow_hunts_read_the_title_and_reason():
    goal = SimpleNamespace(key='collect_hunt', title='Find Pikachu',
                           reason='Search Viridian Forest for more chances to find high DV partners')
    assert row(goal.key, describe(goal)) == \
        ('collect_hunt quality Pikachu', 'Find Pikachu for more chances to find high DV partners')
    missing = SimpleNamespace(key='collect_hunt', title='Find Abra', reason='Search Route 24 for a missing Pokédex entry')
    assert row(missing.key, describe(missing))[0] == 'collect_hunt completion Abra'
    trade = SimpleNamespace(key='collect_hunt', title='Find Abra', reason='Search Route 24 for a partner an in-game trade needs')
    assert row(trade.key, describe(trade))[0] == 'collect_hunt partner Abra'


def test_training_splits_by_trainee_and_other_goals_keep_their_key():
    assert row('collection_train', 'Train Charmander toward level 10 in the lead') == \
        ('collection_train Charmander', 'Train Charmander')
    assert row('collect_train', 'Train SPARKY to level 40')[0] == 'collect_train SPARKY'
    assert row('collection_train', 'Wait for the training map to finish loading')[0] == 'collection_train'
    assert row('heal', 'Restore the team at a Pokémon Center') == ('heal', 'Restore the team at a Pokémon Center')
    assert describe(None) == ''


def _write(folder, name, **data):
    base = {'game': 'silver', 'frames': 1000, 'errors': 0, 'recoveries': 0, 'stand_downs': [], 'wasted': {}}
    (folder / name).write_text(json.dumps(base | data), encoding='utf-8')


def test_older_run_files_keep_each_hunt_goal_in_one_marked_row(tmp_path):
    _write(tmp_path, 'old.json', frames_by_goal={'collection_hunt': 600, 'heal': 400},
           titles={'collection_hunt': 'Search for a stronger Girafarig in Route 43', 'heal': 'Heal'},
           wasted={'collection_hunt': 100}, stand_downs=[{'key': 'hunt:1', 'goal': 'collection_hunt', 'frame': 9}])
    game = load(tmp_path)['silver']
    assert game['goals'] == {'collection_hunt (all)': 600, 'heal': 400}
    assert game['titles'] == {'collection_hunt (all)': ALL_TARGETS, 'heal': 'Heal'}
    assert game['wasted']['collection_hunt (all)'] == 100 and game['stalls']['collection_hunt (all)'] == 1


def test_report_prints_one_row_per_hunt(tmp_path, capsys):
    before, after = tmp_path / 'before', tmp_path / 'after'
    before.mkdir()
    after.mkdir()
    _write(before, 'old.json', frames_by_goal={'collection_hunt': 1000}, titles={'collection_hunt': 'Search for a shiny in Route 38'})
    _write(after, 'new.json', rows=True, titles={'collection_hunt quality Larvitar': 'Search for a stronger Larvitar',
                                                 'collection_hunt shiny': 'Search for a shiny'},
           frames_by_goal={'collection_hunt quality Larvitar': 700, 'collection_hunt shiny': 300})
    report(SimpleNamespace(before=before, after=after))
    out = capsys.readouterr().out
    assert '| collection_hunt quality Larvitar Search for a stronger Larvitar | 0.0 | 70.0 |' in out
    assert '| collection_hunt shiny Search for a shiny | 0.0 | 30.0 |' in out
    assert f'| collection_hunt (all) {ALL_TARGETS} | 100.0 | 0.0 |' in out


def test_report_counts_the_battle_stance_runs_per_row(tmp_path, capsys):
    before, after = tmp_path / 'before', tmp_path / 'after'
    before.mkdir()
    after.mkdir()
    _write(before, 'old.json', rows=True, frames_by_goal={'tower_travel': 1000}, titles={}, wasted={'tower_travel': 50})
    _write(after, 'new.json', rows=True, frames_by_goal={'tower_travel': 1000}, titles={}, wasted={'tower_travel': 20},
           flees={'tower_travel': {'attempts': 7, 'failures': 2}})
    report(SimpleNamespace(before=before, after=after))
    assert '| tower_travel | 7 | 2 | 5.0 | 2.0 |' in capsys.readouterr().out


def test_report_names_the_share_codes_each_side_played(tmp_path, capsys):
    before, after = tmp_path / 'before', tmp_path / 'after'
    before.mkdir()
    after.mkdir()
    _write(before, 'old.json', rows=True, frames_by_goal={'heal': 1000}, titles={})
    _write(after, 'new.json', rows=True, frames_by_goal={'heal': 1000}, titles={}, randomizer='PSR1-SILVER-WS-7')
    report(SimpleNamespace(before=before, after=after))
    out = capsys.readouterr().out
    assert '0 recoveries, randomizer off' in out and '0 recoveries, randomizer PSR1-SILVER-WS-7' in out


def _mon(species, trainer_id=1, dvs=(1, 2, 3, 4)):
    return SimpleNamespace(species=species, trainer_id=trainer_id, dvs=dvs, level=20, experience=8000)


def _snapshot(party, stored):
    return SimpleNamespace(owned=frozenset(), items=(), badges=0, party=party, stored=stored)


def test_a_pc_swap_that_brings_the_trainee_into_the_party_is_progress_for_its_preparation():
    venusaur, mankey = _mon('Venusaur'), _mon('Mankey', dvs=(9, 9, 9, 9))
    before, after = _snapshot([venusaur], [mankey]), _snapshot([mankey], [venusaur])
    assert [event.kind for event in _goal_events('collection_train_pc', before, after)] == ['trainee']
    # The same swap means nothing to other goals, and a party that only reorders gains nothing.
    assert _goal_events('collection_hunt', before, after) == []
    assert _goal_events('collection_train_pc', before, _snapshot([venusaur], [mankey])) == []
    # A full box can cut the goal short after the deposit, and that half of the swap counts too.
    golem = _mon('Golem')
    full, deposited = _snapshot([golem, venusaur], [mankey]), _snapshot([golem], [mankey, venusaur])
    assert [event.kind for event in _goal_events('collection_train_pc', full, deposited)] == ['trainee']


def test_experience_moves_and_heals_compare_each_party_pokemon_with_itself():
    """The experience, taught move and heal reads paired party slots. A lead swap put each Pokémon against
    another, so the trainee's gain went unread, and two of one species in swapped slots read one's experience,
    moves or HP as the other's gain. Each Pokémon is compared with itself, as the level event does."""
    def mon(dvs, **extra):
        row = _mon('Mankey', dvs=dvs)
        vars(row).update({'moves': (10,), 'hp': 10, 'status': 0, 'pp': (5,), **extra})
        return row
    lead, trainee = _mon('Golem'), mon((9, 9, 9, 9))
    trained = mon((9, 9, 9, 9), experience=9000)
    found = _goal_events('collection_train', _snapshot([lead, trainee], []), _snapshot([trained, lead], []))
    assert [(event.kind, event.detail) for event in found] == [('experience', 1000)]
    for key, extra in (('collection_train', {'experience': 20000}), ('collection_hunt', {'moves': (10, 20)}),
                       ('heal', {'hp': 80})):
        one, two = mon((1, 1, 1, 1)), mon((2, 2, 2, 2), **extra)
        assert _goal_events(key, _snapshot([one, two], []), _snapshot([two, one], [])) == [], key


def test_identical_copies_pair_up_so_one_copys_gain_is_never_hidden_by_the_other():
    """Copies with the same trainer, DVs and species are one group (progress._kept), and the group's moves were
    read as a union and its HP and experience as sums. A move taught to one copy that the other knew read as
    nothing, and one copy's loss hid another's heal. The group's members pair up now, and a gain counts when
    every pairing shows it, so a swap of identical copies still reads as nothing."""
    def mon(**extra):
        row = _mon('Mankey')
        vars(row).update({'moves': (10,), 'hp': 10, 'status': 0, 'pp': (5,), **extra})
        return row
    knows, learner = mon(moves=(10, 20)), mon()
    found = _goal_events('collection_hunt', _snapshot([knows, learner], []),
                         _snapshot([knows, mon(moves=(10, 20))], []))
    assert [(event.kind, event.detail) for event in found] == [('move', 1)]
    found = _goal_events('heal', _snapshot([mon(hp=30), mon(hp=10)], []), _snapshot([mon(hp=20), mon(hp=20)], []))
    assert [(event.kind, event.detail) for event in found] == [('healed', 1)]
    found = _goal_events('heal', _snapshot([mon(hp=10), mon(hp=10)], []), _snapshot([mon(hp=30), mon(hp=30)], []))
    assert [(event.kind, event.detail) for event in found] == [('healed', 2)]
    found = _goal_events('collection_train', _snapshot([mon(experience=100), mon(experience=300)], []),
                         _snapshot([mon(experience=200), mon(experience=200)], []))
    assert [(event.kind, event.detail) for event in found] == [('experience', 100)]
    one, two = mon(hp=30, moves=(10, 20), experience=900), mon()
    for key in ('collection_train', 'collection_hunt', 'heal'):
        assert _goal_events(key, _snapshot([one, two], []), _snapshot([two, one], [])) == [], key


def _egg(species, dvs):
    egg = _mon(species, dvs=dvs)
    egg.egg = True
    return egg


def _hatch_trip():
    """A Gold hatch trip with a full party: the read the span opened on, the read after the Pokémon that
    hatched went to the box, and the read after a stored egg came into the party."""
    team = [_mon(species) for species in ('Typhlosion', 'Pidgeot', 'Golem', 'Lapras')]
    hatched, carried, stored = _mon('Togepi', dvs=(7, 7, 7, 7)), _egg('Togepi', (8, 8, 8, 8)), _egg('Togepi', (9, 9, 9, 9))
    opened = _snapshot(team + [hatched, carried], [stored])
    deposited = _snapshot(team + [carried], [stored, hatched])
    withdrawn = _snapshot(team + [carried, stored], [hatched])
    return opened, deposited, withdrawn


def test_a_hatch_trip_that_brings_a_stored_egg_into_the_slot_a_party_pokemon_left_is_progress():
    # A Gold run past the League hatched an egg with a full party. The trip after it sent the Pokémon that
    # hatched to the box and brought the next stored egg into the party, and all 8,298 frames read as wasted.
    opened, deposited, withdrawn = _hatch_trip()
    assert [(event.kind, event.detail) for event in
            _goal_events('collection_hatch_pc', deposited, withdrawn, opened=opened)] == [('egg', 1)]
    # The same swap means nothing to other goals, and a read that cannot be read gains nothing.
    assert _goal_events('collection_hunt', deposited, withdrawn, opened=opened) == []
    withdrawn.valid = False
    assert _goal_events('collection_hatch_pc', deposited, withdrawn, opened=opened) == []


def test_a_deposit_alone_or_a_withdrawal_alone_on_a_hatch_trip_gains_nothing():
    opened, deposited, withdrawn = _hatch_trip()
    # The deposit frees a slot that no egg has taken yet.
    assert _goal_events('collection_hatch_pc', opened, deposited, opened=opened) == []
    # A withdrawal into a slot that was free when the span opened grows the party.
    assert _goal_events('collection_hatch_pc', deposited, withdrawn, opened=deposited) == []
    # A stored Pokémon that is no egg, such as the holder of the trainee's item, is no egg brought to hatch.
    holder = _mon('Chansey', dvs=(6, 6, 6, 6))
    boxed = _snapshot(deposited.party, deposited.stored + [holder])
    brought = _snapshot(deposited.party + [holder], deposited.stored)
    assert _goal_events('collection_hatch_pc', boxed, brought, opened=_snapshot(opened.party, [*opened.stored, holder])) == []


def test_a_hatch_trip_span_is_found_by_its_egg_and_a_deposit_alone_stays_wasted(monkeypatch, tmp_path):
    # The egg's read sees the deposit before it through the read the span opened on.
    opened, deposited, withdrawn = _hatch_trip()
    trip = [('story', opened), ('collection_hatch_pc', deposited), ('collection_hatch_pc', withdrawn),
            ('story', withdrawn), ('story', withdrawn)]
    assert _audit(monkeypatch, tmp_path / 'trip.json', trip)['wasted'] == {}
    cut = [('story', opened), ('collection_hatch_pc', deposited), ('story', deposited), ('story', deposited)]
    assert _audit(monkeypatch, tmp_path / 'cut.json', cut)['wasted'] == {'collection_hatch_pc': 100}


def test_an_evolution_or_a_store_for_a_linked_adventure_is_progress():
    def gen2(species, trainer_id=1, stat_exp=(0,) * 5):
        return SimpleNamespace(**vars(_mon(species, trainer_id)), egg=False, shiny=False, stat_exp=stat_exp)

    vaporeon, eevee, evolved = gen2(134, trainer_id=7, stat_exp=(30000,) * 5), gen2(133, 2), gen2(134, 2)
    before, after = _snapshot([vaporeon, eevee], []), _snapshot([vaporeon, evolved], [])
    assert [event.kind for event in _goal_events('collection_evolve_item', before, after, demand={134: 1})] == \
        ['evolution']
    # One no linked adventure wants, or a second copy that could travel, is not.
    assert _goal_events('collection_evolve_item', before, after) == []
    assert _goal_events('collection_evolve_item', _snapshot([vaporeon, eevee], [gen2(134, 3)]),
                        _snapshot([vaporeon, evolved], [gen2(134, 3)]), demand={134: 1}) == []
    # Gold, Silver and Crystal offer a peer only boxed Pokémon, so the store is the goal.
    stored = _snapshot([vaporeon], [evolved])
    assert [event.kind for event in _goal_events('collection_peer_store', after, stored)] == ['deposit']
    assert _goal_events('collection_peer_store', after, after) == []


def test_a_pc_swap_that_brings_a_field_move_partner_into_the_party_is_progress_for_the_teach():
    pikachu, pidgeot, golem = _mon('Pikachu'), _mon('Pidgeot'), _mon('Golem')
    before, after = _snapshot([pikachu, golem], [pidgeot]), _snapshot([pikachu, pidgeot], [golem])
    assert [event.kind for event in _goal_events('party_fly', before, after)] == ['trainee']
    assert [event.kind for event in _goal_events('party_surf', before, after)] == ['trainee']
    # A visit that withdraws nothing gains nothing.
    assert _goal_events('party_fly', before, before) == []


def test_a_pc_visit_that_changes_the_current_box_is_progress():
    # With the current box full no catch fits, and the change to a box with room holds the same Pokémon.
    party = [_mon('Typhlosion')]
    full, changed = _snapshot(party, []), _snapshot(party, [])
    full.active_box, changed.active_box = 0, 1
    assert [(event.kind, event.detail) for event in _goal_events('collection_box', full, changed)] == [('box', 1)]
    assert _goal_events('collection_box', full, full) == []
    # A snapshot that cannot be read gains nothing, whatever its box reads.
    changed.valid = False
    assert _goal_events('collection_box', full, changed) == []


def test_a_restock_that_sells_from_the_bag_is_support_and_one_that_changes_nothing_is_waste():
    # A Yellow run picked up the Silph Scope with 20 entries and sold one at the Lavender Mart.
    full = _snapshot([_mon('Pikachu')], [])
    full.items, full.money = tuple((item, 1) for item in range(20)), 12234
    sold = _snapshot([_mon('Pikachu')], [])
    sold.items, sold.money = full.items[1:], 13234
    assert [(event.kind, event.detail) for event in _goal_events('restock', full, sold)] == [('sold', 1)]
    # The entry and the cash can change on different reads, and each read counts.
    paid = _snapshot([_mon('Pikachu')], [])
    paid.items, paid.money = full.items, 13234
    assert [event.kind for event in _goal_events('restock', full, paid)] == ['sold']
    assert [event.kind for event in _goal_events('restock', paid, sold)] == ['sold']
    # A trip that leaves the bag and the purse as they were stays wasted, and other goals gain no sale.
    assert _goal_events('restock', full, full) == []
    assert _goal_events('fuji', full, sold) == []
    sold.valid = False
    assert _goal_events('restock', full, sold) == []


def test_a_gen2_sale_for_ball_money_is_support_and_one_that_changes_nothing_is_waste():
    # A Silver run with no ball and too little cash for one sold an item before it went to buy balls.
    broke = _snapshot([_mon('Totodile')], [])
    broke.items, broke.money = ((1, 3), (2, 1)), 120
    sold = _snapshot([_mon('Totodile')], [])
    sold.items, sold.money = ((1, 3),), 820
    assert [(event.kind, event.detail) for event in _goal_events('sell_supplies', broke, sold)] == [('sold', 1)]
    assert _goal_events('sell_supplies', broke, broke) == []
    sold.valid = False
    assert _goal_events('sell_supplies', broke, sold) == []


def test_a_deposit_that_makes_room_for_a_gift_is_progress_and_a_visit_that_deposits_nothing_is_waste():
    # Red's postgame caught a better Dugtrio copy, and the Eevee gift waited on a deposit.
    dugtrio = _mon('Dugtrio')
    party = [_mon(species) for species in ('Mew', 'Rhydon', 'Lapras', 'Nidoking', 'Dragonair')]
    full, deposited = _snapshot(party + [dugtrio], []), _snapshot(party, [dugtrio])
    assert [(event.kind, event.detail) for event in _goal_events('party_collection_space', full, deposited)] \
        == [('deposit', 1)]
    # A visit that moves no one stays wasted, a withdrawal is no deposit, and other goals gain nothing.
    assert _goal_events('party_collection_space', full, full) == []
    assert _goal_events('party_collection_space', deposited, full) == []
    assert _goal_events('collect_gift', full, deposited) == []
    deposited.valid = False
    assert _goal_events('party_collection_space', full, deposited) == []


def test_a_battle_fought_under_any_goal_counts_its_experience():
    before, after = _snapshot([_mon('Pidgey')], []), _snapshot([_mon('Pidgey')], [])
    after.party[0].experience = 8200
    # A training detour battles while the policy still names the goal it left, here the Surf errand.
    assert [event.kind for event in _goal_events('surf', before, after)] == ['experience']
    assert _goal_events('surf', before, _snapshot([_mon('Pidgey')], [])) == []


def test_a_taught_move_is_progress_and_a_lesson_that_changes_no_move_is_waste():
    # A Yellow run taught HM03 to Lapras at the Fuchsia Pokémon Center. The HM stays in the bag.
    before, after = _snapshot([_mon('Lapras')], []), _snapshot([_mon('Lapras')], [])
    before.party[0].moves, after.party[0].moves = (55, 34, 0, 0), (55, 34, 57, 0)
    assert [(event.kind, event.detail) for event in _goal_events('teach_surf', before, after)] == [('move', 1)]
    # A move that takes the place of another counts too.
    after.party[0].moves = (57, 34, 0, 0)
    assert [(event.kind, event.detail) for event in _goal_events('teach_surf', before, after)] == [('move', 1)]
    # Moves in a new order, or a new party member in the slot, are no lesson.
    after.party[0].moves = (34, 55, 0, 0)
    assert _goal_events('teach_surf', before, after) == []
    other = _snapshot([_mon('Seel')], [])
    other.party[0].moves = (57, 29, 0, 0)
    assert _goal_events('teach_surf', before, other) == []
    after.party[0].moves, after.valid = (55, 34, 57, 0), False
    assert _goal_events('teach_surf', before, after) == []


def _hurt(hp=10, status=0, pp=(5, 0, 0, 0)):
    mon = _mon('Pidgey')
    mon.hp, mon.max_hp, mon.status, mon.pp = hp, 40, status, pp
    return mon


def test_a_heal_that_restores_the_party_is_support_and_one_with_nothing_to_restore_is_waste():
    hurt = _snapshot([_hurt()], [])
    assert [event.kind for event in _goal_events('heal', hurt, _snapshot([_hurt(hp=40)], []))] == ['healed']
    assert [event.kind for event in _goal_events('heal', _snapshot([_hurt(status=8)], []), hurt)] == ['healed']
    assert [event.kind for event in _goal_events('heal', hurt, _snapshot([_hurt(pp=(35, 0, 0, 0))], []))] == ['healed']
    # A heal trip that loops or repeats leaves the party as it was, as in the Ice Path loop of #254.
    assert _goal_events('heal', hurt, _snapshot([_hurt()], [])) == []
    assert _goal_events('heal', hurt, _snapshot([_hurt(hp=9)], [])) == []
    # Only the heal is credited, not another goal the party happened to recover under.
    assert _goal_events('surf', hurt, _snapshot([_hurt(hp=40)], [])) == []


def _walk(in_battle=0, experience=8000, items=()):
    lapras = _mon('Lapras')
    lapras.experience = experience
    at = _snapshot([lapras], [])
    at.items, at.in_battle = items, in_battle
    return at


def _goal(key):
    return SimpleNamespace(key=key, title=key, reason='')


def _audit(monkeypatch, out, steps, completed=None, held=None, seeds=None, watch=None):
    """The run file ``out`` of the audit loop over ``steps``, each a goal key and the read that step leaves.
    ``completed`` holds the policy's story milestones after each step, ``held`` the pick behind a held label
    after each step or None, and ``seeds``, when given, collects the frame and the goal key of each reseed."""
    from pokesim.invariants import Invariants
    from pokesim.replay import rung
    reads = [_walk()] + [after for _, after in steps]
    policy = SimpleNamespace(goal=None, recoveries=0, collection=SimpleNamespace(director=SimpleNamespace(outcomes=[])))
    run = SimpleNamespace(frame=0, generation=1, policy=policy, stop=lambda: None, invariants=Invariants(1))

    def step(snapshot):
        if completed:
            policy.completed = completed[run.frame // 100]
        if held:
            policy.held_pick = held[run.frame // 100] and _goal(held[run.frame // 100])
        policy.goal = _goal(steps[run.frame // 100][0])
        run.frame += 100
    run.step = step
    monkeypatch.setattr(rung, '_open', lambda *args: (run, lambda: reads[run.frame // 100], 'yellow'))
    if seeds is not None:
        monkeypatch.setattr(rung, 'GoalSeeds', lambda save, seed: SimpleNamespace(
            start=lambda run, key: seeds.append((run.frame, key))))
    rung.run_one(SimpleNamespace(randomizer='', rom='yellow.gb', state='badges_6.state', data_root=None, seed=7,
                                 fair_wild_dvs=False, lead_in=0, reseed_goals=seeds is not None,
                                 frames=100 * len(steps), out=out), watch)
    return json.loads(out.read_text(encoding='utf-8'))


def test_a_reload_ends_the_span_and_the_next_goal_starts_afresh(monkeypatch, tmp_path):
    # The gate reloads out of a battle that never ends. The party the reload brings back is no goal event, so
    # the walk before it stays wasted, and the same goal after it is a new start on its own random numbers.
    class Watch:
        reloads = 0

        def __call__(self, run, snapshot):
            self.reloads += run.frame == 200
            return False
    steps = [('lapras', _walk(experience=9000)), ('lapras', _walk(experience=8000)),
             ('lapras', _walk(experience=8000)), ('lapras', _walk(experience=8000))]
    seeds = []
    result = _audit(monkeypatch, tmp_path / 'run.json', steps, seeds=seeds, watch=Watch())
    assert result['reloads'] == 1 and result['spans'] == {'lapras': 1}
    assert [(span['closed'], span['frames']) for span in result['span_list']] == [('reload', 200), ('open', 200)]
    assert seeds == [(100, 'lapras'), (300, 'lapras')]


def test_identical_play_scores_identical_with_or_without_a_held_label(monkeypatch, tmp_path):
    # A Gen I development excursion can stay the label on the steps between decisions, where a tree without
    # the hold shows the pick behind it. The play is the same, so the gate must score it the same: the frames,
    # the row and the random numbers of a held step go under the pick, as the tree without the hold files them.
    steps = [('lapras', _walk()), ('train_partner', _walk()), ('train_partner', _walk()),
             ('train_partner', _walk()), ('lapras', _walk())]
    without = [('lapras', _walk()), ('train_partner', _walk()), ('lapras', _walk()),
               ('lapras', _walk()), ('lapras', _walk())]
    held_seeds, seeds = [], []
    held = _audit(monkeypatch, tmp_path / 'held.json', steps, held=[None, None, 'lapras', 'lapras', None],
                  seeds=held_seeds)
    plain = _audit(monkeypatch, tmp_path / 'plain.json', without, seeds=seeds)
    assert held_seeds == seeds == [(100, 'lapras'), (200, 'train_partner'), (300, 'lapras')]
    assert _spans(held) == _spans(plain)
    assert held['wasted'] == plain['wasted']
    assert held['frames_by_goal'] == plain['frames_by_goal']
    # Without a held label the gate files each step under its goal, as before.
    labels = []
    _audit(monkeypatch, tmp_path / 'label.json', steps, seeds=labels)
    assert labels == [(100, 'lapras'), (200, 'train_partner'), (500, 'lapras')]


def test_a_battle_on_an_errands_way_does_not_cut_the_errand_short(monkeypatch, tmp_path):
    # A Yellow restock after Surf met Safari Zone battles on the walk to the Fuchsia Mart. Each battle ran
    # under the pick behind the errand, and every walk before one was read as wasted.
    battle, won = _walk(in_battle=1), _walk(experience=8100)
    trip = [('restock', _walk()), ('restock', battle), ('party_surf', battle), ('party_surf', won),
            ('restock', won), ('restock', _walk(experience=8100, items=((17, 5),))), ('story', won), ('story', won)]
    result = _audit(monkeypatch, tmp_path / 'trip.json', trip)
    assert result['wasted'] == {} and result['spans'] == {'restock': 1, 'party_surf': 1}
    # A battle after which the run turns to another goal still leaves the walk before it wasted.
    turned = [('restock', _walk()), ('restock', battle), ('party_surf', battle), ('party_surf', won),
              ('story', won), ('story', won)]
    result = _audit(monkeypatch, tmp_path / 'turned.json', turned)
    assert result['wasted'] == {'restock': 200} and result['spans'] == {'restock': 1, 'party_surf': 1}


def test_a_run_counts_only_the_story_milestones_it_earned_after_its_first_goal(monkeypatch, tmp_path):
    # The gate ranks a rung by the milestones it earned. The save already holds the ones before its first
    # goal, so those are not counted, and a contest, a tower visit or the Bicycle loan is no story.
    # Red, Blue and Yellow start on a boot goal and read the milestones on the next decision. The gate's
    # first run counted every badge in the save as earned.
    held = {'starter': True, 'parcel': True, 'boulder': True, 'cascade': False, 'thunder': False}
    cascade = {**held, 'cascade': True}
    steps = [('boot', _walk()), ('story', _walk()), ('story', _walk()), ('story', _walk())]
    completed = [{}, held, cascade, {**cascade, 'thunder': True, 'contest': 1200, 'bicycle': 1300}]
    result = _audit(monkeypatch, tmp_path / 'story.json', steps, completed)
    assert result['story'] == ['cascade', 'thunder']
    assert _audit(monkeypatch, tmp_path / 'none.json', steps)['story'] == []
    # Each milestone keeps the frame into the run where the policy first held it, for the paired first-hit
    # report of docs/design/waste-measure.md.
    assert result['story_frames'] == {'cascade': 300, 'thunder': 400}


def _spans(result):
    return [(span['row'], span['start'], span['frames'], span['closed']) for span in result['span_list']]


def test_the_run_file_keeps_every_span_in_order_with_how_it_closed(monkeypatch, tmp_path):
    # The design note's bounded join reads each span's start, frames, events and close. A return to the
    # paused errand closes the battle's span, and the span still open at the end stays unjudged.
    battle, won = _walk(in_battle=1), _walk(experience=8100)
    trip = [('restock', _walk()), ('restock', battle), ('party_surf', battle), ('party_surf', won),
            ('restock', won), ('restock', _walk(experience=8100, items=((17, 5),))), ('story', won), ('story', won)]
    result = _audit(monkeypatch, tmp_path / 'trip.json', trip)
    assert _spans(result) == [('restock', 0, 400, 'switch'), ('party_surf', 200, 200, 'resume'),
                              ('story', 600, 200, 'open')]
    assert [span['events'][0][0] for span in result['span_list'][:2]] == [600, 400]
    assert result['open_span'] == ['story', 200, False] and result['paused_span'] is None
    assert result['unresolved'] == 200 and result['bounded']['wasted'] == 0


def test_a_switch_in_battle_with_the_slot_taken_closes_the_span_and_the_paused_one_is_reported(monkeypatch,
                                                                                                 tmp_path):
    battle = _walk(in_battle=1)
    steps = [('restock', battle), ('party_surf', battle), ('story', battle), ('story', battle)]
    result = _audit(monkeypatch, tmp_path / 'slot.json', steps)
    assert _spans(result) == [('restock', 0, 100, 'paused'), ('party_surf', 100, 100, 'battle'),
                              ('story', 200, 200, 'open')]
    assert result['open_span'] == ['story', 200, False] and result['paused_span'] == ['restock', 100, False]
    assert result['wasted'] == {'party_surf': 100} and result['bounded']['wasted'] == 100
    assert result['unresolved'] == 300


def test_a_span_whose_own_objective_goes_done_inside_it_is_found(monkeypatch, tmp_path):
    # Ruling A of docs/design/waste-measure.md: the lift ride to the hideout's fourth floor reaches its story
    # step with no goal event, and every such ride read as wasted. A span that opens with its objective
    # already done credits nothing, so standing in place earns nothing.
    from pokesim.replay import waste
    monkeypatch.setattr(waste.story, 'rows', lambda generation, game, key: {'lift': ({'done_when': {'at': []}},)}[key])
    monkeypatch.setattr(waste, 'met', lambda generation, need, snapshot, cards=None: getattr(snapshot, 'there', False))
    there = _walk()
    there.there = True
    ride = _audit(monkeypatch, tmp_path / 'ride.json', [('lift', _walk()), ('lift', there), ('story', there),
                                                        ('story', there)])
    assert ride['wasted'] == {} and ride['spans'] == {'lift': 1}
    # The span keeps its events alone as progressed, so the rule before can be read back from the run file.
    assert [(span['row'], span['progressed'], span['done']) for span in ride['span_list']] == \
        [('lift', False, 200), ('story', False, None)]
    stand = _audit(monkeypatch, tmp_path / 'stand.json', [('story', there), ('lift', there), ('lift', there),
                                                         ('story', there)])
    assert stand['wasted'] == {'story': 100, 'lift': 200}


def test_a_new_pokegear_card_is_progress_and_one_already_held_is_not():
    # The story fetches the Radio Card before the S.S. Aqua. Only wPokegearFlags holds it, and all 5,544
    # frames of a Gold run's Radio Card span read as wasted.
    before, after = _snapshot([_mon('Cyndaquil')], []), _snapshot([_mon('Cyndaquil')], [])
    assert [(event.kind, event.detail) for event in _goal_events('radio_card', before, after, (0x81, 0x83))] \
        == [('card', 2)]
    # The Kanto expansion after Misty counts the same way.
    assert [(event.kind, event.detail) for event in _goal_events('expansion', before, after, (0x83, 0x8B))] \
        == [('card', 8)]
    # A card held already, a read that failed and a run with no Pokégear gain nothing.
    assert _goal_events('radio_card', before, after, (0x83, 0x83)) == []
    assert _goal_events('radio_card', before, after, (0x81, None)) == []
    assert _goal_events('radio_card', before, after) == []
    after.valid = False
    assert _goal_events('radio_card', before, after, (0x81, 0x83)) == []


def test_a_span_that_gains_only_a_pokegear_card_is_not_wasted(monkeypatch, tmp_path):
    from pokesim.replay import rung
    steps = [('radio_card', _walk()), ('radio_card', _walk()), ('story', _walk()), ('story', _walk())]
    # The run's first read, then one after each step. A read that fails keeps the cards read before it.
    cards = [0x81, None, 0x83, 0x83, 0x83]
    monkeypatch.setattr(rung, '_cards', lambda run: cards[run.frame // 100])
    assert _audit(monkeypatch, tmp_path / 'card.json', steps)['wasted'] == {}
    cards = [0x81] * 5
    assert _audit(monkeypatch, tmp_path / 'flat.json', steps)['wasted'] == {'radio_card': 200}


def test_the_gate_reads_the_pokegear_cards_only_where_a_pokegear_exists():
    from pokesim.replay.rung import _cards

    class Ram:
        def __getitem__(self, key):
            bank, span = key
            assert (bank, span.start, span.stop) == (1, 0xD67C, 0xD67D)
            return [0x83]
    gold = SimpleNamespace(generation=2, pb=SimpleNamespace(memory=Ram()),
                           adapter=SimpleNamespace(data=SimpleNamespace(symbols={'wPokegearFlags': (1, 0xD67C)})))
    assert _cards(gold) == 0x83
    # Red, Blue and Yellow have no Pokégear, and a read that fails gives no cards.
    assert _cards(SimpleNamespace(generation=1)) is None
    gold.adapter.data.symbols = {}
    assert _cards(gold) is None


RED_ROM = Path(os.environ.get('ROM_PATH', 'roms/pokered.gb'))


def test_randomizer_sets_the_worker_environment_for_its_own_cartridge(monkeypatch):
    if not RED_ROM.is_file():
        pytest.skip('needs a clean Pokémon Red ROM in ROM_PATH')
    # Set before deleting, so monkeypatch restores both variables after randomize() writes them.
    monkeypatch.setenv(ENV, 'off')
    monkeypatch.delenv(ENV)
    monkeypatch.setenv('ROM_PATH', 'elsewhere.gb')
    assert randomize('', RED_ROM) == '' and ENV not in os.environ
    with pytest.raises(ValueError, match='not Red'):
        randomize('PSR1-GOLD-WS-12345', RED_ROM)
    assert ENV not in os.environ
    assert randomize('psr1-red-ws-12345', RED_ROM) == 'PSR1-RED-WS-12345'
    assert os.environ[ENV] == 'PSR1-RED-WS-12345' and os.environ['ROM_PATH'] == str(RED_ROM.resolve())
