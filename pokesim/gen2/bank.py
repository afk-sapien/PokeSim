"""Savings from Mom, who puts a part of each prize by in Gold, Silver and Crystal."""
from dataclasses import dataclass

from pokecore.gen2.state import read_player

from .gamecorner import IDLE_STEPS, VENDOR_STEPS, choose, watch
from .red import LEAGUE_WON, REST
from .standdown import rung_key, stand_down, standing_down

RUNG, KEY, LABEL = 'mom', 'collection_mom', 'Picking up savings from Mom'
# Left in the wallet on top of what the work needs. A lost battle halves the wallet, so the rest stays with Mom.
RESERVE = 30000
WALLET_CAP = 999999
# A visit that brought nothing after this many talks or decisions rests.
TRIES = 3
VISIT_DECISIONS = 8000


def savings(policy, snapshot, wallet):
    """The money to take so the wallet holds ``wallet`` and the reserve, or 0 when Mom has too little or the visit
    rests."""
    short, memory = wallet - snapshot.money, getattr(policy, 'memory', None)
    if short <= 0 or memory is None or standing_down(policy, rung_key(RUNG)):
        return 0
    held = read_player(memory, policy.data.game)['moms_money']
    # Whole thousands are quicker to type.
    return min((short + RESERVE + 999) // 1000 * 1000, held, WALLET_CAP - snapshot.money) if held >= short else 0


def asked(policy, snapshot, wallet):
    """``savings``, or 0 while the League should earn the money: its last win is a week old, and only a win brings Red back
    to Mt. Silver. Every job short of money asks here."""
    from .collection import funding_closed
    amount = savings(policy, snapshot, wallet)
    league = amount and 'red' in policy.completed and not standing_down(policy, LEAGUE_WON, REST)
    return 0 if league and not funding_closed(policy, snapshot) else amount


def journey(policy, snapshot, Goal, wallet):
    """The visit home that brings the wallet to ``wallet``, or None."""
    state, amount = policy.collection, asked(policy, snapshot, wallet)
    visit = state.pop('mom', None)
    if not amount:
        return None
    visit = visit or {'started': policy.decisions, 'tries': 0}
    if visit['tries'] >= TRIES or policy.decisions - visit['started'] > VISIT_DECISIONS:
        stand_down(policy, rung_key(RUNG))
        return None
    state['mom'] = {**visit, 'amount': amount}
    return policy.person(snapshot, KEY, LABEL, 'PLAYERS_HOUSE_1F', 'MomScript')


def arrive(policy, snapshot):
    visit = policy.collection.get('mom')
    if policy.goal.key != KEY or visit is None:
        return None
    visit['tries'] += 1
    policy.menu = Savings(visit['amount'], snapshot.money)
    return 'a'


@dataclass
class Savings:
    """Take ``amount`` out of Mom's bank. A menu it does not know gets B, so no money goes in and she saves as before."""
    amount: int
    wallet: int
    talking: bool = False
    # The amount on the screen since the last press, or empty.
    typed: str = ''
    steps: int = 0
    idle: int = 0
    mark: str = ''
    failure: str = ''

    def step(self, snapshot, mem):
        rows, text = snapshot.tiles, snapshot.text
        if watch(self, (snapshot.money, text), IDLE_STEPS, VENDOR_STEPS):
            return None
        box = '┌' in rows[12]
        if self.talking and not (box or snapshot.script_running):
            return None
        self.talking |= box
        if snapshot.money > self.wallet:
            return 'b'
        if 'WITHDRAW' in text:
            return self.type(next(row for row in rows if 'WITHDRAW' in row).split('¥')[1][:6])
        if 'YES' in text and 'your money?' in text:
            return choose(rows, 'YES', exact=True) or 'b'
        if 'GET' in text and 'CHANGE' in text:
            return choose(rows, 'GET', exact=True) or 'b'
        return 'b' if any('┌' in row or '▶' in row for row in rows[:12]) else 'a'

    def type(self, shown):
        """The press that brings the amount closer. The digit under the cursor blinks, which tells where it is."""
        wanted = f'{self.amount:06d}'
        if shown == wanted:
            return 'a'
        if ' ' not in shown:
            self.typed = shown
        if ' ' not in shown or not self.typed:
            return 'wait'
        at, typed, self.typed = shown.index(' '), self.typed, ''
        if typed[at] != wanted[at]:
            return 'up' if typed[at] < wanted[at] else 'down'
        return 'left' if next(i for i in range(6) if typed[i] != wanted[i]) < at else 'right'
