"""The rules around the bosses, one copy for both generations.

Maps are named by map id in Gen I and by map constant in Gen II. Every ``here`` uses the same form.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, NamedTuple

from .boss import UNREADY, Gate, healed_event, unready_event
from .losses import ace_slot, best_level, boss_trainer
from .readiness import Boss, band, judge, target, team
from .sights import DAY

LEAGUE = 'league'
# The monitor's table for the clock of the last run that only trained. A reload to an older save keeps it.
TRAINED = 'league_trained'


def trains(party, power, monitor, clock):
    """Whether a League run with no job may start: at most once a game day, and only when it trains a member. The best
    fighter leads, and the others may gain nothing, so that one must be below level 100."""
    # The pages ask too, and a read must not add the table.
    ace, last = ace_slot(party, power), (monitor.state.get(TRAINED) or {}).get('last')
    return ace is not None and party[ace].level < 100 and (last is None or clock - last >= DAY)


@dataclass(frozen=True)
class Row:
    """One boss in a generation's table.

    ``key`` names its losses. ``ace`` is the level of its ace when the cartridge gives none.
    ``training`` is one map or a tuple of them. ``badge`` is the badge bit that marks it won, 0 when the
    Hall of Fame does, or None when nothing does. ``floor`` is the level the best fighter trains to before
    any loss. ``scores`` holds what the scorer reads, one for a gym and one per League room, and is empty
    when no matchup rule judges it. ``aim`` makes a level gain count toward the matchup level even so.
    """
    key: str
    name: str
    ace: int
    training: object
    rooms: frozenset
    badge: int | None
    floor: int = 0
    scores: tuple = ()
    aim: bool = False

    @property
    def league(self):
        return self.key == LEAGUE


@dataclass(frozen=True)
class Table:
    """A generation's bosses in story order, and the settings that differ between generations.

    ``goals`` are the goal keys that end in a boss battle or lead into the League's. ``league`` are the
    maps inside the League. The boss check guards the boss goals whose title starts with ``challenge``,
    or all of them when it is None. ``partner`` gives a species' base HP, by which the League partner is
    chosen, or is None when the League takes no partner. ``rematch`` turns on the stamina and depth gate
    of a postgame League run, whose goal keys are ``rematches``.
    """
    generation: int
    rows: tuple
    goals: frozenset
    league: frozenset
    challenge: str | None = None
    partner: Callable[[int], int] | None = None
    rematch: bool = False
    rematches: frozenset = frozenset()

    def row(self, key):
        if key not in self.goals:
            return None
        key = boss_key(key)
        return next((row for row in self.rows if row.key == key), None)

    def room(self, here):
        return next((row for row in self.rows if here in row.rooms), None)

    @property
    def league_row(self):
        return next(row for row in self.rows if row.league)


class Training(NamedTuple):
    """Train before a goal. ``row`` is None for a story goal, and ``where`` is the map to train on."""
    row: Row | None
    verdict: object
    where: object


def boss_key(key):
    """The key a boss goal keeps its losses under."""
    return LEAGUE if key.startswith('league_') else key


def won(row, snapshot):
    if row.badge is None:
        return False
    if row.badge == 0:
        return bool(getattr(snapshot, 'hall_of_fame_count', 0))
    return bool(snapshot.badges & row.badge)


def next_row(table, snapshot):
    return next((row for row in table.rows if not won(row, snapshot)), None)


def plain(row, ace=None):
    """The boss ``row`` for the oracle, before the scores are read."""
    return Boss(row.key, row.ace if ace is None else ace(row), floor=row.floor,
                scores=(None,) * len(row.scores), league=row.league)


def readiness_target(table, snapshot, ace=None, losses=None):
    """The level a Pokémon's gain counts toward as progress (readiness.target), or None. Only the progress
    rows read it, not play."""
    row = next_row(table, snapshot)
    return None if row is None else row_target(row, ace, losses)


def row_target(row, ace=None, losses=None):
    boss = plain(row, ace)
    if row.aim and not boss.scores:
        boss = replace(boss, scores=(None,))
    return target(boss, losses is not None and row.key in losses.levels())


def top_level(snapshot):
    return max((mon.level for mon in getattr(snapshot, 'party', ()) if not getattr(mon, 'egg', False)), default=0)


def gain_band(table, snapshot, ace=None, losses=None):
    return band(readiness_target(table, snapshot, ace, losses), top_level(snapshot))


def boss(table, row, here, score, ace=None):
    inside = here in (table.league if row.league else row.rooms)
    return replace(plain(row, ace), scores=tuple(score(room) for room in row.scores), inside=inside)


def partner(party, base_hp):
    """The slot of the sturdy partner to train beside the strongest, or None.

    The partner is moved to the lead, so a choice that depended on party order would swap forever."""
    bulk = lambda i: (party[i].max_hp + party[i].attack, party[i].level, party[i].experience)
    # Ties go to the later partner, so that an identical twin already leading stays the one to train.
    strongest = max(range(len(party)), key=lambda i: (party[i].level, *bulk(i), i))
    candidates = [i for i, mon in enumerate(party) if i != strongest and base_hp(mon.species) >= 90]
    return max(candidates, key=lambda i: (bulk(i), -i)) if candidates else None


def training(table, snapshot, goal_key, here, power, losses, score, ace=None):
    """Training before the goal ``goal_key``, or None once the oracle finds the team ready.

    A story goal is judged only by the loss bar a loss on the way to it set. Inside the League nothing
    turns back."""
    if goal_key is None or losses is None or here in table.league:
        return None
    row = table.row(goal_key)
    if row is None and goal_key not in losses.levels():
        return None
    party = snapshot.party
    if row is None:
        verdict = judge(Boss(goal_key), team(party, power), losses)
        if verdict is None:
            return None
        ahead = next_row(table, snapshot) or table.league_row
        return Training(None, verdict, ahead.training)
    slot = partner(party, table.partner) if row.league and table.partner else None
    fighters = team(party, power, partner=None if slot is None else party[slot].level)
    verdict = judge(boss(table, row, here, score, ace), fighters, losses)
    return None if verdict is None else Training(row, verdict, row.training)


def run(table, boss, party, power, pp, lineup, lost):
    """(boss, team) for a postgame League run, as the oracle reads them.

    Nothing restores PP inside the League, and a team out of attacks makes a battle that never ends. So
    with ``rematch`` the oracle counts the PP of Pokémon at the League's lowest level or over. ``lineup``
    is (opponents, lowest level). ``lost`` is the depth of the team that lost the last run, which the next
    one must beat."""
    if not table.rematch:
        return boss, team(party, power)
    opponents, low = lineup
    return replace(boss, opponents=opponents, low=low, lost=lost), team(party, power, pp, low)


def note_loss(table, losses, goal_key, here, snapshot, power, rooms=None, battle=None):
    """Remember the best fighter level that lost to the boss the goal names, which raises its bar.

    A reload into a battle leaves no goal yet, so then the room alone names the boss. A loss to the
    rival or a villain elsewhere counts against the goal under way. ``battle`` is the battle a blackout
    lost (losses.LastBattle) when the snapshot no longer reads it."""
    row = table.row(goal_key)
    if row is not None:
        inside = here in (row.rooms if rooms is None else rooms)
    else:
        row = table.room(here)
        inside = row is not None
    fought = battle or snapshot
    if inside:
        losses.note(row.key, best_level(snapshot.party, power))
    elif goal_key is not None and boss_trainer(fought, table.generation) is not None:
        losses.note(goal_key, best_level(snapshot.party, power), fought.enemy_level)


def challenges(table, goal):
    """Whether ``goal`` takes on its boss, which the boss check guards."""
    return goal is not None and (goal.key in table.rematches or goal.key in table.goals
                                 and (table.challenge is None or goal.title.startswith(table.challenge)))


def check(table, owner, goal, fighters, reachable, *, where, inside, champion, center, treatment, title, names,
          quiet=False, rest=False):
    """(READY, HEAL or UNREADY, journal rows) for the boss check before ``goal`` (Gate.decide).

    ``inside`` says the party stands between League rooms, and ``treatment`` whether the bag can treat
    it. A ``quiet`` check returns no rows and leaves a finished heal trip to the next. A goal that asked
    for ``rest`` stays guarded after the nurse even when it names a step on the way, like the doors in
    Blaine's gym."""
    gate = getattr(owner, 'boss_gate', None)
    if gate is None:
        gate = owner.boss_gate = Gate()
    if rest:
        gate.rested = goal.key
    key = goal.key if goal is not None and (challenges(table, goal) or goal.key == gate.rested) else None
    supply = key is not None and inside and treatment()
    # ``run`` counts a postgame run's attacks at full PP, so the party must be restored in full first.
    full = key in table.rematches and center
    verdict = gate.decide(key, fighters, reachable, where=where, center=center, supply=supply, full=full,
                          rest=rest)
    rows = []
    if verdict == UNREADY and not quiet and gate.note():
        low = {'priority': 1, 'notable': False} if inside and champion else {}
        rows.append(unready_event(title(), fighters, names()) | low)
    if not quiet and gate.healed():
        rows.append(healed_event(title(), full))
    return verdict, rows
