"""Whether the team is ready for a boss. No other module keeps a readiness threshold.

A matchup score runs from 0 to 100: the turns a member survives the ace's strongest move over the turns
it needs to knock the ace out. The team's score is its best member's.
"""
from __future__ import annotations

from dataclasses import dataclass

from .losses import best_level

READY = 75
LEAGUE_READY = 60
MARGIN = 10
REGROWTH = 2
CEILING = 10
DEPTH_REGROWTH = 10
LEVEL_CAP = 100
# A gain counts as progress only for a Pokémon this close under the party's best level, one the boss
# battle would use.
TEAM_BAND = 2 * MARGIN
# A Pokémon under this share of its HP, or of its strong attacks' PP, is not ready for a boss.
READY_HP = 0.5
READY_PP = 0.5

LOSS, PARTNER, MATCHUP, STAMINA, DEPTH = 'loss', 'partner', 'matchup', 'stamina', 'depth'


@dataclass(frozen=True)
class Boss:
    """One boss as judge sees it.

    ``ace`` is its ace's level, or None to take the best foe level a loss there noted. ``floor`` is the
    level the best fighter trains to before any loss. ``scores`` holds the team's matchup score for each
    room. It is empty when the boss has no matchup rule, and a None in it is an unknown score.
    ``opponents`` counts the foes of a postgame League run, ``low`` is their lowest level, and ``lost``
    is the depth of the team that lost the last one, or None.
    """
    key: str
    ace: int | None = None
    floor: int = 0
    scores: tuple = ()
    league: bool = False
    inside: bool = False
    opponents: int = 0
    low: int = 0
    lost: int | None = None


@dataclass(frozen=True)
class Team:
    """The team as judge sees it.

    ``level`` is the best fighter's. ``stamina`` is the full PP of the attacks of the Pokémon at
    ``Boss.low`` or over, and ``depth`` the sum of their levels. ``partner`` is the League partner's level.
    """
    level: int
    stamina: int = 0
    depth: int = 0
    size: int = 0
    partner: int | None = None


@dataclass(frozen=True)
class Train:
    """``target`` is the level to train to, or the stamina or depth the team needs."""
    reason: str
    target: int


def team(party, power, pp=None, low=0, partner=None):
    """Read ``party`` into a ``Team``. ``pp(move)`` gives an attack's full PP, and 0 for a move that is no
    attack. Stamina and depth are 0 unless ``low`` is given."""
    held = [mon for mon in party if not getattr(mon, 'egg', False) and mon.level >= low] if low else []
    stamina = sum(pp(move) for mon in held for move in mon.moves if move) if pp else 0
    return Team(best_level(party, power), stamina, sum(mon.level for mon in held), len(party), partner)


def loss_bar(boss, losses):
    """The level the best fighter trains to before ``boss``."""
    lost = losses.levels().get(boss.key) if losses is not None else None
    if lost is None:
        return boss.floor
    ace = losses.aces().get(boss.key, lost) if boss.ace is None else boss.ace
    return min(ace + CEILING, max(boss.floor, lost + REGROWTH))


def matched(best):
    return best >= READY


def matchup_level(boss):
    """The level the matchup rules train the best fighter to."""
    return boss.ace if boss.league else boss.ace + MARGIN


def target(boss, lost=False):
    """The level a Pokémon's gain counts toward as progress before ``boss`` (progress_events.gained), or None.

    A loss raises it only once, so a loop of losses cannot count as endless progress."""
    if boss is None:
        return None
    level = max(boss.floor, matchup_level(boss)) if boss.scores and boss.ace is not None else boss.floor
    if lost and boss.ace is not None:
        level = max(boss.floor, min(LEVEL_CAP, matchup_level(boss) + CEILING))
    return level or None


def band(level, best):
    """The levels a gain counts toward as progress, as (lowest, highest), or None with no target ``level``.
    ``best`` is the party's highest level."""
    return None if level is None else (best - TEAM_BAND, level)


def judge(boss, team, losses=None):
    """None when the team may take on ``boss``, or the ``Train`` verdict of the first rule it fails.
    Inside the League's rooms nothing turns back."""
    if boss.league and boss.inside:
        return None
    bar = loss_bar(boss, losses)
    if team.level < bar:
        return Train(LOSS, bar)
    scores = boss.scores
    if scores and None not in scores and not boss.inside and boss.ace is not None:
        aim = matchup_level(boss)
        if boss.league:
            if team.partner is not None and team.partner < boss.ace - MARGIN and not all(map(matched, scores)):
                return Train(PARTNER, boss.ace - MARGIN)
            if team.level < aim and any(best < LEAGUE_READY for best in scores):
                return Train(MATCHUP, aim)
        elif not matched(max(scores)) and team.level < aim:
            return Train(MATCHUP, aim)
    if team.stamina < boss.opponents:
        return Train(STAMINA, boss.opponents)
    if boss.lost is not None and team.depth < (need := min(boss.lost + DEPTH_REGROWTH, 100 * team.size)):
        return Train(DEPTH, need)
    return None


def short(row):
    """Whether one Pokémon (boss.Fighter) is not ready for a boss."""
    return row.hp < row.max_hp * READY_HP or bool(row.strong_max) and row.strong_pp < row.strong_max * READY_PP


def short_slots(fighters):
    return [index for index, row in enumerate(fighters) if short(row)]


def score(hp, dealt, taken, enemy_hp, slower):
    """One member's score. ``dealt`` and ``taken`` are damage per turn, and a ``slower`` member needs one
    turn more."""
    if not dealt or not hp:
        return 0
    turns = enemy_hp / max(1, dealt)
    survival = hp / max(1, taken)
    return min(100, round(100 * survival / max(1, turns + slower)))


def stat(base, level):
    """A trainer Pokémon's stat estimated from its base stat, with middling DVs and no stat experience."""
    return (2 * (base + 8) * level // 100) + 5


def hp_stat(base, level):
    return stat(base, level) + level + 5
