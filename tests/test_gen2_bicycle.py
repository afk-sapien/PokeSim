"""Gen II Bicycle: the Goldenrod bike shop after Cut, when the walk gets on, how a ride is pressed, and the
SELECT register that makes each mount one press."""
import os
from types import SimpleNamespace

import pytest

import pokesim.gen2.menus as menus
import pokesim.gen2.policy.navigation as navigation
from pokesim.gen2.menus import Register
from pokesim.gen2.policy.navigation import NavigationPart
from pokesim.runtime.policy import Action

MAP, BIKE = 1, 7
WIDTH = HEIGHT = 12
# Twenty steps that stay inside the map.
PACE = ['left', 'right'] * (NavigationPart.MOUNT_STEPS // 2)


def part(environment='ROUTE', collision=None, objects=(), allowed=True):
    collision = list(collision or [0] * (WIDTH * HEIGHT))
    entry = {'width': WIDTH, 'height': HEIGHT, 'collision': collision, 'warps': [], 'objects': list(objects),
             'environment': environment, 'connections': []}
    host = object.__new__(NavigationPart)
    host.data = SimpleNamespace(maps={MAP: entry}, game='gold', items={'BICYCLE': BIKE})
    host.nav = SimpleNamespace(collision=lambda snapshot, memory: collision, blocked={}, issued=lambda *args: None)
    host.allowed = lambda task, snapshot: allowed
    host.menu = host.interaction = None
    return host


def at(items=((BIKE, 1),), x=5, y=5):
    return SimpleNamespace(map=MAP, x=x, y=y, items=list(items), objects=[], frame=0, badges=0, party=[])


def tile(x, y, value):
    collision = [0] * (WIDTH * HEIGHT)
    collision[y * WIDTH + x] = value
    return collision


def register(monkeypatch, item):
    monkeypatch.setattr(navigation, 'registered', lambda memory, data: item)
    monkeypatch.setattr(menus, 'registered', lambda memory, data: item)


@pytest.fixture(autouse=True)
def unregistered(monkeypatch):
    register(monkeypatch, None)


@pytest.mark.parametrize('environment', sorted(NavigationPart.BIKE_ENVIRONMENTS))
def test_a_long_walk_where_the_game_allows_a_ride_registers_the_bicycle_first(environment):
    host = part(environment)
    assert host.mount(at(), None, PACE) == Action(None, 0, 24)
    assert host.menu == Register(BIKE)


def test_a_registered_bicycle_gets_on_with_one_select_press(monkeypatch):
    register(monkeypatch, BIKE)
    host = part()
    assert host.mount(at(), None, PACE) == Action('select', 8, 24) and host.menu is None
    # A press the game refused leaves the player on foot on the same tile, and walks on from there.
    assert host.mount(at(), None, PACE) is None
    assert host.mount(at(x=6), None, PACE) == Action('select', 8, 24)
    register(monkeypatch, 0x3D)
    assert host.mount(at(), None, PACE) == Action(None, 0, 24) and host.menu == Register(BIKE)


@pytest.mark.parametrize('host, snapshot, path', [
    (part('INDOOR'), at(), PACE),
    (part('DUNGEON'), at(), PACE),
    (part(), at(), PACE[:-1]),
    (part(), at(items=()), PACE),
    (part(allowed=False), at(), PACE),
    # The game refuses the Bicycle in grass, and the walk ahead must stay off water.
    (part(collision=tile(5, 5, 0x18)), at(), PACE),
    (part(collision=tile(4, 5, 0x21)), at(), PACE),
    # A run up a short map leaves it before the ride pays.
    (part(), at(), ['up'] * NavigationPart.MOUNT_STEPS),
    (part(objects=[{'sprite': 'SPRITE_BOULDER'}] * 2), at(), PACE),
], ids=['indoors', 'dungeon', 'short_walk', 'no_bicycle', 'refused_before', 'grass_underfoot', 'water_ahead',
        'off_the_map', 'boulder_puzzle'])
def test_the_walk_stays_on_foot(host, snapshot, path):
    assert not host.mount(snapshot, None, path) and host.menu is None


def walk(state, path, facing='left'):
    host = part()
    host.reads = SimpleNamespace(memory=None, ui=SimpleNamespace(movement_state=state, facing=facing))
    return host, host.walk(at(), None, path)


def test_walking_on_foot_starts_the_ride_and_a_rider_presses_half_a_step():
    host, action = walk(0, PACE)
    assert action == Action(None, 0, 24) and host.menu == Register(BIKE)
    host, action = walk(1, PACE)
    assert action == Action('left', 8, 8) and host.menu is None
    host, action = walk(4, PACE)
    assert action == Action('left', 16, 16) and host.menu is None


def test_a_rider_turning_presses_a_full_step():
    """A press in a new direction turns the rider first. On Route 30 an 8-frame press ended in the turn, so the
    walk took the tile ahead for a wall and turned again elsewhere."""
    host, action = walk(1, PACE, facing='up')
    assert action == Action('left', 16, 16) and host.menu is None


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    from pokesim.gen2.data import GameData
    return GameData.load(directory, request.param)


def owner_of(data):
    """A policy whose story steps are bare goals at the map gen2.json gives each step."""
    from pokesim.gen2.policy import Policy
    from pokesim.story import row as fact
    owner = Policy(data, starter='cyndaquil')
    owner.story_step = lambda snapshot, key, title, row=None: SimpleNamespace(
        key=key, map_name=(row or fact(2, data.game, key))['map'])
    return owner


def test_the_bicycle_is_borrowed_after_cut_at_any_depth(real_data):
    from pokesim.story import row
    owner = owner_of(real_data)
    surfer = SimpleNamespace(moves=[57], species=9, level=50, hp=1, max_hp=1, status=0, egg=False)

    # Zephyr and Hive, the two badges before Cut.
    def key(*unset, badges=3, place='GOLDENROD_CITY', party=()):
        state = SimpleNamespace(frame=100, badges=badges, party=list(party), map=real_data.map_ids[place], x=0,
                                y=0, farfetchd_position=None, hall_of_fame_count=0, event=lambda flag: flag not in unset)
        return owner.story(state, None).key

    assert key('EVENT_GOT_HM01_CUT', 'EVENT_GOT_BICYCLE') == 'cut'
    assert key('EVENT_GOT_BICYCLE') == 'bicycle'
    assert key('EVENT_GOT_BICYCLE', badges=255, party=[surfer]) == 'bicycle'
    # Kanto, the League rooms and Silver Cave have no walk to Goldenrod inside Johto. The gate stood down 4 times
    # in a row in Kanto, and took turns with Red at Silver Cave a thousand times. The story moves on to the step
    # after the Bicycle, here Whitney with three badges.
    for place in ('VERMILION_PORT', 'KARENS_ROOM', 'INDIGO_PLATEAU_POKECENTER_1F', 'SILVER_CAVE_OUTSIDE'):
        assert key('EVENT_GOT_BICYCLE', 'EVENT_MADE_WHITNEY_CRY', place=place) == 'plain'
        assert 'bicycle' not in owner.completed
    # With Surf a walk from Silver Cave reaches Goldenrod, but through Route 28 in Kanto, so the step stays off.
    assert key('EVENT_GOT_BICYCLE', badges=255, place='SILVER_CAVE_OUTSIDE', party=[surfer]) != 'bicycle'
    # From Route 27 the walk to Goldenrod stays in Johto, and the loan comes on the story's walk to the Radio Tower.
    # The story's walk to the Ice Path skips Goldenrod, so the loan waits for it.
    tower = ('EVENT_CLEARED_RADIO_TOWER', 'EVENT_BEAT_ROCKET_EXECUTIVEM_3')
    assert key('EVENT_GOT_BICYCLE', *tower, badges=255, place='ROUTE_27', party=[surfer]) == 'bicycle'
    assert key('EVENT_GOT_BICYCLE', badges=255, place='ROUTE_27', party=[surfer]) == 'ice_descent'
    assert key() != 'bicycle' and owner.completed['bicycle'] == 100
    found = row(2, real_data.game, 'bicycle')
    assert (found['map'], found['object']) == ('GOLDENROD_BIKE_SHOP', 'GoldenrodBikeShopClerkScript')


def test_a_save_past_the_bicycle_earns_none_of_its_milestones_when_the_step_fires(real_data):
    """The gate counts the milestones a rung earned after its first goal. A checkpoint state notes its newest
    milestone on the story's first pick, and the Bicycle step returned before the notes past it, so a Badges 6
    rung earned the Mineral Badge its save already held, and the loan as well."""
    from pokesim.gen2.policy.story import MILESTONES
    from pokesim.replay.rung import story_milestones
    owner = owner_of(real_data)
    # Every flag but the Bicycle's, all sixteen badges and a Hall of Fame entry. Lapras learns Surf and
    # Whirlpool, so the story looks for no partner on its way to the Ice Path.
    lapras = SimpleNamespace(moves=[57], species=131, level=50, hp=1, max_hp=1, status=0, egg=False)

    def pick(frame, *unset):
        state = SimpleNamespace(frame=frame, badges=0xFFFF, party=[lapras], map=real_data.map_ids['GOLDENROD_CITY'],
                                x=0, y=0, farfetchd_position=None, hall_of_fame_count=1,
                                event=lambda flag: flag not in unset)
        return owner.story(state, None).key

    assert pick(100, 'EVENT_GOT_BICYCLE') == 'bicycle'
    held = story_milestones(owner)
    assert set(held) == {key for key, _ in MILESTONES} - {'bicycle'}
    assert pick(200) != 'bicycle' and owner.completed['bicycle'] == 200
    assert story_milestones(owner) == held


@pytest.fixture
def loaded(real_data, monkeypatch):
    """A Champion save with every badge and no Bicycle, in Goldenrod City, loaded from a checkpoint whose collection
    keeps the records given and whose last decision picked the rung ``last``. The load keeps no goal under way.

    Each hold's own journey is replaced by a goal that comes while its record is kept, and the real holds() reads
    the records. The collection's pick past the holds is the rung and goal ``pick`` names, as journey commits it,
    and ``decisions`` decisions in a row pick it.
    """
    import json
    from dataclasses import replace

    import pokesim.gen2.collection as collection
    import pokesim.gen2.contest as contest
    import pokesim.gen2.policy.story as story
    import pokesim.gen2.tower as tower
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.policy.state import Goal

    def hold(name):
        return lambda policy, snapshot, Goal, **_: (Goal(f'collection_{name}', name, 'GOLDENROD_CITY', 0, 0)
                                                     if policy.collection.get(name) is not None else None)

    monkeypatch.setattr(contest, 'journey', hold('contest'))
    monkeypatch.setattr(tower, 'journey', hold('tower'))
    monkeypatch.setattr(collection, 'funding_run', hold('funding'))
    monkeypatch.setattr(collection, 'league_loop', hold('league_loop'))
    monkeypatch.setattr(collection, 'box_switch', lambda policy, snapshot: None)
    pick = {}

    def collect(policy, snapshot, mem, Goal):
        # collection.journey's head: the hold the records give, else the rung's pick with its writes landed.
        policy.collection_decision, policy.collection_goal = policy.decisions, None
        goal = collection.held(policy, snapshot, mem, Goal)
        policy.ladder_hold = goal or None
        if goal:
            policy.ladder_rung = policy.ladder_record = None
            return goal
        policy.ladder_rung = policy.ladder_record = pick['rung']
        policy.collection_goal = pick['goal']
        return pick['goal']

    monkeypatch.setattr(story, 'kanto_journey', collect)
    # Gyarados learns Surf, Whirlpool and Waterfall, so the story looks for no partner on its way to Kanto.
    gyarados = SimpleNamespace(moves=[57], species=130, level=50, hp=1, max_hp=1, status=0, egg=False)
    state = SimpleNamespace(frame=100, badges=0xFFFF, party=[gyarados], map=real_data.map_ids['GOLDENROD_CITY'], x=0,
                            y=0, farfetchd_position=None, hall_of_fame_count=1, can_catch=True,
                            event=lambda flag: flag != 'EVENT_GOT_BICYCLE')

    def load(records, rung=None, last=None, waits=False, park=None, decisions=1):
        saved = Policy(real_data, starter='cyndaquil')
        # The chain notes the Ice Path on arrival in Blackthorn City, which this save did long ago.
        saved.completed['ice_path'] = 1
        saved.collection.update(records)
        saved.ladder_record = last
        owner = load.owner = owner_of(real_data)
        owner.load_state_dict(json.loads(json.dumps(saved.state_dict())))
        assert owner.goal is None
        if park:
            from pokesim.gen2.standdown import stand_down
            from pokesim.planning.monitor import hold_key
            stand_down(owner, hold_key(park))
        goal = Goal(f'collection_{rung}', str(rung), 'GOLDENROD_CITY', 0, 0)
        pick.update(rung=rung, goal=replace(goal, waits=True) if waits else goal)
        keys = []
        for _ in range(decisions):
            owner.decisions += 1
            keys.append(owner.story(state, None).key)
        return keys if decisions > 1 else keys[0]

    return load


@pytest.mark.parametrize('name, record', [('contest', {'phase': 'entered'}), ('tower', {'phase': 'challenge'}),
                                          ('funding', 2), ('league_loop', 2)])
def test_a_hold_restored_from_a_checkpoint_keeps_the_bicycle_waiting(loaded, name, record):
    """A League run for prize money or a postgame League run, restored from a checkpoint, held the collection,
    but the loan read the last decision's goal, which a load does not keep, and cut into the run. Every hold now
    keeps the loan waiting from its own record."""
    assert loaded({name: record}, rung='phones') == f'collection_{name}'


def test_a_parked_hold_lets_the_bicycle_come(loaded):
    """A hold a stall set aside holds nothing while its stand-down runs, so the loan comes before the rungs' errand."""
    assert loaded({'funding': 2}, rung='phones', park='collection_funding') == 'bicycle'


@pytest.mark.parametrize('rung', ['hunt', 'training', 'champion_shop', 'store', 'phones'])
def test_the_rung_picked_again_keeps_the_bicycle_waiting(loaded, rung):
    """On Gold post_game a Max Elixir errand walked into Goldenrod, the loan cut it there for 2,132 frames, and the
    errand walked back to the store after it. The loan now starts only at a hand-over, so a rung the ladder picks
    again keeps it waiting, and so does the record a checkpoint keeps: the first pick after a load is no
    hand-over when the save's last decision picked the same rung."""
    assert loaded({}, rung=rung, last=rung) == f'collection_{rung}'


def test_the_bicycle_comes_at_a_hand_over(loaded):
    """The loan comes when the ladder hands over: the pick differs from the last decision's, so the ballot already
    made the cut and the incoming rung has done no work, or nothing is picked."""
    assert loaded({}, rung='gifts', last='training') == 'bicycle'
    assert loaded({}, rung='phones', last=None) == 'bicycle'
    assert loaded({}, rung=None, last='training') == 'bicycle'


def test_the_bicycle_leaves_the_pick_to_the_rung_marks_and_the_stall_give_up(loaded):
    """On the Crystal tower replay the loan cleared the ladder's pick at the hand-over to the Battle Tower, and
    the tower's goals then ran with no pick, so the replay never saw the tower rung and a stall could not have
    given it up. The loan now clears only the ladder's record, and the pick stays."""
    assert loaded({}, rung='gifts', last='training') == 'bicycle'
    assert loaded.owner.ladder_rung == 'gifts' and getattr(loaded.owner, 'ladder_record', 'unset') is None


def test_the_bicycle_comes_at_a_stated_wait(loaded):
    """A rung that waits on the clock says so on the goal it returns, so the loan comes while it waits."""
    assert loaded({}, rung='phones', last='phones', waits=True) == 'bicycle'


def test_the_bicycle_hands_the_rung_back_as_a_new_pick(loaded):
    """The loan took the decision, so the rung's pick did not run. The pick after the loan's walk is a hand-over
    again, and the loan goes on rather than taking turns with the rung."""
    assert loaded({}, rung='gifts', last='training', decisions=3) == ['bicycle'] * 3


def test_a_story_step_with_no_route_lately_lets_the_story_move_on(real_data):
    """On a Silver save at Mahogany Town the takeover Rockets at Goldenrod walled the bike shop door, and the loan
    held the story for 717,604 frames, its walk failing every 57,600 frames. A story step whose walk found no route
    lately now stands down where every walk's stand-down is read, and the story moves on to the next step it can
    do. A step every later one needs is kept, and the walk looks around as before."""
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.policy.state import Goal
    owner = Policy(real_data, starter='cyndaquil')
    owner.completed['ice_path'] = 1
    owner.person = lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 0, 0)
    gyarados = SimpleNamespace(moves=[57], species=130, level=50, hp=1, max_hp=1, status=0, egg=False)

    def pick(*unset, badges=3, place='GOLDENROD_CITY', champion=0):
        state = SimpleNamespace(frame=100, badges=badges, party=[gyarados], map=real_data.map_ids[place], x=0, y=0,
                                farfetchd_position=None, hall_of_fame_count=champion, objects=(),
                                event=lambda flag: flag not in unset)
        owner.decisions += 1
        return owner.story(state, SimpleNamespace(byte=lambda name: 2))

    def no_route(goal):
        owner.unreachable().record(goal.key, goal.map_name, [(goal.x, goal.y)], owner.clock, 'GOLDENROD_CITY')

    bicycle = pick('EVENT_GOT_BICYCLE', 'EVENT_MADE_WHITNEY_CRY')
    assert bicycle.key == 'bicycle'
    no_route(bicycle)
    plain = pick('EVENT_GOT_BICYCLE', 'EVENT_MADE_WHITNEY_CRY')
    assert plain.key == 'plain'
    # Whitney's badge opens every step after hers, so with both stood down the story keeps its own step.
    no_route(plain)
    assert pick('EVENT_GOT_BICYCLE', 'EVENT_MADE_WHITNEY_CRY').key == 'plain'
    # Flash is for viewers, and Elm's egg does not need it.
    flash = pick('EVENT_GOT_HM05_FLASH', 'EVENT_GOT_TOGEPI_EGG_FROM_ELMS_AIDE', badges=1, place='VIOLET_CITY')
    assert flash.key == 'flash'
    no_route(flash)
    assert pick('EVENT_GOT_HM05_FLASH', 'EVENT_GOT_TOGEPI_EGG_FROM_ELMS_AIDE', badges=1, place='VIOLET_CITY').key == 'togepi'
    # Kanto's first four gyms open in any order, and with all four stood down the story keeps the first.
    kanto = lambda: pick('EVENT_RED_IN_MT_SILVER', badges=0xFF, place='VERMILION_CITY', champion=1).key
    assert kanto() == 'surge'
    for gym, after in [('surge', 'sabrina'), ('sabrina', 'erika'), ('erika', 'janine'), ('janine', 'surge')]:
        no_route(owner.story_step(None, gym, gym))
        assert kanto() == after


