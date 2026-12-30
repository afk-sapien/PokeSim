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

WEEK = 7 * 24 * 60 * 3600
# The stand-downs after any battle with Red and after a lost one.
FOUGHT, LOST = 'red', 'red:lost'
REST, LOST_REST = Backoff(WEEK), Backoff(4 * WEEK)
# The climb and the battle.
FRAMES = 12 * 3600


def observe(policy, snapshot, lost):
    """Called on every step. ``lost`` is the battle a blackout just lost, or None. The rest starts with the battle, so a
    reload cannot bring Red back early."""
    red = CLASSES['red']
    if snapshot.in_battle == 2 and snapshot.trainer_class == red and not standing_down(policy, FOUGHT, REST):
        stand_down(policy, FOUGHT, REST)
    if lost is not None and lost.trainer_class == red:
        stand_down(policy, LOST, LOST_REST)


def affordable(policy, snapshot, Goal):
    """Whether the purse buys the whole League kit, and what a loss would leave of the rest asks for no League run."""
    from .collection import draft, start_funding
    data = policy.data
    if snapshot.money - held_money(data, snapshot) < kit_floor(*kit_state(data, snapshot)):
        return False
    spent = sum(price(data, names[0]) * units for _, names, units in boss_kit(data, snapshot))
    poorer = replace(snapshot, money=(snapshot.money - spent) // 2)
    _, writes = draft(policy, lambda: start_funding(policy, poorer, Goal))
    return ('collection', 'funding') not in writes


def journey(policy, snapshot, Goal):
    """The climb to Red while he is there and the team is ready, or None."""
    if (snapshot.event('EVENT_RED_IN_MT_SILVER') or standing_down(policy, FOUGHT, REST)
            or standing_down(policy, LOST, LOST_REST) or not matched(policy.matchup(snapshot)('red') or 0)
            or not affordable(policy, snapshot, Goal)):
        return None
    row = story.row(2, policy.data.game, 'red')
    # A trainee may lead, and wild battles on the climb would send it back to heal.
    goal = replace(policy.person(snapshot, 'red', 'Challenge Red again on Mt. Silver', row['map'], row['object']), kind=TRAVEL)
    return goal if policy.boss_training(snapshot, goal) is None else None
