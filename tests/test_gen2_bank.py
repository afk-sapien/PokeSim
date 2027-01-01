"""Money a job waits for comes from Mom's savings in the week after a League win. Otherwise, or when she has too little, the
League runs for it."""
from dataclasses import asdict, dataclass
import json
from types import SimpleNamespace

import pytest

from pokesim.gen2 import bank, collection, journal, red
from pokesim.gen2.bank import RESERVE, Savings
from pokesim.gen2.collection import journey
from pokesim.gen2.gamecorner import journey as prizes
from pokesim.gen2.policy import Goal
from pokesim.gen2.red import LEAGUE_WON, WEEK
from pokesim.gen2.standdown import rung_key, stand_down, standing_down
from test_gen2_less_waiting import clock
from test_gen2_long_term_hunts import finished  # noqa: F401
from test_gen2_red_funding import journey as red_journey, make
from tests.game_data import gen2_game

BOX = ('┌' + '─' * 18 + '┐', '└' + '─' * 18 + '┘')
SAVE, GET = 'SAVE', 'GET'


@pytest.fixture(scope='module')
def real_data():
    return gen2_game('gold')


@pytest.fixture
def held(monkeypatch):
    """What Mom holds, to be set by the test."""
    row = {'moms_money': 0}
    monkeypatch.setattr(bank, 'read_player', lambda *args: row)
    return row


class Blank:
    """A cartridge whose memory is all zeros."""
    def __getitem__(self, key):
        place = key[-1] if isinstance(key, tuple) else key
        return bytes(place.stop - place.start) if isinstance(place, slice) else 0


class Mom:
    """The bank as the cartridge draws it. The digit under the cursor blinks, and the dial starts at the last one."""
    MENU = (GET, SAVE, 'CHANGE', 'CANCEL')

    def __init__(self, wallet, held, page='hello'):
        self.wallet, self.held, self.page = wallet, held, page
        self.cursor, self.digit, self.dial, self.time, self.setting = 0, 5, 0, 0, 'as before'

    @property
    def open(self):
        return self.page != 'closed'

    def snapshot(self):
        self.time += 1
        rows = [' ' * 20] * 18
        words = {'hello': ('Hi! Welcome home!', ''), 'ask': ('Or is this about', 'your money?'),
                 'menu': ('What do you want', 'to do?'), 'dial': ('How much do you', 'want to take?'),
                 'bye': ('Just do what', 'you can.'), 'taken': ('Here you go!', ''), 'setting': ('Do you want to', 'save some money?'),
                 'deposit': ('How much do you', 'want to save?')}
        if self.open:
            rows[12], rows[17] = BOX
            first, second = words[self.page]
            rows[14], rows[16] = f'│{first:18}│', f'│{second:18}│'
        if self.page in ('ask', 'setting'):
            rows[7], rows[11] = ' ' * 14 + '┌────┐', ' ' * 14 + '└────┘'
            rows[8], rows[10] = (' ' * 14 + '│' + ('▶' if self.cursor == i else ' ') + f'{word:3}│'
                                 for i, word in enumerate(('YES', 'NO')))
        if self.page == 'menu':
            rows[0], rows[10] = '┌─────────┐' + ' ' * 9, '└─────────┘' + ' ' * 9
            for i, word in enumerate(self.MENU):
                rows[2 + 2 * i] = '│' + ('▶' if self.cursor == i else ' ') + f'{word:8}│' + ' ' * 9
        if self.page in ('dial', 'deposit'):
            rows[0], rows[7] = BOX
            shown = list(f'{self.dial:06d}')
            if self.time % 3 == 0:
                shown[self.digit] = ' '
            label = 'WITHDRAW' if self.page == 'dial' else 'DEPOSIT '
            rows[2], rows[4] = f'│SAVED      ¥{self.held:>6}│', f'│HELD       ¥{self.wallet:>6}│'
            rows[6] = f'│{label}   ¥{"".join(shown)}│'
        return SimpleNamespace(tiles=tuple(rows), text='\n'.join(rows), money=self.wallet, script_running=self.open)

    def press(self, button):
        if button == 'wait':
            return
        if self.page in ('dial', 'deposit') and button in ('up', 'down', 'left', 'right'):
            unit = 10 ** (5 - self.digit)
            self.dial = min(999999, max(0, self.dial + {'up': unit, 'down': -unit}.get(button, 0)))
            self.digit = min(5, max(0, self.digit + {'left': -1, 'right': 1}.get(button, 0)))
        elif button in ('up', 'down'):
            self.cursor += 1 if button == 'down' else -1
        elif self.page == 'hello':
            self.page, self.cursor = 'ask', 0
        elif self.page in ('bye', 'taken'):
            self.page = 'closed'
        elif button == 'b':
            self.page = 'bye'
        elif self.page == 'ask':
            self.page, self.cursor = ('menu' if self.cursor == 0 else 'bye'), 0
        elif self.page == 'setting':
            self.setting, self.page = self.cursor, 'bye'
        elif self.page == 'menu':
            self.page = {GET: 'dial', SAVE: 'deposit', 'CHANGE': 'setting', 'CANCEL': 'bye'}[self.MENU[self.cursor]]
        elif self.page == 'dial':
            fits = 0 < self.dial <= self.held
            self.page = 'taken' if fits else 'bye'
            if fits:
                self.wallet, self.held = self.wallet + self.dial, self.held - self.dial
        elif self.page == 'deposit':
            self.wallet, self.held, self.page = self.wallet - self.dial, self.held + self.dial, 'taken'