def test_a_walled_story_step_waits_for_the_story_to_move(real_data):
    """Once the story moved on past the loan on that Silver save, the bike shop walk still failed 7 times between
    frames 155,164 and 319,604, each time its wait ran out. Only clearing the Radio Tower moves the Rockets. A
    story step whose walk found no route now also waits until the story notes another milestone."""
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.policy.state import Goal
    owner = Policy(real_data, starter='cyndaquil')
    owner.completed['ice_path'] = 1
    owner.person = lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 0, 0)
    gyarados = SimpleNamespace(moves=[57], species=130, level=50, hp=1, max_hp=1, status=0, egg=False)

    def pick(*unset):
        state = SimpleNamespace(frame=100, badges=3, party=[gyarados], map=real_data.map_ids['GOLDENROD_CITY'], x=0,
                                y=0, farfetchd_position=None, hall_of_fame_count=0, objects=(),
                                event=lambda flag: flag not in unset)
        owner.decisions += 1
        owner.goal = owner.story(state, SimpleNamespace(byte=lambda name: 2))
        return owner.goal.key

    before = ('EVENT_GOT_BICYCLE', 'EVENT_MADE_WHITNEY_CRY', 'EVENT_FOUGHT_SUDOWOODO')
    assert pick(*before) == 'bicycle'
    owner.no_route(SimpleNamespace(map_name='GOLDENROD_CITY'))
    owner.clock += 10 ** 6
    assert pick(*before) == 'plain'
    # The story notes a milestone, here Sudowoodo, and the walk is tried again.
    assert pick('EVENT_GOT_BICYCLE', 'EVENT_MADE_WHITNEY_CRY') == 'bicycle'


