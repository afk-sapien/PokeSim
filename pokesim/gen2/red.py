"""Red on Mt. Silver once more, for the watchers. Each League win puts Red back there, and the story needs only the first
win (kanto.journey)."""
from dataclasses import replace

from .. import story
from ..planning.boss import kit_floor
from ..planning.monitor import Backoff
from ..planning.readiness import matched
from ..planning.stance import TRAVEL
from .ledger import boss_kit, held_money, kit_state, price
from .readiness import CLASSES
from .standdown import stand_down, standing_down

HOUR = 60 * 3600
WEEK = 7 * 24 * HOUR
# The stand-downs after any battle with Red and after a lost one.
FOUGHT, LOST = 'red', 'red:lost'
# Kept like a stand-down, since a reload keeps those: no League run for money while the last win is fresh (bank.asked).
LEAGUE_WON = 'league won'
REST, LOST_REST = Backoff(WEEK), Backoff(4 * WEEK)
# The climb and the battle.
FRAMES = 12 * 3600


def observe(policy, snapshot, lost):
    """Called on every step. ``lost`` is the battle a blackout just lost, or None. The rest starts with the battle, so a
    reload cannot bring Red back early. The Hall of Fame is only entered by a League win, which counts once an hour."""
    red = CLASSES['red']
    if snapshot.map == policy.data.map_ids['HALL_OF_FAME'] and not standing_down(policy, LEAGUE_WON, Backoff(HOUR)):
        stand_down(policy, LEAGUE_WON, REST)
    if snapshot.in_battle == 2 and snapshot.trainer_class == red and policy.battle_began is None:
        stand_down(policy, FOUGHT, REST)
    if lost is not None and lost.trainer_class == red:
        stand_down(policy, LOST, LOST_REST)


def note_win(policy, snapshot, mem):
    """Close the story's fight with Red on the step his battle ends. His event flag is only set after the credits. The
    cartridge's own result is asked, since a lost battle also ends before the party shows as fainted. Its top two bits
    tell of a catch."""
    fought = policy.last_battle.battle
    if (policy.battle_began is not None and not snapshot.in_battle and fought is not None
            and fought.trainer_class == CLASSES['red'] and not mem.byte('wBattleResult') & 0x3F):
        policy.completed.setdefault('red', snapshot.frame)


def affordable(policy, snapshot):
    """Whether the purse buys the whole League kit, and what a loss would leave of the rest or Mom's savings still pay
    what wanted work needs."""
    from .bank import savings
    from .collection import money_short
    data = policy.data
    if snapshot.money - held_money(data, snapshot) < kit_floor(*kit_state(data, snapshot)):
        return False
    spent = sum(price(data, names[0]) * units for _, names, units in boss_kit(data, snapshot))
    poorer = replace(snapshot, money=(snapshot.money - spent) // 2)
    wallet, _ = money_short(policy, poorer)
    return not wallet or bool(savings(policy, poorer, wallet))


def journey(policy, snapshot, Goal):
    """The climb to Red while he is there and the team is ready, or None."""
    if (snapshot.event('EVENT_RED_IN_MT_SILVER') or standing_down(policy, FOUGHT, REST)
            or standing_down(policy, LOST, LOST_REST) or not matched(policy.matchup(snapshot)('red') or 0)
            or not affordable(policy, snapshot)):
        return None
    row = story.row(2, policy.data.game, 'red')
    # A trainee may lead, and wild battles on the climb would send it back to heal.
    goal = replace(policy.person(snapshot, 'red', 'Challenge Red again on Mt. Silver', row['map'], row['object']), kind=TRAVEL)
    return goal if policy.boss_training(snapshot, goal) is None else None
