"""Activity teams are assembled copy for copy at the PC and stand down when they cannot be."""
from types import SimpleNamespace

import pytest

from pokesim.gen2.menus import ChangeBox, Release, Storage
from pokesim.gen2.policy import Goal
from pokesim.gen2.standdown import STAND_DOWN, standing_down, team_key
from pokesim.gen2.teams import BLOCKED_LIMIT, VISITS_LIMIT, arrive, assemble, assembled, key


def mon(name, *, box=None, position=0, dvs=(8, 8, 8, 8, 8), trainer_id=None, species=16):
    trainer = trainer_id if trainer_id is not None else sum(map(ord, name))
    return SimpleNamespace(name=name, box=box, position=position, dvs=dvs, trainer_id=trainer, species=species,
                           to_dict=lambda **_: {'trainer_id': trainer, 'dvs': list(dvs)})


def snapshot(party, stored=(), *, active_box=0, boxes=(10,) * 14):
    return SimpleNamespace(party=tuple(party), stored=tuple(stored), active_box=active_box, box_counts=boxes)


class Policy:
    def __init__(self, spare=None):
        self.collection, self.decisions, self.menu, self.spare = {}, 100, None, spare
        self.monitor_tables, self.clock = {}, 100
        self.goal = SimpleNamespace(key='collection_activity_team', label='Prepare')

    def storage_goal(self, _):
        return Goal('storage', 'PC', 'OLIVINE_POKECENTER_1F', 9, 2, 'up')

    def release_target(self, _):
        return self.spare


def test_twins_sharing_an_identity_are_counted_copy_for_copy():
    a, b, c = mon('a'), mon('b'), mon('c')
    twin = mon('twin', trainer_id=a.trainer_id)
    policy = Policy()
    view = snapshot([a, twin, b, c])
    wanted = [key(a), key(b), key(c)]
    assert not assembled(view, wanted)
    assert assemble(policy, view, wanted, Goal, 'Prepare').key == 'collection_activity_team'
    assert arrive(policy, view) == 'a'
    assert policy.menu == Storage('DEPOSIT', 1, 4)


def test_full_storage_releases_a_spare_to_make_room():
    a, b, extra = mon('a'), mon('b'), mon('extra')
    spare = mon('spare', box=3, position=7)
    policy = Policy(spare)
    policy.collection['activity_team'] = [key(a), key(b)]
    assert arrive(policy, snapshot([a, b, extra], boxes=(20,) * 14)) == 'a'
    assert policy.menu == ChangeBox(3)
    assert arrive(policy, snapshot([a, b, extra], active_box=3, boxes=(20,) * 14)) == 'a'
    assert isinstance(policy.menu, Release) and (policy.menu.box, policy.menu.position) == (3, 7)


def test_withdrawing_comes_first_so_deposits_find_room():
    a, b, wanted = mon('a'), mon('b'), mon('w', box=2, position=4)
    policy = Policy()
    policy.collection['activity_team'] = [key(wanted)]
    assert arrive(policy, snapshot([a, b], [wanted], active_box=2, boxes=(20,) * 14)) == 'a'
    assert policy.menu == Storage('WITHDRAW', 4, 2)


def test_a_partner_that_is_gone_stands_the_team_down():
    a, gone = mon('a'), mon('gone')
    policy = Policy()
    wanted = [key(a), key(gone)]
    assert assemble(policy, snapshot([a]), wanted, Goal, 'Prepare') is None
    assert 'activity_team' not in policy.collection
    assert standing_down(policy, team_key(wanted))


def test_a_team_with_nothing_left_to_do_stands_down_and_waits_before_retrying():
    a, b, extra = mon('a'), mon('b'), mon('extra')
    policy = Policy()
    wanted = [key(a), key(b)]
    view = snapshot([a, b, extra], boxes=(20,) * 14)
    for _ in range(BLOCKED_LIMIT):
        assert assemble(policy, view, wanted, Goal, 'Prepare') is not None
        assert arrive(policy, view) == 'b'
    assert assemble(policy, view, wanted, Goal, 'Prepare') is None
    policy.clock += 10
    assert assemble(policy, view, wanted, Goal, 'Prepare') is None
    policy.clock += STAND_DOWN
    assert assemble(policy, view, wanted, Goal, 'Prepare') is not None


