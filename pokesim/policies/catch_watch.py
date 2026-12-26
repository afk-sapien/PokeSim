"""A wild catch target that leaves a battle uncaught when the bag held balls at its start, logged as one line,
the same for Red, Blue and Yellow as for Gold, Silver and Crystal.

The watch starts at the battle's first decision from a catch rule (Decision.catch). At the first step out of
battle the line says how the battle ended (the target fainted, the battle was run from, or the target fled),
or 'limit' when the catch rule's ball limit gave the catch up first, however the battle ended after it. Past
that limit the battle meets the foe as any other wild foe, so a knockout there is no catch lost by mistake.
In Gold, Silver and Crystal that limit is the ball floor (planning/throws.py). The foe's HP is the one read
at the battle's last step. The line gives the hunt that met it, the balls thrown and the balls left by
class. It never names the target. A catch, a bag empty from the start and a lost battle log nothing, the
loss read in the battle or at its first step out. A park battle and the Bug-Catching Contest throw their own
balls, so neither is ever watched.

A target the PC refuses (Collection.repeat_target, or the Gold, Silver and Crystal keep rule
release.keeps_another) is told with the class of the refusal, the species and the roll, the met copy's DV
rarity (pcvalue.Worth.rarity), so a refusal can be checked against the PC it was made on. The running hunt's
own target, a shiny and a foe a catch rule wants (wanted) log one line a wild battle at once, with the hunt
that met it or 'no hunt'. Any other, such as a DV hunt's other species on its map, is counted by species and
reason while the running hunt lasts, and each count is one line, with its lowest and highest roll, once that
hunt ends or stands down, read at most every TALLY_CHECK frames. A load keeps the counts, and a restart loses
them.

A wild foe the keep test took (target_kept) gives one catch receipt once a copy more is held, in the
battle or at its first step out (receipt). A repeat counts the larger of these receipts and the copies
held past its start, since a release at the PC can bring the copies held back to where the hunt started,
and a reload before the first read clears the watch, so that catch gives no receipt (Kind.caught)."""
import logging

from ..pcvalue import PUSHES_OUT, SPARE, UPGRADE_ONLY
from ..stalls import held
from ..strategy_data import ITEMS, SPECIES
from .battle import W_ENEMY_MON, read_battler

log = logging.getLogger(__name__)

# The class of each refusal reason (pcvalue.worth) in the refused line. Any other reason is 'other'.
REFUSALS = {PUSHES_OUT: 'rarer copy', SPARE: 'spare', UPGRADE_ONLY: 'reserve'}

# Frames between reads of whether the hunt that counted refusals still runs, ten seconds of play.
TALLY_CHECK = 600

# The balls of each class by item name, in the line's order. Gold, Silver and Crystal add Kurt's and the
# other special balls as one class.
BALL_NAMES = (('poke', ('POKE_BALL',)), ('great', ('GREAT_BALL',)), ('ultra', ('ULTRA_BALL',)),
              ('master', ('MASTER_BALL',)))
GEN2_BALL_NAMES = BALL_NAMES + (('apricorn', ('LEVEL_BALL', 'LURE_BALL', 'MOON_BALL', 'FRIEND_BALL', 'FAST_BALL',
                                              'HEAVY_BALL', 'LOVE_BALL')),)


def ball_counter(items, names, pocket):
    """A reader of the bag's balls by class: ``items`` are the cartridge's item ids by name, ``names`` the
    classes in the line's order (BALL_NAMES), and ``pocket`` reads the (item, count) pairs that hold them."""
    classes = {items[name]: cls for cls, members in names for name in members}

    def count(snapshot):
        total = {cls: 0 for cls, _ in names}
        for item, quantity in pocket(snapshot):
            if item in classes:
                total[classes[item]] += quantity
        return total
    return count


# Red, Blue and Yellow.
balls = ball_counter(ITEMS, BALL_NAMES, lambda snapshot: snapshot.items)


def gen2_balls(items):
    """The Gold, Silver or Crystal bag's balls by class, with ``items`` the cartridge's item ids by name."""
    return ball_counter(items, GEN2_BALL_NAMES, lambda snapshot: snapshot.pockets['balls'])


def gen1_foe_hp(snapshot, mem):
    """The foe's HP in a Red, Blue or Yellow battle."""
    return read_battler(mem, W_ENEMY_MON).hp


def gen1_name(species):
    """A Red, Blue or Yellow species' name from its internal id."""
    return SPECIES.get(species, {}).get('name', str(species))


def hunt_label(project, species):
    """The hunt that met ``species``: the collection project's method, and whether it is a comeback, a DV or
    a shiny hunt, when the project hunts that species, and 'no hunt' otherwise."""
    if not project or project.get('species') != species:
        return 'no hunt'
    return ' '.join(filter(None, (project.get('method'), 'comeback' if project.get('comeback') else None,
                                  'DV' if project.get('dv_hunt') else None,
                                  'shiny' if project.get('shiny') else None, 'hunt')))


