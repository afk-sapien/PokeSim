"""A trade with Red, Blue or Yellow from a nearly full PC swaps the members the Time Capsule refuses for boxed ones it
accepts, and the team comes back the same way."""
from types import SimpleNamespace

import pytest

from pokesim.gen2 import preparation, teams, timecapsule
from pokesim.gen2.menus import ChangeBox, Storage
from pokesim.gen2.policy import Goal, Policy
from tests.game_data import gen2_game

# Chikorita, which no older game knows, and Pidgey.
REFUSED, KNOWN = 152, 16
CENTER = (9, 1)


@pytest.fixture(scope='module')
def data():
    return gen2_game('crystal')


def mon(number, species):
    return SimpleNamespace(species=species, hp=40, egg=False, status=0, moves=(33,), held_item=0, trainer_id=number,
                           dvs=(number % 16, 0, 0, 0, 0), level=50, box=None, position=None, name=number)


class Game:
    """A party and two full boxes but for ``free`` places. ``play`` does what a PC menu does on the cartridge."""

    def __init__(self, data, monkeypatch, *, refused, size, free):
        self.party = [mon(i, REFUSED if i < refused else KNOWN) for i in range(size)]
        self.boxes = [[mon(100 + i, KNOWN if i % 4 == 0 else REFUSED) for i in range(20 - free)],
                      [mon(200 + i, KNOWN) for i in range(20)]]
        self.active, self.operations = 0, []
        self.team = [teams.key(member) for member in self.party]
        self.traded = self.boxes[1][7]
        self.data, self.center = data, data.map_ids['PEWTER_POKECENTER_1F']
        monkeypatch.setattr(preparation, 'update_world', lambda *args: None)
        monkeypatch.setattr(preparation, 'current_screen', lambda *args: 'overworld')
        monkeypatch.setattr(preparation, 'Memory', lambda *args: SimpleNamespace(
            byte=lambda name: 4 if name == 'wPlayerDirection' else 0))
        monkeypatch.setattr(timecapsule, 'compatible', lambda member, data: member.species == KNOWN)
        monkeypatch.setattr(preparation, 'selected', self.selected)
        monkeypatch.setattr(preparation.Preparation, 'kept_take', lambda self, snapshot, slot: None)

    def selected(self, snapshot, *args):
        if self.traded in self.party:
            return 'party', self.party.index(self.traded), self.traded
        return 'box', self.traded.position, self.traded

    def snapshot(self):
        for number, box in enumerate(self.boxes):
            for position, member in enumerate(box):
                member.box, member.position = number, position
        return SimpleNamespace(in_battle=False, map=self.center, x=9, y=2, text='', tiles=[''] * 18, badges=0,
                               party=tuple(self.party), stored=tuple(member for box in self.boxes for member in box),
                               active_box=self.active, box_counts=tuple(map(len, self.boxes)))

    def play(self, menu):
        self.operations.append(menu)
        if isinstance(menu, ChangeBox):
            self.active = menu.box
        elif menu.operation == 'DEPOSIT':
            assert len(self.party) > 1 and len(self.boxes[self.active]) < 20
            self.boxes[self.active].append(self.party.pop(menu.slot))
        else:
            assert len(self.party) < 6
            self.party.append(self.boxes[self.active].pop(menu.slot))

    def trade_spare(self, *args):
        return None

    def prepare(self, steps=60):
        """Play the preparation for ``steps`` menus and say whether the party went upstairs."""
        policy = SimpleNamespace(
            in_league=lambda snapshot: False, mode=None, menu=None,
            walk=lambda snapshot, memory, path: SimpleNamespace(button='upstairs'),
            trade_spare=self.trade_spare,
            nav=SimpleNamespace(observe=lambda snapshot: None, collision=lambda *args: [],
                                toward=lambda snapshot, target, points, memory, surf=False:
                                [] if target == self.center else ['walk'],
                                regions=SimpleNamespace(observe=lambda *args: None)))
        emu = SimpleNamespace(policy=policy, data=self.data, frame=0, pb=SimpleNamespace(memory={}),
                              store=SimpleNamespace(set=lambda *args: None, trade_preferences=dict))
        controller = preparation.Preparation(emu, {'started_frame': 0, 'trade_key': 'k', 'time_capsule': True,
                                                   'original_party': self.team})
        controller.center = (self.center, CENTER)
        for _ in range(200):
            if controller.advance(self.snapshot()).button == 'upstairs':
                return True
            self.play(controller.menu)
            controller.menu = None
            if len(self.operations) >= steps:
                return False
        raise AssertionError('The preparation never ended')

    def restore(self):
        policy = Policy(self.data, seed=1, starter='cyndaquil')
        policy.storage_goal = lambda snapshot: Goal('pc', 'PC', 'PEWTER_POKECENTER_1F', *CENTER, 'up')
        for _ in range(200):
            policy.goal = teams.assemble(policy, self.snapshot(), self.team, Goal, 'Restore')
            if policy.goal is None:
                return
            assert teams.arrive(policy, self.snapshot()) == 'a'
            self.play(policy.menu)
        raise AssertionError('The team never came back')