def visit(policy, party, stored, ask, most=200):
    """Play ``ask``'s team goals at a PC with one active box for each task. Returns (visits, party) once it asks none."""
    active, boxes = 0, [0] * 14
    for row in stored:
        boxes[row.box] += 1
    for visits in range(most):
        stored.sort(key=lambda row: (row.box, row.position))
        view = snapshot(party, stored, active_box=active, boxes=tuple(boxes))
        view.event = lambda name: False
        policy.goal, policy.menu = ask(view), None
        if policy.goal is None:
            return visits, party
        arrive(policy, view)
        task = policy.menu
        if isinstance(task, ChangeBox):
            active = task.box
        elif isinstance(task, Storage) and task.operation == 'DEPOSIT':
            row = party.pop(task.slot)
            row.box, row.position = active, boxes[active]
            boxes[active] += 1
            stored.append(row)
        elif isinstance(task, Storage):
            row = next(row for row in stored if (row.box, row.position) == (active, task.slot))
            stored.remove(row)
            for other in stored:
                other.position -= other.box == active and other.position > row.position
            boxes[active] -= 1
            row.box = None
            party.append(row)
    raise AssertionError(f'still at the PC after {most} visits')


@pytest.mark.parametrize('swiper_out', [False, True])
def test_a_sleeper_and_a_false_swipe_user_both_join_a_full_party(monkeypatch, swiper_out):
    from pokesim.gen2 import breeding, quests
    monkeypatch.setattr(quests, 'sleep_chance', lambda policy, row, species, level: row.name == 'sleeper')
    monkeypatch.setattr(quests, 'static_level', lambda data, species: 40)
    # The False Swipe user is the member the party can spare most.
    monkeypatch.setattr(breeding, 'put_away_rank', lambda policy, view, team, row, owned: row.name != 'swiper')
    names = ['lead', 'b', 'c', 'egg', 'e', 'f']
    sleeper, swiper = mon('sleeper', box=8), mon('swiper', box=None if swiper_out else 7)
    party = [mon(name) for name in names[:5 if swiper_out else 6]] + [swiper] * swiper_out
    stored = [sleeper] + [swiper] * (not swiper_out)
    for row in party + stored:
        row.egg, row.level, row.held_item, row.moves, row.pp = row.name == 'egg', 50, 0, (206 * (row is swiper),), (10,)
    policy = Policy()
    policy.data = SimpleNamespace(species={16: {'name': 'A'}, 250: {'name': 'B'}}, items={'EXP_SHARE': 57},
                                  moves={206: {'effect': 'EFFECT_FALSE_SWIPE'}})
    policy.allowed = lambda task, view: False
    visits, team = visit(policy, party, stored, lambda view: quests.static_lead(policy, view, 250, Goal))
    assert visits < 12 and {'lead', 'sleeper', 'swiper'} <= {row.name for row in team}


def test_a_trip_that_asks_for_another_team_after_each_change_stands_down():
    # The two take the last place in turns, so no team is ever complete and no visit is ever blocked.
    first, second = mon('first', box=1), mon('second', box=2)
    policy = Policy()

    def ask(view):
        return assemble(policy, view, [key(lead), key(second if first in view.party else first)], Goal, 'Bring two')
    lead = mon('lead')
    visits, _ = visit(policy, [lead], [first, second], ask)
    assert visits == VISITS_LIMIT
    # Another trip still has its team put together, and this one waits.
    assert ask(snapshot([lead], [first, second])) is None
    assert assemble(policy, snapshot([lead], [first, second]), [key(lead), key(first)], Goal, 'Prepare') is not None


@pytest.mark.parametrize('egg', ['carried', 'deposited', 'hatched', 'gone'])
def test_a_saved_team_with_an_egg_is_restored_or_given_up(egg):
    lead, carried, partner = mon('lead', box=1), mon('egg', species=1), mon('partner')
    wanted = [key(lead), key(carried)]
    carried.egg, carried.box = egg != 'hatched', 1 if egg in ('deposited', 'hatched') else None
    carried.position = 1
    party = [partner] + [carried] * (egg == 'carried')
    stored = [lead] + [carried] * (egg in ('deposited', 'hatched'))
    policy = Policy()
    visits, team = visit(policy, party, stored, lambda view: assemble(policy, view, wanted, Goal, 'Restore'))
    assert visits < 8 and (team == [partner] if egg == 'gone' else set(map(key, team)) == set(wanted))