def visit(mom, menu, steps=400):
    for _ in range(steps):
        button = menu.step(mom.snapshot(), None)
        if button is None:
            return
        mom.press(button)
        menu = Savings(**json.loads(json.dumps(asdict(menu))))
    pytest.fail('the visit never ended')


@pytest.mark.parametrize('amount', [46000, 999999, 100, 90909])
def test_the_visit_takes_the_amount_and_the_two_sums_add_up(amount):
    mom = Mom(551, 999999)
    visit(mom, Savings(amount, 551))
    assert (mom.wallet, mom.held, mom.page) == (551 + amount, 999999 - amount, 'closed')


@pytest.mark.parametrize('page, cursor', [('deposit', 0), ('setting', 0), ('menu', 1), ('menu', 2), ('menu', 3)])
def test_from_any_screen_of_hers_no_money_goes_in_and_her_setting_stays(page, cursor):
    mom = Mom(20000, 80000, page)
    mom.cursor, mom.dial = cursor, 5000
    visit(mom, Savings(30000, 20000))
    assert mom.setting == 'as before' and mom.wallet in (20000, 50000) and mom.wallet + mom.held == 100000


def test_a_talk_that_brings_nothing_ends_and_one_that_never_moves_fails():
    mom = Mom(0, 10)
    visit(mom, Savings(30000, 0))
    assert not mom.open and (mom.wallet, mom.held) == (0, 10)
    menu, still = Savings(1000, 0), Mom(0, 5000).snapshot()
    assert any(menu.step(still, None) is None for _ in range(200)) and menu.failure


def broke(finished, won=0):  # noqa: F811
    """A game short of ball money ``won`` frames after its last League win."""
    policy, state, _ = finished
    state.pockets, state.money = {'balls': []}, 551
    policy.memory = Blank()
    stand_down(policy, LEAGUE_WON)
    policy.clock += won
    return policy, state


@pytest.mark.parametrize('won, key', [(WEEK - 1, bank.KEY), (WEEK, 'funds_will')])
def test_the_league_earns_the_money_once_its_last_win_is_a_week_old(finished, held, won, key):  # noqa: F811
    policy, state = broke(finished, won)
    held['moms_money'] = 999999
    assert journey(policy, state, clock(), Goal).key == key
    assert ('funding' in policy.collection) == (key == 'funds_will')


def test_a_save_that_never_noted_a_win_runs_once_and_only_for_money(finished, held):  # noqa: F811
    policy, state, _ = finished
    policy.memory, held['moms_money'] = Blank(), 999999
    assert journey(policy, state, clock(), Goal).key == 'postgame_shiny' and 'funding' not in policy.collection
    policy.clock += 3600
    state.pockets, state.money = {'balls': []}, 551
    assert journey(policy, state, clock(), Goal).key == 'funds_will'


def test_mom_pays_while_the_team_may_not_enter_the_league(finished, held, monkeypatch):  # noqa: F811
    policy, state = broke(finished, 2 * WEEK)
    held['moms_money'] = 999999
    monkeypatch.setattr(collection, 'funding_closed', lambda *args: True)
    assert journey(policy, state, clock(), Goal).key == bank.KEY