def everyone(game):
    return sorted(member.name for member in [*game.party, *game.boxes[0], *game.boxes[1]])


@pytest.mark.parametrize('refused, size, free', [(1, 6, 1), (3, 6, 1), (6, 6, 1), (6, 6, 9), (4, 5, 0)])
def test_one_free_place_is_enough_for_any_team(data, monkeypatch, refused, size, free):
    game = Game(data, monkeypatch, refused=refused, size=size, free=free)
    before = everyone(game)
    assert game.prepare()
    assert game.traded in game.party and {member.species for member in game.party} == {KNOWN}
    assert everyone(game) == before
    if free >= refused:
        # With room for them all nobody else comes along.
        assert sum(menu.operation == 'WITHDRAW' for menu in game.operations if isinstance(menu, Storage)) == 1
    # Another Pokémon arrives in the slot of the traded one and goes to the PC.
    game.party[game.party.index(game.traded)] = mon(999, KNOWN)
    game.restore()
    assert sorted(map(teams.key, game.party)) == sorted(game.team)
    assert sum(map(len, game.boxes)) == 40 - free


@pytest.mark.parametrize('spare', [None, 'traded', 'other'])
@pytest.mark.parametrize('refused, size, free, guests, fits', [
    (2, 6, 1, 0, True), (3, 6, 1, 0, False), (3, 6, 1, 1, True), (2, 6, 0, 0, False), (1, 5, 0, 0, True), (2, 5, 0, 0, False)])
def test_the_room_question_says_what_the_preparation_can_do(data, monkeypatch, refused, size, free, guests, fits, spare):
    """The traded one counts as a guest, and never as a spare."""
    from pokesim.gen2 import ledger, release, trading
    game = Game(data, monkeypatch, refused=refused, size=size, free=free)
    for member in [member for box in game.boxes for member in box if member is not game.traded][guests:]:
        member.species = REFUSED
    other = game.boxes[0][-1]
    gone = {None: None, 'traded': game.traded, 'other': other}[spare]
    monkeypatch.setattr(trading, 'compatible', timecapsule.compatible)
    monkeypatch.setattr(trading, 'may_go', lambda row: True)
    snapshot = game.snapshot()
    rated = [SimpleNamespace(entry=SimpleNamespace(slot=(gone.box, gone.position)))] if gone else []
    room = trading.capsule_room(snapshot, data, rated)((game.traded.box, game.traded.position))
    assert room is (fits or spare == 'other' and free + 1 + guests + 1 >= refused)
    # The spare the PC lets go, unless it is the traded one.
    spares = [other] if spare == 'other' else []
    monkeypatch.setattr(release, 'may_release', lambda *args: True)
    monkeypatch.setattr(ledger, 'release_task', lambda snapshot, mon: mon)
    monkeypatch.setattr(game, 'play', lambda menu, play=game.play: game.boxes[menu.box].remove(menu) if menu is other else play(menu))
    monkeypatch.setattr(game, 'trade_spare', lambda *args: spares.pop() if spares else None)
    if room:
        assert game.prepare()
    else:
        with pytest.raises(ValueError, match='Every PC box is full'):
            game.prepare()


@pytest.mark.parametrize('steps', range(1, 14))
def test_the_team_comes_back_from_every_step_of_a_called_off_preparation(data, monkeypatch, steps):
    game = Game(data, monkeypatch, refused=6, size=6, free=1)
    before = everyone(game)
    game.prepare(steps)
    game.restore()
    assert sorted(map(teams.key, game.party)) == sorted(game.team) and everyone(game) == before


def test_a_twin_of_a_team_member_stays_in_its_box(data, monkeypatch):
    game = Game(data, monkeypatch, refused=3, size=6, free=1)
    twin = game.boxes[0][0]
    twin.trainer_id, twin.dvs = game.party[5].trainer_id, game.party[5].dvs
    assert game.prepare() and twin not in game.party


def test_a_full_pc_and_a_full_party_still_need_a_spare(data, monkeypatch):
    game = Game(data, monkeypatch, refused=3, size=6, free=0)
    with pytest.raises(ValueError, match='Every PC box is full'):
        game.prepare()