def test_the_bicycle_waits_until_the_story_walks_through_goldenrod(real_data):
    """From a Champion save in New Bark Town the loan went before Elm's ticket. The run walked to Goldenrod for it,
    back to New Bark for the ticket, then to Goldenrod again for the Radio Card. Crystal reached Kanto after about
    88,000 frames instead of about 56,000. The loan now waits until the story's own walk reaches Goldenrod City."""
    owner = owner_of(real_data)
    owner.completed['ice_path'] = 1
    gyarados = SimpleNamespace(moves=[57], species=130, level=50, hp=1, max_hp=1, status=0, egg=False)

    # Every Johto badge and a Hall of Fame entry, before the S.S. Aqua.
    def pick(place, *unset, radio_card=False):
        unset = unset + ('EVENT_FAST_SHIP_FIRST_TIME',)
        owner.decisions += 1
        state = SimpleNamespace(frame=100, badges=0xFF, party=[gyarados], map=real_data.map_ids[place], x=0, y=0,
                                farfetchd_position=None, hall_of_fame_count=1, event=lambda flag: flag not in unset)
        mem = SimpleNamespace(byte=lambda name: 2 if radio_card else 0)
        return owner.story(state, mem).key

    assert pick('NEW_BARK_TOWN', 'EVENT_GOT_BICYCLE', 'EVENT_GOT_SS_TICKET_FROM_ELM') == 'ticket'
    # The Radio Card is in Goldenrod's Radio Tower, so the loan comes on that walk.
    assert pick('NEW_BARK_TOWN', 'EVENT_GOT_BICYCLE') == 'bicycle'
    assert pick('GOLDENROD_CITY', 'EVENT_GOT_BICYCLE') == 'bicycle'
    # The walk to Olivine's port stays out of Goldenrod, so the ship goes first.
    assert pick('ECRUTEAK_CITY', 'EVENT_GOT_BICYCLE', radio_card=True) == 'board_ship'
    assert 'bicycle' not in owner.completed


def test_a_register_task_rebuilt_after_the_register_ends_without_the_pack(monkeypatch):
    register(monkeypatch, BIKE)
    mem = SimpleNamespace(memory=None, data=SimpleNamespace(game='gold'))
    task = Register(BIKE)
    assert task.step(at(), mem) is None and getattr(task, 'machine', None) is None