def test_a_league_win_is_noted_once_in_the_hall_of_fame_and_comes_back_from_a_save(real_data):
    from pokesim.gen2.policy import Policy
    from pokesim.planning.monitor import Monitor
    policy = Policy(real_data, starter='cyndaquil')
    since = lambda policy: Monitor(policy.monitor_tables).since(LEAGUE_WON)  # noqa: E731
    at = lambda name: SimpleNamespace(map=real_data.map_ids[name], in_battle=0)  # noqa: E731
    policy.clock = 5000
    red.observe(policy, at('LANCES_ROOM'), None)
    assert since(policy) is None
    red.observe(policy, at('HALL_OF_FAME'), None)
    policy.clock += 600
    red.observe(policy, at('HALL_OF_FAME'), None)
    assert since(policy) == 5000
    # A second win within the week starts the week anew.
    policy.clock += WEEK // 2
    red.observe(policy, at('HALL_OF_FAME'), None)
    assert since(policy) == 5600 + WEEK // 2
    loaded = Policy(real_data, starter='cyndaquil')
    loaded.clock = policy.clock
    loaded.load_state_dict(json.loads(json.dumps(policy.state_dict())))
    assert since(loaded) == since(policy)


@pytest.mark.parametrize('foe, result, closed', [('red', 0, True), ('red', 1, False), ('blue', 0, False)])
def test_the_fight_with_red_closes_when_it_is_won_and_not_after_the_credits(real_data, foe, result, closed):
    from pokesim.gen2.policy import Policy
    from pokesim.gen2.readiness import CLASSES
    policy = Policy(real_data, starter='cyndaquil')
    asked = []
    mem = SimpleNamespace(byte=lambda name: asked.append(name) or result)
    fight = SimpleNamespace(frame=90, map=1, in_battle=2, trainer_class=CLASSES[foe], enemy_species=25, enemy_level=81)
    after = SimpleNamespace(frame=100, map=1, in_battle=0)
    policy.last_battle.observe(fight)
    policy.battle_began = 90
    red.note_win(policy, fight, mem)
    assert 'red' not in policy.completed and not asked
    red.note_win(policy, after, mem)
    assert policy.completed.get('red') == (100 if closed else None)
    # A result left over from an earlier battle says nothing later.
    policy.completed, policy.battle_began, result = {}, None, 0
    red.note_win(policy, after, mem)
    assert 'red' not in policy.completed


@pytest.mark.parametrize('won, asked', [(WEEK - 1, True), (WEEK, False)])
def test_coins_for_a_prize_follow_the_same_rule(finished, held, monkeypatch, won, asked):  # noqa: F811
    policy, state = broke(finished, won)
    monkeypatch.setattr(collection, 'funding_closed', lambda *args: False)
    held['moms_money'] = 999999
    state.items, state.coins, state.owned = ((policy.data.items['COIN_CASE'], 1),), 0, frozenset({249, 250, 245})
    assert prizes(policy, state, Goal) is None and policy.collection['prize']
    assert ('funding' not in policy.collection) == asked


def test_savings_go_before_a_league_run(finished, held):  # noqa: F811
    policy, state = broke(finished)
    held['moms_money'] = 999999
    goal = journey(policy, state, clock(), Goal)
    assert (goal.key, goal.label, goal.map_name) == (bank.KEY, 'Picking up savings from Mom', 'PLAYERS_HOUSE_1F')
    assert 'funding' not in policy.collection and policy.collection['phase'] == 'mom'
    # What five balls cost and the reserve, in whole thousands.
    wallet = collection.money_short(policy, state)[0]
    assert wallet + RESERVE <= state.money + policy.collection['mom']['amount'] < wallet + RESERVE + 1000
    policy.goal = goal
    assert collection.arrive(policy, state) == 'a' and policy.menu == Savings(policy.collection['mom']['amount'], 551)
    # With the money in the wallet the work goes on, and the next visit counts its tries anew.
    state.money += policy.collection['mom']['amount']
    assert journey(policy, state, clock(), Goal).key != bank.KEY and 'mom' not in policy.collection