def hunt_name(project, name):
    """The running hunt as the counted refusal line names it: its label (hunt_label) and the species it is
    for, by ``name``, or None when no hunt runs. A shiny session's names no species."""
    if not project:
        return None
    species = project.get('species')
    label = hunt_label(project, species)
    return label if species is None else f'{label} for {name(species)}'


class CatchWatch:
    def __init__(self, balls=balls, foe_hp=gen1_foe_hp, name=gen1_name, hunt=lambda: None):
        """``balls`` reads the bag's balls by class (ball_counter), ``foe_hp`` the foe's HP from the
        snapshot and memory of a battle step, ``name`` a species' name from the id its snapshot holds, and
        ``hunt`` the running hunt's name (hunt_name), or None."""
        self.balls, self.foe_hp, self.name, self.hunt = balls, foe_hp, name, hunt
        self.battle = None
        self.refused = False
        self.kept = None
        # Whether the battle's latest decision is a catch rule's that is no run (wanted), which the battle
        # backstop's run stage reads.
        self.wanted = False
        # The refusals counted while the hunt ``counted`` runs: [count, lowest roll, highest roll] by species
        # name and refusal class, and the frame its end was last read at.
        self.counts, self.counted, self.checked = {}, None, 0

    def reset(self):
        """A load drops the battle being watched and its kept target."""
        self.battle = None
        self.refused = False
        self.kept = None
        self.wanted = False

    def decided(self, snapshot, decision, hunt, refusal=None, kept=False, limit=False, roll=None, species=None):
        """Each battle decision. The first one from a catch rule starts the watch, and the latest one is the
        last the battle made. A ``refusal`` logs as in target_refused, with ``roll`` and ``species``, and its
        line is returned. ``kept`` says
        the keep test took the foe (target_kept). ``limit`` says the catch rule's ball limit alone gave the
        catch up, since the same battle with no ball thrown would still catch. A Gold, Silver or Crystal
        decision has no kind, and its inputs come to pressed instead. A catch rule's own run gives the foe
        up, so the battle wants it only while its latest decision is a catch rule's and no run."""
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
        return self.target_refused(snapshot, hunt, refusal, roll, species)

    def pressed(self, kind):
        """The input a Gold, Silver or Crystal battle step started: 'run' for a run, as Decision.kind names
        it, else the shortcut's name. The latest is the last the battle made."""
        if self.battle is not None:
            self.battle['last'] = kind

    def target_refused(self, snapshot, hunt, refusal, roll=None, species=None):
        """Each catch rule's answer for the foe. The first ``refusal`` of a target in a wild battle logs the
        refused line, which it returns, when ``hunt`` hunts it, it is shiny or a catch rule wants it, and is
        counted (count) otherwise. ``species`` is the refused copy's, the foe's unless given, and ``roll`` its
        DV rarity, None when that cannot be told. The park battle, whose balls are not the bag's, asks only
        this."""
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
        """Counts a refusal under the running hunt, first writing the counts of a hunt that has ended."""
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
        """Logs one line for each species and refusal class counted under the hunt, and clears them."""
        for (name, reason), (number, low, high) in self.counts.items():
            rolls = 'unknown' if low is None else f'{low:.3g} to {high:.3g}'
            log.info(f'Wild foes were refused over a hunt: {reason}, {self.counted or "no hunt"}, {name}, '
                     f'count {number}, rolls {rolls}')
        self.counts.clear()

    def target_kept(self, snapshot):
        """The keep test took the wild foe as a hunt's or a return's target (Collection.repeat_target). The
        copies held now are the count its catch must pass."""
        if snapshot.in_battle == 1 and self.kept is None:
            self.kept = (snapshot.enemy_species, held(snapshot))

    def receipt(self, snapshot):
        """Each step. The kept target's species once a copy more is held than when it was taken, in the
        battle or at its first step out, and None otherwise. A receipt is given once, and a battle left
        with no copy more gives none."""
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
        """Each step. Logs and returns the line once the watched battle has ended with its target uncaught
        and a ball in the bag at its start, and returns None otherwise. Writes the refusal counts once the hunt
        they were counted under has ended."""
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
        end = ('limit' if battle['limit'] else 'fainted' if battle['hp'] == 0
               else 'ran' if battle['last'] == 'run' else 'fled')
        line = (f'A wild catch target left the battle uncaught: {end}, {battle["hunt"]}, '
                f'{battle["balls"] - sum(left.values())} balls thrown, balls left '
                + ', '.join(f'{name} {count}' for name, count in left.items()))
        log.info(line)
        return line