def test_tower_challenge_stands_down_when_its_team_cannot_be_assembled(real_data):
    if real_data.game != 'crystal':
        pytest.skip('Only Crystal has the Battle Tower')
    from pokesim.gen2.policy import Goal as RealGoal, Policy as RealPolicy
    from pokesim.gen2.tower import journey
    policy = RealPolicy(real_data, seed=1, starter='cyndaquil')
    policy.memory = None
    a, gone = mon('a'), mon('gone')
    previous = {'identity': [1, [1, 2, 3, 4]]}
    policy.collection['training'] = None
    policy.collection['tower'] = {'team': [key(a), key(gone)], 'original': [key(a)], 'cap': 30, 'entered': False,
                                  'returning': False, 'trained': True, 'preparation_center': True,
                                  'previous_training': previous}
    view = SimpleNamespace(map=real_data.map_ids['OLIVINE_POKECENTER_1F'], party=(a,), stored=(), frame=1)
    assert journey(policy, view, RealGoal) is None
    assert 'tower' not in policy.collection
    assert 'tower' not in policy.completed
    assert policy.collection['training'] == previous
    assert 'tower_after' not in policy.collection


def test_tower_trip_stays_home_while_a_full_party_has_nowhere_to_deposit(real_data):
    if real_data.game != 'crystal':
        pytest.skip('Only Crystal has the Battle Tower')
    from pokesim.gen2.policy import Goal as RealGoal, Policy as RealPolicy
    from pokesim.gen2.teams import no_room
    from pokesim.gen2.tower import journey
    policy = RealPolicy(real_data, seed=1, starter='cyndaquil')
    policy.memory = None
    policy.release_target = lambda _: None
    party = tuple(mon(name) for name in 'abcdef')
    previous = {'identity': [1, [1, 2, 3, 4]]}
    policy.collection['training'] = None
    policy.collection['tower'] = {'team': [key(m) for m in party[:3]], 'original': [key(m) for m in party],
                                  'cap': 30, 'entered': False, 'returning': False, 'trained': True,
                                  'previous_training': previous}
    full = SimpleNamespace(map=real_data.map_ids['CHERRYGROVE_POKECENTER_1F'], party=party, stored=(), frame=1,
                           active_box=0, box_counts=(20,) * 14)
    assert no_room(policy, full, policy.collection['tower']['team'])
    assert journey(policy, full, RealGoal) is None
    assert 'tower' not in policy.collection
    assert policy.collection['training'] == previous
    assert 'tower_after' not in policy.collection
    from pokesim.gen2.standdown import standing_down
    from pokesim.gen2.tower import ROOM_KEY
    assert standing_down(policy, ROOM_KEY)
    assert journey(policy, full, RealGoal) is None
    roomy = SimpleNamespace(**{**vars(full), 'box_counts': (20,) * 13 + (17,)})
    assert not no_room(policy, roomy, [key(m) for m in party[:3]])
    policy.release_target = lambda _: mon('spare', box=3, position=7)
    assert not no_room(policy, full, [key(m) for m in party[:3]])


def test_tower_trip_counts_the_slots_its_swaps_need(real_data):
    from pokesim.gen2.teams import no_room
    policy = Policy()
    party = [mon(name) for name in 'abcdef']
    partner = mon('partner', box=4, position=3)
    wanted = [key(party[0]), key(party[1]), key(partner)]
    for free, blocked in [(0, True), (1, True), (2, True), (3, False)]:
        boxes = (20,) * 13 + (20 - free,)
        assert no_room(policy, snapshot(party, [partner], boxes=boxes), wanted) is blocked, free
    policy.spare = mon('spare', box=3, position=7)
    assert not no_room(policy, snapshot(party, [partner], boxes=(20,) * 14), wanted)
    # A full party deposits before it withdraws, so it needs a free slot even when the swaps even out.
    policy.spare = None
    trio = [mon('x', box=1), mon('y', box=1), mon('z', box=2)]
    wanted = [key(m) for m in party[:3]]
    assert not no_room(policy, snapshot(party[:3], trio, boxes=(20,) * 14), wanted)
    swap = [key(m) for m in party[:5]] + [key(trio[0])]
    assert no_room(policy, snapshot(party, trio, boxes=(20,) * 14), swap)
    assert not no_room(policy, snapshot(party, trio, boxes=(20,) * 13 + (19,)), swap)