@pytest.mark.parametrize('savings', [0, 1000])
def test_the_league_runs_when_mom_has_too_little(finished, held, savings):  # noqa: F811
    policy, state = broke(finished)
    held['moms_money'] = savings
    assert journey(policy, state, clock(), Goal).key == 'funds_will' and policy.collection['funding'] == 181


def test_a_visit_that_brings_nothing_rests_and_the_league_runs(finished, held):  # noqa: F811
    policy, state = broke(finished)
    held['moms_money'] = 999999
    for _ in range(bank.TRIES):
        policy.goal = journey(policy, state, clock(), Goal)
        assert policy.goal.key == bank.KEY and collection.arrive(policy, state) == 'a'
    assert journey(policy, state, clock(), Goal).key == 'funds_will'
    assert standing_down(policy, rung_key(bank.RUNG))


def test_a_visit_never_reached_rests_too(finished, held):  # noqa: F811
    policy, state = broke(finished)
    held['moms_money'] = 999999
    assert journey(policy, state, clock(), Goal).key == bank.KEY
    policy.decisions += bank.VISIT_DECISIONS + 1
    assert journey(policy, state, clock(), Goal).key == 'funds_will'


def test_savings_restock_the_potions_before_red(held, monkeypatch):
    held['moms_money'] = 999999
    policy, snapshot = make(money=3, items=[])
    policy.decisions, policy.memory, policy.data.game = 0, Blank(), 'gold'
    monkeypatch.setattr(bank, 'standing_down', lambda *args: False)
    assert red_journey(policy, snapshot) == bank.KEY and 'funding' not in policy.collection
    held['moms_money'] = 100
    assert red_journey(policy, snapshot) == 'funds_will'


def test_the_wallet_never_goes_past_what_it_can_hold(held):
    policy = SimpleNamespace(memory=Blank(), data=SimpleNamespace(game='gold'), monitor_tables={}, clock=0)
    held['moms_money'] = 999999
    assert bank.savings(policy, SimpleNamespace(money=990000), 999999) == 9999
    held['moms_money'] = 12345
    assert bank.savings(policy, SimpleNamespace(money=0), 6000) == 12345


def test_the_visit_writes_one_journal_line():
    row = lambda kind, title, **fields: (kind, title)  # noqa: E731
    before, after = SimpleNamespace(money=551), SimpleNamespace(money=46551)
    assert journal.savings(Savings(46000, 551), before, after, row) == [('money', 'Picked up $46,000 of savings from Mom')]
    assert journal.savings(Savings(46000, 551), after, after, row) == []
    assert journal.savings(None, before, after, row) == []


@pytest.mark.parametrize('index, x', [(2, 2), (3, 7), (4, 0)])
def test_the_walk_goes_to_the_mom_who_is_in_the_room(real_data, index, x):
    from pokesim.gen2.policy import Policy

    @dataclass
    class Room:
        objects: tuple
        map: int = real_data.map_ids['PLAYERS_HOUSE_1F']
        x: int = 5
        y: int = 5
        badges: int = 65535
        party: tuple = ()

        def event(self, name):
            return name == 'EVENT_PLAYERS_HOUSE_MOM_1'
    policy = Policy(real_data, starter='cyndaquil')
    spot = real_data.maps[Room.map]['objects'][index - 1]
    room = Room(((index, x, spot['y']),))
    goal = policy.person(room, bank.KEY, bank.LABEL, 'PLAYERS_HOUSE_1F', 'MomScript')
    assert abs(goal.x - x) + abs(goal.y - spot['y']) == 1


def test_a_save_keeps_the_visit_and_its_menu(real_data):
    from pokesim.gen2.policy import Policy
    saved, loaded = Policy(real_data, starter='cyndaquil'), Policy(real_data, starter='cyndaquil')
    saved.menu, saved.collection['mom'] = Savings(46000, 551, typed='040000'), {'started': 5, 'tries': 1, 'amount': 46000}
    loaded.load_state_dict(json.loads(json.dumps(saved.state_dict())))
    assert loaded.menu == saved.menu and loaded.collection['mom'] == saved.collection['mom']


def test_a_visit_that_rests_takes_nothing(finished, held):  # noqa: F811
    policy, state = broke(finished)
    held['moms_money'] = 999999
    assert bank.savings(policy, state, 6000)
    stand_down(policy, rung_key(bank.RUNG))
    assert bank.savings(policy, state, 6000) == 0
