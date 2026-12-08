"""A wild catch target that leaves a Red, Blue or Yellow battle uncaught while balls are still in the bag, logged
as one line.

The watch starts at the battle's first decision from a catch rule (Decision.catch). At the first step out of
battle the line says how the battle ended (the target fainted, the battle was run from, or the target fled),
or 'limit' when the catch rule's ball limit gave the catch up first, however the battle ended after it. Past
that limit the battle meets the foe as any other wild foe, so a knockout there is no catch lost by mistake.
The line gives the hunt that met it, the balls thrown and the balls left by class. It never names the target. A catch, an
empty bag and a lost battle log nothing. A park battle throws the park's own balls without a catch rule, so
it is never watched, and Gold, Silver and Crystal battle through their own policy.

A hunt's own target that the PC refuses (Collection.repeat_target) logs one line a wild battle with the
class of the refusal, and nothing else.

A wild foe the keep test took (target_kept) gives one catch receipt once a copy more is held, in the
battle or at its first step out (receipt). A repeat counts its catches from these receipts, since a
release at the PC can bring the copies held back to where the hunt started."""
import logging

from ..pcvalue import PUSHES_OUT, SPARE, UPGRADE_ONLY
from ..stalls import held
from ..strategy_data import ITEMS
from .battle import W_ENEMY_MON, read_battler

log = logging.getLogger(__name__)

# The class of each refusal reason (pcvalue.worth) in the refused line. Any other reason is 'other'.
REFUSALS = {PUSHES_OUT: 'rarer copy', SPARE: 'spare', UPGRADE_ONLY: 'reserve'}

# The bag's balls by class, in the line's order.
CLASSES = (('poke', ITEMS['POKE_BALL']), ('great', ITEMS['GREAT_BALL']), ('ultra', ITEMS['ULTRA_BALL']),
           ('master', ITEMS['MASTER_BALL']))
CLASS = {item: name for name, item in CLASSES}


def balls(snapshot):
    """The bag's balls by class."""
    count = dict.fromkeys(CLASS.values(), 0)
    for item, quantity in snapshot.items:
        if item in CLASS:
            count[CLASS[item]] += quantity
    return count


def hunt_label(project, species):
    """The hunt that met ``species``: the collection project's method, and whether it is a comeback or a DV
    hunt, when the project hunts that species, and 'no hunt' otherwise."""
    if not project or project.get('species') != species:
        return 'no hunt'
    return ' '.join(filter(None, (project.get('method'), 'comeback' if project.get('comeback') else None,
                                  'DV' if project.get('dv_hunt') else None, 'hunt')))


class CatchWatch:
    def __init__(self):
        self.battle = None
        self.refused = False
        self.kept = None

    def reset(self):
        """A load drops the battle being watched and its kept target."""
        self.battle = None
        self.refused = False
        self.kept = None

    def decided(self, snapshot, decision, hunt, refusal=None, kept=False, limit=False):
        """Each battle decision. The first one from a catch rule starts the watch, and the latest one is the
        last the battle made. A ``refusal`` logs as in target_refused, whose line it returns. ``kept`` says
        the keep test took the foe (target_kept). ``limit`` says the catch rule's ball limit alone gave the
        catch up, since the same battle with no ball thrown would still catch."""
        if kept:
            self.target_kept(snapshot)
        if self.battle is None and decision.catch:
            self.battle = {'held': held(snapshot), 'balls': sum(balls(snapshot).values()), 'hunt': hunt,
                           'wiped': False, 'limit': False}
        if self.battle is not None:
            self.battle['last'] = decision.kind
            self.battle['limit'] |= limit
        return self.target_refused(snapshot, hunt, refusal)

    def target_refused(self, snapshot, hunt, refusal):
        """Each catch rule's answer for the foe. The first ``refusal`` of the hunt's own target in a wild
        battle logs the refused line, which it returns, and None otherwise. The park battle, whose balls
        are not the bag's, asks only this."""
        if not refusal or hunt == 'no hunt' or snapshot.in_battle != 1 or self.refused:
            return None
        self.refused = True
        line = f'A wild hunt target was refused: {REFUSALS.get(refusal, "other")}, {hunt}'
        log.info(line)
        return line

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
        and a ball still in the bag, and returns None otherwise."""
        if not snapshot.in_battle:
            self.refused = False
        if self.battle is None:
            return None
        if snapshot.in_battle:
            if snapshot.party and not any(member.hp for member in snapshot.party):
                self.battle['wiped'] = True
            return None
        battle, self.battle = self.battle, None
        left = balls(snapshot)
        if battle['wiped'] or held(snapshot) > battle['held'] or not any(left.values()):
            return None
        # The foe's battle copy keeps its HP until the next battle.
        end = ('limit' if battle['limit'] else 'fainted' if not read_battler(mem, W_ENEMY_MON).hp
               else 'ran' if battle['last'] == 'run' else 'fled')
        line = (f'A wild catch target left the battle uncaught: {end}, {battle["hunt"]}, '
                f'{battle["balls"] - sum(left.values())} balls thrown, balls left '
                + ', '.join(f'{name} {left[name]}' for name, _ in CLASSES))
        log.info(line)
        return line
