"""Logs one line when a wild catch target leaves a battle uncaught though the bag held balls at its start.

The line never names the target. It says 'limit' when the catch rule's ball limit gave the catch up first,
since a knockout after that is no catch lost by mistake. A park battle and the Bug-Catching Contest throw
their own balls, so neither is watched.

A target the PC refuses is logged with the class of the refusal, the species and the roll, the met copy's DV
rarity (pcvalue.Worth.rarity). The running hunt's own target, a shiny and a wanted foe log at once. Any other is
counted by species and reason, and each count is one line once the hunt ends."""
import logging

from ..pcvalue import PUSHES_OUT, SPARE, UPGRADE_ONLY
from ..stalls import held
from ..strategy_data import ITEMS, SPECIES
from .battle import W_ENEMY_MON, read_battler

log = logging.getLogger(__name__)

# The class of each refusal reason (pcvalue.worth) in the refused line. Any other reason is 'other'.
REFUSALS = {PUSHES_OUT: 'rarer copy', SPARE: 'spare', UPGRADE_ONLY: 'reserve'}

# Frames between reads of whether the hunt that counted refusals still runs.
TALLY_CHECK = 600

# The balls of each class by item name, in the line's order.
BALL_NAMES = (('poke', ('POKE_BALL',)), ('great', ('GREAT_BALL',)), ('ultra', ('ULTRA_BALL',)),
              ('master', ('MASTER_BALL',)))
GEN2_BALL_NAMES = BALL_NAMES + (('apricorn', ('LEVEL_BALL', 'LURE_BALL', 'MOON_BALL', 'FRIEND_BALL', 'FAST_BALL',
                                              'HEAVY_BALL', 'LOVE_BALL')),)


def ball_counter(items, names, pocket):
    """A reader of the bag's balls by class. ``items`` are the cartridge's item ids by name, and ``pocket``
    reads the (item, count) pairs that hold the balls."""
    classes = {items[name]: cls for cls, members in names for name in members}

    def count(snapshot):
        total = {cls: 0 for cls, _ in names}
        for item, quantity in pocket(snapshot):
            if item in classes:
                total[classes[item]] += quantity
        return total
    return count


balls = ball_counter(ITEMS, BALL_NAMES, lambda snapshot: snapshot.items)


def gen2_balls(items):
    return ball_counter(items, GEN2_BALL_NAMES, lambda snapshot: snapshot.pockets['balls'])


def gen1_foe_hp(snapshot, mem):
    return read_battler(mem, W_ENEMY_MON).hp


def gen1_name(species):
    """``species`` is an internal id."""
    return SPECIES.get(species, {}).get('name', str(species))


def hunt_label(project, species):
    """The hunt that met ``species``, or 'no hunt' when ``project`` hunts another."""
    if not project or project.get('species') != species:
        return 'no hunt'
    return ' '.join(filter(None, (project.get('method'),
                                  'DV' if project.get('dv_hunt') else None,
                                  'shiny' if project.get('shiny') else None, 'hunt')))


def hunt_name(project, name):
    """The running hunt's label and species, or None when no hunt runs. A shiny session names no species."""
    if not project:
        return None
    species = project.get('species')
    label = hunt_label(project, species)
    return label if species is None else f'{label} for {name(species)}'


def ending(battle):
    if battle['limit']:
        return 'limit'
    if battle['hp'] == 0:
        return 'fainted'
    if battle['last'] != 'run':
        return 'fled'
    return 'ran over long odds' if battle.get('odds') else 'ran'


class CatchWatch:
    def __init__(self, balls=balls, foe_hp=gen1_foe_hp, name=gen1_name, hunt=lambda: None):
        """``balls`` is a ball_counter, ``foe_hp`` takes a snapshot and memory, ``name`` a snapshot's species id,
        and ``hunt`` gives the running hunt's hunt_name."""
        self.balls, self.foe_hp, self.name, self.hunt = balls, foe_hp, name, hunt
        self.battle = None
        self.refused = False
        self.kept = None
        # Whether the battle's latest decision is a catch rule's and no run. The battle backstop reads it.
        self.wanted = False
        # The refusals counted while the hunt ``counted`` runs: {(species name, refusal class): [count, lowest
        # roll, highest roll]}, and the frame its end was last read at.
        self.counts, self.counted, self.checked = {}, None, 0

    def reset(self):
        self.battle = None
        self.refused = False
        self.kept = None
        self.wanted = False

    def decided(self, snapshot, decision, hunt, refusal=None, kept=False, limit=False, roll=None, species=None):
        """Called for each battle decision. Returns the line a ``refusal`` logs (target_refused). ``kept`` says the
        keep test took the foe, and ``limit`` that the ball limit alone gave the catch up. A Gold, Silver or
        Crystal decision has no kind, and its inputs come to pressed instead."""
        self.wanted = bool(decision.catch) and decision.kind != 'run'
        if kept:
            self.target_kept(snapshot)
        if self.battle is None and decision.catch:
            self.battle = {'held': held(snapshot), 'balls': sum(self.balls(snapshot).values()), 'hunt': hunt,
                           'wiped': False, 'limit': False, 'hp': None, 'last': None}
        if self.battle is not None:
            if decision.kind is not None:
                self.battle['last'] = decision.kind
            self.battle['limit'] |= limit
        if getattr(decision, 'defer', False):
            self.long_odds()
        return self.target_refused(snapshot, hunt, refusal, roll, species)

    def long_odds(self):
        """The target is left, since nobody can weaken it and one throw is too unlikely (THROW_BAR)."""
        if self.battle is not None:
            self.battle['odds'] = True

    def pressed(self, kind):
        """The input a Gold, Silver or Crystal battle step started: 'run', or the shortcut's name."""
        if self.battle is not None:
            self.battle['last'] = kind

    def target_refused(self, snapshot, hunt, refusal, roll=None, species=None):
        """Logs and returns the line of a wild battle's first ``refusal``, or only counts it when no hunt or
        catch rule wants the foe. ``species`` is the foe's unless given, and ``roll`` its DV rarity, None when
        unknown."""
        if not refusal or snapshot.in_battle != 1 or self.refused:
            return None
        self.refused = True
        name = self.name(snapshot.enemy_species if species is None else species)
        reason = REFUSALS.get(refusal, 'other')
        if hunt == 'no hunt' and not getattr(snapshot, 'enemy_shiny', False) and not self.wanted:
            self.count(name, reason, roll)
            return None
        line = (f'A wild hunt target was refused: {reason}, {hunt}, {name}, '
                f'roll {"unknown" if roll is None else format(roll, ".3g")}')
        log.info(line)
        return line

    def count(self, name, reason, roll):
        running = self.hunt()
        if running != self.counted:
            self.write_counts()
            self.counted = running
        entry = self.counts.setdefault((name, reason), [0, None, None])
        entry[0] += 1
        if roll is not None:
            entry[1] = roll if entry[1] is None else min(entry[1], roll)
            entry[2] = roll if entry[2] is None else max(entry[2], roll)

    def write_counts(self):
        for (name, reason), (number, low, high) in self.counts.items():
            rolls = 'unknown' if low is None else f'{low:.3g} to {high:.3g}'
            log.info(f'Wild foes were refused over a hunt: {reason}, {self.counted or "no hunt"}, {name}, '
                     f'count {number}, rolls {rolls}')
        self.counts.clear()

    def target_kept(self, snapshot):
        """Notes the copies held now, the count the kept target's catch must pass."""
        if snapshot.in_battle == 1 and self.kept is None:
            self.kept = (snapshot.enemy_species, held(snapshot))

    def receipt(self, snapshot):
        """The kept target's species, once, when a copy more is held than when it was taken, else None. Called
        every step."""
        if self.kept is None:
            return None
        species, before = self.kept
        if held(snapshot) > before:
            self.kept = None
            return species
        if not snapshot.in_battle:
            self.kept = None
        return None

    def observe(self, snapshot, mem):
        """Logs and returns the line once the watched battle has ended with its target uncaught, else None. Called
        every step."""
        if self.counts and abs(snapshot.frame - self.checked) >= TALLY_CHECK:
            self.checked = snapshot.frame
            if self.hunt() != self.counted:
                self.write_counts()
        if not snapshot.in_battle:
            self.refused = self.wanted = False
        if self.battle is None:
            return None
        # Gold, Silver and Crystal clear the battle mode before the party's hit points show the blackout
        # (planning/losses.py), so the step out of the battle can be the first to read it.
        if snapshot.party and not any(member.hp for member in snapshot.party):
            self.battle['wiped'] = True
        if snapshot.in_battle:
            self.battle['hp'] = self.foe_hp(snapshot, mem)
            return None
        battle, self.battle = self.battle, None
        left = self.balls(snapshot)
        if battle['wiped'] or held(snapshot) > battle['held'] or not battle['balls']:
            return None
        line = (f'A wild catch target left the battle uncaught: {ending(battle)}, {battle["hunt"]}, '
                f'{battle["balls"] - sum(left.values())} balls thrown, balls left '
                + ', '.join(f'{name} {count}' for name, count in left.items()))
        log.info(line)
        return line
