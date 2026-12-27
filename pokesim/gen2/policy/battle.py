"""Fight, catch and switch in Generation II battles."""
from __future__ import annotations

from dataclasses import dataclass, replace
import logging
import math
import re
from types import SimpleNamespace
from typing import NamedTuple

from ...planning.ledger import LEARN_KEPT
from ...planning.stance import FLEE, FLEE_TRIES, STORY, Encounter, stance
from ...planning.throws import SLEEP_OR_FREEZE
from ...runtime.policy import Action
from pokecore.gen2.battle_power import CHARGING, HITS, NO_DIRECT_DAMAGE, fixed_damage, move_power
from pokecore.gen2.screens import ScreenText, mask_roster
from ..menus import Attack, Flee, Lead, Learn, Send, Throw, block_key
from .reads import Battlers

log = logging.getLogger(__name__)

# The wPlayerSubStatus5 bit the battle engine sets while the player's Pokémon is Transformed.
SUBSTATUS_TRANSFORMED = 8
# Moves with no power of their own that use another move, which may be an attack.
BORROWED_MOVES = frozenset({'EFFECT_TRANSFORM', 'EFFECT_MIMIC', 'EFFECT_METRONOME', 'EFFECT_MIRROR_MOVE', 'EFFECT_SLEEP_TALK'})
# Rest heals with EFFECT_HEAL like Recover, then sleeps two turns. Leech Seed fails on a Grass foe.
REST, GRASS = 156, 22
# Moves that win back HP, so a foe's attacks may never knock out the Pokémon that knows one.
HEALING_MOVES = frozenset({'EFFECT_HEAL', 'EFFECT_MORNING_SUN', 'EFFECT_SYNTHESIS', 'EFFECT_MOONLIGHT',
                           'EFFECT_LEECH_SEED'})
# What long_odds answers when a catch should run and wait for a new move, member or ball.
LEAVE = 'leave'
# Scripted trap, red Gyarados, Celebi and Suicune battles: no escape, and a move that ends the battle fails.
NO_ESCAPE = frozenset({7, 9, 11, 12})
# The move effects that end a wild battle on the user's turn.
LEAVING = frozenset({'EFFECT_FORCE_SWITCH', 'EFFECT_TELEPORT'})
# Self-Destruct and Explosion knock out their user, which ends a wild battle with nothing to catch. A battle
# that forbids escape still lets them work.
KNOCKS_OUT_USER = 'EFFECT_SELFDESTRUCT'
# The balls an ordinary wild catch throws, best first. The Master Ball is kept for legends and shinies.
REGULAR_BALLS = ('ULTRA BALL', 'GREAT BALL', 'POKé BALL', 'LURE BALL', 'FAST BALL',
                 'HEAVY BALL', 'LEVEL BALL', 'LOVE BALL', 'FRIEND BALL', 'MOON BALL')
# The status byte of a paralyzed Pokémon.
PARALYZED = 64
# The status bits that count a sleeping Pokémon's turns.
ASLEEP = 7
# The friendship every opponent's Pokémon battles with, as the cartridge's LoadEnemyMon sets it.
ENEMY_FRIENDSHIP = 70
# The plain hits a catch weakens its target with: one hit, no recoil and no status. Quick Attack and the
# other priority hits differ from a plain hit only in moving first.
PLAIN_HITS = frozenset({'EFFECT_NORMAL_HIT', 'EFFECT_PRIORITY_HIT', 'EFFECT_FALSE_SWIPE'})


def transformed(player, mon):
    """The active Pokémon as it fights. After Transform it has the foe's species, stats and moves.

    ``player`` is the player's battler. The party record keeps a Transformed Ditto's own Transform,
    so judging it by the party alone saw a level 100 Ditto with no attack at all.
    """
    if player is None or mon is None or not player.transformed:
        return mon
    return replace(mon, species=player.species, moves=tuple(player.moves), pp=tuple(player.pp),
                   stats=(mon.stats[0],) + tuple(player.stats[1:]))


def foe_attacker(snapshot, foe):
    """The foe's battler ``foe`` as the user of its moves in move_score."""
    return SimpleNamespace(species=snapshot.enemy_species, level=snapshot.enemy_level, stats=foe.stats,
                           status=foe.status, dvs=foe.dvs)


def party_target(mon):
    """Party Pokémon ``mon`` as the target of the foe's moves in move_score, as it stands now."""
    return SimpleNamespace(enemy_species=mon.species, enemy_level=mon.level, enemy_hp=mon.hp,
                           enemy_defense=mon.stats[2], enemy_special_defense=mon.stats[5], enemy_status=mon.status)


class Wanted(NamedTuple):
    """What a wild foe a catch rule wants gets this turn (BattlePart.wanted): the move slot of the gentle hit that
    weakens it, or the ball to throw at it. One of the two is set."""
    move: int | None
    ball: int | None


@dataclass
class Turn:
    """What a battle turn is for (BattlePart._judge_turn)."""
    # What the party's moves are scored against.
    opponent: object
    # The species a throw catches.
    species: int
    # Whether the foe learns the field move the story needs.
    partner: bool
    shiny: bool
    catch: bool
    # Whether a catch can end the battle on its own turn, so it gets a ball first.
    leaves: bool
    # The move slot that weakens a catch, or None.
    weaken: int | None
    roaming: bool
    trapped: bool
    can_escape: bool


class BattlePart:
    """Battle choices, catches, switches and move scores."""

    def move_power(self, move):
        entry = self.data.moves.get(move) or {}
        return entry.get('power') or entry.get('effect') in BORROWED_MOVES

    def matchup(self, snapshot):
        """The scorer of the party's matchup with a boss's ace (readiness.readiness), by boss key."""
        from ..readiness import readiness
        return lambda key: readiness(self, snapshot.party, key)

    def battle(self, snapshot, mem):
        # Roster nicknames are blanked so a mon named QUIT or FIGHT is not a menu.
        text = ScreenText(snapshot.text)
        if snapshot.tiles and '\n'.join(snapshot.tiles) == text:
            text = ScreenText('\n'.join(mask_roster(snapshot.tiles)))
        turn = self._judge_turn(snapshot)
        action = self._close_submenu(snapshot, text)
        if action:
            return action
        if 'CANCEL' in text and '/' in text and 'TYPE' not in text:
            return self._send_next(snapshot, mem, turn)
        if 'FIGHT' in text and 'TYPE' not in text:
            return self._fight_menu(snapshot, mem, turn)
        action = self._learn_move(snapshot, mem, text)
        if action:
            return action
        if 'no PP left' in text or 'DISABLED!' in text:
            # The game refuses a move with no PP ("There's no PP left for this move!") or the disabled one ("The
            # move is DISABLED!") in a text box over the move list, with the move's info box still drawn above it.
            # The box waits for A or B and the arrows do nothing there, so the move list's answer below pressed
            # Down at it for good. B closes it and the game draws the move list again.
            return Action('b', 8, 24)
        forgets = self.learning and '▶' in text and 'Which move' in text
        if forgets or 'Disabled!' in text or 'No PP' in text or 'TYPE' in text and '/' in text:
            return self._move_list(snapshot, text, turn)
        return Action('a', 8, 24)

    def _learn_move(self, snapshot, mem, text):
        """The Core shortcut that answers a new move, or None."""
        if not any(phrase in text for phrase in ('trying to learn', 'Which move', 'HM moves', 'Forget an')):
            return None
        self.learning = True
        if not snapshot.party:
            return None
        learner = snapshot.party[min(self.reads.ui.party_slot, len(snapshot.party) - 1)]
        return self.battle_task(Learn(self.learn_slot(learner)), snapshot, mem)

    def _judge_turn(self, snapshot):
        """What this turn is for: whether the foe is caught, and how."""
        from ...pcvalue import LEGENDARY_DEX
        battle, enemy, species = self.reads.battle, self.reads.enemy, self.wild_species(snapshot)
        partner, shiny = self._brings_needed_move(snapshot, species), self.wild_shiny(snapshot)
        catch = self._judge_catch(snapshot, species, partner, shiny, species in LEGENDARY_DEX)
        # A catch target other than a legendary that can end the battle on its own turn, by fleeing, by a
        # move or by knocking itself out, gets a ball first, since a weakening hit, a switch or a status
        # move each gives it that turn. The roaming beasts have their own rule in capture_move.
        leaves = (catch and species not in LEGENDARY_DEX
                  and (self.foe_can_leave(battle, enemy) or self._knocks_itself_out(enemy)))
        return Turn(opponent=self.battle_target(snapshot, measured=bool(self.collection.get('tower'))),
                    species=species, partner=partner, shiny=shiny, catch=catch, leaves=leaves,
                    weaken=self.capture_move(snapshot) if catch and not leaves else None,
                    roaming=self.roamer(snapshot), trapped=battle.trapped,
                    # Scripted trap, red Gyarados, Celebi and Suicune battles forbid escape even without Mean Look.
                    can_escape=not battle.trapped and battle.battle_type not in NO_ESCAPE)

    def _judge_catch(self, snapshot, species, partner, shiny, legendary):
        """Whether the foe is caught, with what the choice leaves behind: the catch lines, a refused return and why
        a shiny is missed. A wild shiny is always caught, an owned species too. Trainers' Pokémon never count."""
        wild = snapshot.in_battle == 1
        own_rule = partner or shiny or self._missing_carrier(snapshot, species)
        # A peer's request, a postgame better-DV hunt and a returned Pokémon catch an owned species only
        # when the PC would keep the copy (release.keeps_another, the one catch rule). A missing entry,
        # a field-move partner, a shiny, a missing Unown letter and an item carrier keep their own rules.
        asked = wild and species in snapshot.owned and not own_rule and self._asked_for(snapshot, species)
        kept, upgrade = self._judge_copy(snapshot, species, legendary) if asked else (False, False)
        catch = (wild and (species not in snapshot.owned or own_rule or upgrade) and snapshot.can_catch
                 and self._holds_ball(snapshot))
        from ..ledger import spare_throw
        floor = catch and not partner and not shiny and not spare_throw(self, snapshot, species)
        allowed = catch and not floor and self._room_for(snapshot, species, upgrade, legendary)
        if wild:
            self.watch_catch(snapshot, species, allowed and not snapshot.bug_contest, asked and not kept, floor)
        # A shiny that cannot be caught is run from, as Red, Blue and Yellow do, never knocked out.
        # The Bug-Catching Contest uses Park Balls and has its own rules in contest.control.
        self.shiny_missed = (self.shiny_miss_reason(snapshot, catch)
                             if shiny and not allowed and not snapshot.bug_contest else None)
        return allowed

    def _judge_copy(self, snapshot, species, legendary):
        """Whether the PC would keep one more copy of an owned species, and whether this battle catches it."""
        from ..quests import LEGEND_TRIPS
        from ..release import keeps_another
        kept = keeps_another(self, snapshot, species, dvs=self.reads.enemy.dvs)
        # On a trip to a static legendary, a better copy of an owned species is left for later. It could
        # fill the party or the box, and the storage goal that follows walked back to a PC through more
        # wild battles before the legendary was met.
        upgrade = kept and (legendary or getattr(self.goal, 'key', None) not in LEGEND_TRIPS)
        if not upgrade and species in self.returned and species in {243, 244, 245, 249, 250, 251}:
            # Close the return so neither the plan nor the retry timers bring back a refused legendary.
            self.declined = getattr(self, 'declined', set()) | {species}
            self.returned = self.returned - {species}
        return kept, upgrade

    def _knocks_itself_out(self, enemy):
        return any(self.data.moves.get(move, {}).get('effect') == KNOCKS_OUT_USER for move in enemy.moves if move)

    def _brings_needed_move(self, snapshot, species):
        """Whether ``species`` learns the field move the story needs, which no member can."""
        needed = self.needed_move(snapshot)
        return (not any(needed in self.data.species[mon.species]['machines'] for mon in snapshot.party if not mon.egg)
                and needed in self.data.species.get(species, {}).get('machines', []))

    def _missing_carrier(self, snapshot, species):
        """Whether the foe is caught for what it alone brings: a trade item it holds, or a missing Unown letter."""
        from ..collection import item_hunts, unown_letter, unown_missing
        if snapshot.in_battle == 1:
            # A wild carrier is caught only for the trade item it holds, never as one more copy.
            carried = item_hunts(self, snapshot).get(species)
            if carried and self.reads.enemy.held_item == carried:
                return True
        # Each Unown letter counts separately in the Unown Pokédex, so catch every missing letter.
        return species == 201 and unown_letter(self.reads.enemy.shown_dvs) in unown_missing(self, snapshot)

    def _asked_for(self, snapshot, species):
        """Whether something wants one more copy of an owned ``species``. A linked adventure's request asks
        keeps_another too, which counts held copies per letter and DVs."""
        from ..postgame import quality_species
        return bool(self.demand.get(species) or species == quality_species(self) or species in self.returned
                    or species in self.collection.get('prerequisites', ())
                    and not any(mon.species == species and not mon.egg for mon in snapshot.party + snapshot.stored))

    def _holds_ball(self, snapshot):
        labels = {label.casefold() for label in self.ball_labels(snapshot)}
        return any(self.data.item_names.get(item, '').casefold() in labels
                   for item, count in snapshot.pockets['balls'] if count)

    def _room_for(self, snapshot, species, upgrade, legendary):
        """Whether a slot may go to the catch."""
        from ..collection import box_switch
        from ..release import reserve_allows
        if upgrade:
            # The active box's last slot is kept for a shiny or a missing entry until the PC visit that
            # switches boxes (collection.holds). A better copy waits for the next box, a legendary does not.
            if not legendary and box_switch(self, snapshot) is not None:
                return False
            self.boxes_full = False
            return True
        # The last free slot is kept for an upgrade. Any other catch takes it only when a release can
        # follow, and a missing entry refused asks the owner for help (boxes_full).
        # A transformed Ditto shows its copy's DVs, and a catch keeps its own (enemy.dvs).
        room = reserve_allows(self, snapshot, species, lambda: self.reads.enemy.dvs)
        self.boxes_full = not room and species not in snapshot.owned
        return room

    def _close_submenu(self, snapshot, text):
        """The B that closes a screen no answer below reads. Core shortcuts pick moves, balls and switches, so any
        pack or party submenu still open here belongs to no running shortcut."""
        if 'SWITCH' in text and 'STATS' in text:
            return Action('b', 8, 32)
        if ('QUIT' in text or '×' in text or 'CANCEL' in text and '/' not in text and 'ABLE' not in text
                or self._other_pocket(snapshot, text)):
            return Action('b')
        if any(row.startswith('ぐげござ') for row in snapshot.tiles[:2]):
            return Action('b', 8, 64)
        if 'already out' in text:
            return Action('b', 8, 24)
        return Action('b', 8, 48) if 'no will' in text else None

    def _other_pocket(self, snapshot, text):
        """Whether the pack shows the machines or the key items. The screen state costs more than the screen
        text, so the pocket is read last."""
        if not any(mark in text for mark in ('CANCEL', '▶', '▷')):
            return False
        machines = any(re.match(r'(?:H[1-7]|\d{2})[ ▶▷]', row[5:]) for row in snapshot.tiles)
        keys = any(self.data.item_names.get(item, '').upper() in text for item, _ in snapshot.pockets.get('key', ()))
        return machines and self.reads.ui.pocket == 'tms_hms' or keys and self.reads.ui.pocket == 'key_items'

    def _best_scores(self, fighters, opponent):
        """Each fighter's best move against ``opponent``, 0 for one that cannot fight."""
        return [max((self.move_score(move, mon, opponent) for move, pp in zip(mon.moves, mon.pp) if pp), default=0)
                if mon.hp and not mon.egg else 0 for mon in fighters]

    def _send_next(self, snapshot, mem, turn):
        """Answer the party list a faint opens."""
        active = min(self.reads.battle.player_slot, max(0, len(snapshot.party) - 1))
        if snapshot.party and snapshot.party[active].hp:
            return Action('b')
        living = [i for i, mon in enumerate(snapshot.party) if mon.hp and not mon.egg]
        target = self.walk_send(snapshot, self._best_scores(snapshot.party, turn.opponent), living) or 0
        action = self.battle_task(Send(target), snapshot, mem)
        if action:
            return action
        cursor = self.reads.ui.menu_cursor[1]
        return Action('a' if target + 1 == cursor else 'down' if cursor < target + 1 else 'up')

    def _fight_menu(self, snapshot, mem, turn):
        """The turn's choice: run, switch, use an item, throw or attack."""
        active = self.reads.battle.player_slot
        action = (self.stance_flee(snapshot, mem, catch=turn.catch, shiny=turn.shiny, escape=turn.can_escape)
                  or self._switch(snapshot, mem, turn, active))
        if action:
            return action
        if (not turn.leaves and self.constant(snapshot) != 'BATTLE_TOWER_BATTLE_ROOM'
                and self.remedy(snapshot, active=active)):
            return Action(None, 0, 24)
        self.learning = False
        return self._leave_roamer(snapshot, mem, turn) or self._attack(snapshot, mem, turn, active)

    def _switch(self, snapshot, mem, turn, active):
        """Send the member the turn needs, or run from a foe nobody can deal with. None to stay in."""
        switch = self._catch_switch(snapshot, turn, active)
        if switch == LEAVE:
            # Nobody can weaken it, so the balls are kept and the species waits for a new
            # move, member or ball (planning.throws). A refused run fights the battle out.
            from ..collection import defer
            defer(self, snapshot, turn.species)
            turn.catch, switch = False, None
            action = self.battle_task(Flee(), snapshot, mem)
            if action:
                return action
        if switch is None and not turn.catch and not turn.trapped:
            switch = self._fight_switch(snapshot, turn, active)
            action = self.run_away(snapshot, mem) if switch == LEAVE else None
            if action:
                return action
            if switch in (None, LEAVE):
                switch = None if self.collection.get('tower') else self.trainee_switch(snapshot, active)
        return None if switch is None else self.battle_task(Send(switch), snapshot, mem)

    def _catch_switch(self, snapshot, turn, active):
        """The member that comes in to weaken a catch, LEAVE when the catch waits for another day, or None."""
        if not turn.catch or turn.leaves or turn.trapped or turn.weaken is not None:
            return None
        switch = self._weakener(snapshot, turn, active)
        if switch is not None or turn.partner:
            return switch
        return self.long_odds(snapshot, turn.species, active, escape=turn.can_escape)

    def _weakener(self, snapshot, turn, active):
        """The first healthy member with a move that weakens a catch worth a switch, or None."""
        # A static legendary only ever calls for the sleeper, and only while it is awake and
        # unguarded: a switch costs a sleep turn that a ball would use better.
        static = self.static_legend(snapshot)
        due = (not self.reads.enemy.status and 'safeguard' not in self.reads.battle.enemy_screens if static
               else snapshot.enemy_hp > snapshot.enemy_max_hp // 2)
        if not due or turn.roaming or not (turn.partner or turn.shiny or turn.species in {245, 249, 250, 251}):
            return None
        for i, mon in enumerate(snapshot.party):
            if (i != active and not mon.egg and mon.hp > mon.max_hp // 2
                    and (turn.partner or mon.level * 2 >= snapshot.enemy_level)):
                move = self.capture_move(snapshot, slot=i)
                if move is not None and (not static or self._puts_to_sleep(snapshot, mon, move)):
                    return i
        return None

    def _puts_to_sleep(self, snapshot, mon, slot):
        """Whether ``mon`` can land the sleep move in ``slot``. A sleeper that faints before it can only spends a
        turn and a Pokémon."""
        from ..quests import sleep_chance
        return (self.data.moves.get(mon.moves[slot], {}).get('effect') == 'EFFECT_SLEEP'
                and sleep_chance(self, mon, snapshot.enemy_species, snapshot.enemy_level) > 0)

    def _fight_switch(self, snapshot, turn, active):
        """The member that comes in against a foe that is not caught, LEAVE to run from it, or None."""
        switch = self.tower_switch(snapshot, active) if self.collection.get('tower') else None
        fighters = [transformed(self.reads.player, mon) if index == active else mon
                    for index, mon in enumerate(snapshot.party)]
        scores = self._best_scores(fighters, turn.opponent)
        if switch is not None or not scores or scores[min(active, len(scores) - 1)]:
            return switch
        if max(scores) > 0:
            return self.walk_send(snapshot, scores, range(len(scores)))
        # On the training walk a foe no member can damage pays no experience, so the party runs rather than
        # spend PP and HP on it. A trainee that cannot damage it gives way to a member that can (above).
        from ..training import walk_top
        runs = (turn.can_escape and snapshot.in_battle == 1 and not self.reads.battle.from_script
                and self.flee_tries < FLEE_TRIES and walk_top(self) is not None)
        return LEAVE if runs else None

    def _leave_roamer(self, snapshot, mem, turn):
        """Run from a roaming beast that is not caught now. One that faints never returns, so it is left for a
        visit with room and balls."""
        if (turn.roaming and not turn.catch and turn.can_escape and snapshot.in_battle == 1
                and (turn.species not in snapshot.owned or turn.species in self.returned)):
            return self.battle_task(Flee(), snapshot, mem)
        return None

    def _attack(self, snapshot, mem, turn, active):
        answer = self.wanted(snapshot, turn.catch, turn.weaken)
        if answer is not None and answer.ball is not None:
            # A refused Throw never falls through to an attack on the foe it was for.
            return (self.battle_task(Throw(answer.ball), snapshot, mem)
                    or self.throw_refused(snapshot, mem, answer.ball, turn.species, turn.shiny, turn.can_escape))
        move = None if answer is None else answer.move
        if answer is None and snapshot.party:
            mon = transformed(self.reads.player, snapshot.party[min(active, len(snapshot.party) - 1)])
            move = self.move_choice(snapshot, mon, turn.opponent, None)
            if move is None and not any(mon.pp):
                move = 0  # FIGHT with no PP left is Struggle, which the Core shortcut runs.
        action = move is not None and self.battle_task(Attack(move), snapshot, mem)
        if action:
            return action
        # No move has PP (Struggle) or the game refused the shortcut, so FIGHT is pressed and
        # _move_list picks the move. The cartridge remembers this cursor between turns.
        column, row = self.reads.ui.menu_cursor
        return Action('left' if column > 1 else 'up' if row > 1 else 'a')

    def _move_list(self, snapshot, text, turn):
        """Answer an open list of moves, the battle's own or the forget list.

        The forget list says "Which move should be forgotten?" and draws no info box. The learn flag alone
        does not make a list the forget list: it is saved with the policy, so after a battle fled from the
        FIGHT menu it outlived the learn. The battle's own list ends the flag.
        """
        ui = self.reads.ui
        self.learning = self.learning and 'Which move' in text
        if not snapshot.party:
            return Action('a', 8, 40)
        mon = snapshot.party[min(ui.party_slot if self.learning else self.reads.battle.player_slot,
                                 len(snapshot.party) - 1)]
        answer = None if self.learning else self.wanted(snapshot, turn.catch, turn.weaken)
        if self.learning:
            # The Core shortcut was refused, so the move list is answered directly.
            move = self.learn_slot(mon)
        elif answer is None:
            move = self.move_choice(snapshot, transformed(self.reads.player, mon), turn.opponent, None)
        elif answer.ball is None:
            move = answer.move
        else:
            # The list opened under a foe that gets a ball, as a blind A on a blank box lands on FIGHT
            # unseen. B goes back to the menu, which throws it.
            return Action('b', 8, 24)
        if move == 'keep':
            return Action('b')
        target, cursor = (move or 0) + 1, ui.menu_cursor[1]
        return Action('a' if cursor == target else 'down' if cursor < target else 'up', 8, 40)

    def running_hunt(self):
        """The running hunt as the counted refusal line names it (policies.catch_watch.hunt_name), or None."""
        from ...policies.catch_watch import hunt_name
        from ..postgame import hunt_project
        return hunt_name(hunt_project(self), self.catch_watch.name)

    def watch_catch(self, snapshot, species, catch, refused, floor):
        """A wild battle step's catch for the catch lines (policies.catch_watch): whether a catch rule throws
        at the foe, whether the keep rule refused it and whether the ball floor alone gave the catch up. The
        refusal's reason and the copy's DV rarity, its roll, are read for any refused target, a hunt's or not,
        once a battle."""
        from ...policies.catch_watch import hunt_label
        from ..postgame import hunt_project
        hunt = hunt_label(hunt_project(self, species if self.wild_shiny(snapshot) else None), species)
        refusal = roll = None
        if refused and not self.catch_watch.refused:
            from ..release import catch_worth
            found = catch_worth(self, snapshot, species, dvs=self.reads.enemy.dvs)
            refusal, roll = found.reason, found.rarity
        self.catch_watch.decided(snapshot, SimpleNamespace(catch=catch, kind=None), hunt, refusal, limit=floor,
                                 roll=roll, species=species)

    def wild_species(self, snapshot):
        """The species a throw catches. The native capture routine restores a transformed wild
        opponent as Ditto, whatever it copied, so a Ditto that copied a legendary lead is no legendary.
        Outside a decision there are no reads, and the shown species stands."""
        return 132 if self.reads and self.reads.enemy.transformed else snapshot.enemy_species

    def roamer(self, snapshot):
        """The wild opponent is a roaming beast (quests.roams)."""
        from ..quests import roams
        return roams(self.data, self.wild_species(snapshot))

    @staticmethod
    def wild_shiny(snapshot):
        """The wild opponent is shiny. Trainers' Pokémon and a Ditto's borrowed look never count."""
        return getattr(snapshot, 'in_battle', 0) == 1 and bool(getattr(snapshot, 'enemy_shiny', False))

    def foe_can_leave(self, battle, enemy):
        """Whether the wild foe can end the battle on its own turn. Some species flee on half their turns,
        unless they sleep, are frozen or are held by Mean Look or Spider Web. Others know a move that ends
        it, which fails in the battle types that forbid escape."""
        if enemy is None:
            return False
        if (enemy.species in self.data.often_flees and not enemy.status & SLEEP_OR_FREEZE
                and not self.reads.player.holds_foe):
            return True
        return battle.battle_type not in NO_ESCAPE and any(
            self.data.moves.get(move, {}).get('effect') in LEAVING for move in enemy.moves if move)

    def shiny_miss_reason(self, snapshot, refused=False):
        """Why a wild shiny cannot be caught, in the words of the Red, Blue and Yellow notice. ``refused``
        says the upgrade reserve refused the catch."""
        if not snapshot.can_catch:
            return 'no storage space'
        if refused:
            return 'the last free slot is kept for a better copy'
        if dict(snapshot.pockets['balls']).get(self.data.items['MASTER_BALL']):
            return 'only the Master Ball, kept for a legendary'
        return 'no balls'

    def static_legend(self, snapshot):
        """Lugia, Ho-Oh and Crystal's Tin Tower Suicune: catch rate 3, met once at a fixed spot."""
        from ..quests import static_legend
        return static_legend(self.data, self.wild_species(snapshot))

    def static_capture_move(self, snapshot, mon, pp):
        """Sleep first, then chip a sleeping legendary to half HP without the risk of a KO.

        In Gen II only sleep and freeze raise the catch chance (+10 on a catch rate of 3, against at
        most +3 for low HP), and paralysis would block sleep, so it is never used. Lugia and Ho-Oh
        open with Safeguard and cast it again as it ends, and an awake one Recovers any chip, so while
        Safeguard is up the balls wait: Disable the Safeguard, else chip or stall until it drops.
        ``pp`` is the PP of ``mon``'s moves with a disabled move counted as spent.
        """
        usable = [(index, self.data.moves.get(move, {})) for index, move in enumerate(mon.moves) if pp[index]]
        battle = self.reads.battle
        enemy = self.reads.enemy
        status = enemy.status
        guarded = 'safeguard' in battle.enemy_screens
        types = self.data.species[snapshot.enemy_species]['types']
        sleeper = not status and self.party_sleeper(snapshot)
        if not status and not guarded:
            sleep = [(entry['accuracy'], index) for index, entry in usable if entry.get('effect') == 'EFFECT_SLEEP'
                     and all(self.data.matchups.get((entry['type'], kind), 1) for kind in types)]
            if sleep:
                return max(sleep)[1]
            if sleeper:
                return None
        if guarded and sleeper:
            last = self.data.moves.get(enemy.last_move, {}).get('effect')
            if last == 'EFFECT_SAFEGUARD' and enemy.disabled_move is None:
                disable = next((index for index, entry in usable if entry.get('effect') == 'EFFECT_DISABLE'), None)
                if disable is not None:
                    return disable
        elif not status and any(self.data.moves.get(move, {}).get('effect') in {'EFFECT_HEAL', 'EFFECT_MORNING_SUN'}
                                for move in enemy.moves):
            return None  # Recover undoes the chip, so throw.
        # Each sleep turn spent chipping is a throw lost (13/256 asleep), while half HP adds about 2/256
        # per throw, so chip only while plenty of sleep remains (the low bits count the turns left).
        if status and (snapshot.enemy_hp <= snapshot.enemy_max_hp // 2 or status & 0x07 < 3):
            return None
        if not status and not guarded and snapshot.enemy_hp <= snapshot.enemy_max_hp // 2:
            return None
        options = []
        for index, entry in usable:
            effect = entry.get('effect')
            if not entry.get('power'):
                if guarded and sleeper and ('_UP' in (effect or '') or effect == 'EFFECT_DEFENSE_CURL'):
                    options.append((0, 0, index))  # A harmless stall beats a 3/256 throw.
                continue
            hits = 1 if effect in PLAIN_HITS else {'EFFECT_DOUBLE_HIT': 2, 'EFFECT_MULTI_HIT': 5}.get(effect)
            if not hits:
                continue
            special = entry['type'] >= 20
            defense = enemy.stats[5 if special else 2]
            attack = mon.stats[4 if special else 1]
            factor = 1.5 if entry['type'] in self.data.species[mon.species]['types'] else 1
            for kind in set(types):
                factor *= self.data.matchups.get((entry['type'], kind), 1)
            damage = (((2 * mon.level // 5 + 2) * entry['power'] * attack / max(1, defense)) / 50 + 2) * factor * hits
            # A critical hit doubles damage in Gen II; 2.5x leaves room for that and the top damage roll.
            if effect == 'EFFECT_FALSE_SWIPE':
                options.append((2, 0, index))
            elif 0 < damage * 2.5 < snapshot.enemy_hp:
                options.append((1, damage, index))
        return max(options)[2] if options else None

    def party_sleeper(self, snapshot):
        """Some healthy party Pokémon can still put the static legendary to sleep."""
        types = self.data.species[snapshot.enemy_species]['types']
        return any(mon.hp and not mon.egg and any(pp and self.data.moves.get(move, {}).get('effect') == 'EFFECT_SLEEP'
                                                  and all(self.data.matchups.get((self.data.moves[move]['type'], kind), 1)
                                                          for kind in types)
                                                  for move, pp in zip(mon.moves, mon.pp))
                   for mon in snapshot.party)

    LEARN_PROTECTED = LEARN_KEPT

    def learn_slot(self, mon):
        """The move slot a new level-up move replaces: the weakest unprotected one, or 'keep'."""
        if all(move in self.LEARN_PROTECTED for move in mon.moves):
            return 'keep'
        return min(range(4), key=lambda i: 999 if mon.moves[i] in self.LEARN_PROTECTED
                   else self.data.moves.get(mon.moves[i], {}).get('power', 0))

    def stance_flee(self, snapshot, mem, *, catch, shiny, escape):
        """Start running from this battle when the goal's stance says to flee, else None.

        The stance (planning/stance.py) decides from the goal's kind and the party's HP and PP, and
        fights a battle a map script started (``loadwildmon``). A failed run brings the FIGHT menu back, which counts one failed try. After ``FLEE_TRIES`` of
        them the battle is fought out.
        """
        if self.fleeing:
            # The FIGHT menu came back after a run attempt, so the escape failed.
            self.fleeing = False
            self.flee_tries += 1
            self.flees['failures'] += 1
        # A shiny the Bug-Catching Contest cannot catch is not a plain battle, and contest.control
        # owns it, so the stance sees no wild battle there.
        wild = snapshot.in_battle == 1 and (not shiny or catch or bool(self.shiny_missed))
        encounter = Encounter(wild=wild, wanted=catch, shiny=bool(self.shiny_missed), escape=escape,
                              tries=self.flee_tries, scripted=bool(self.reads and self.reads.battle.from_script))
        kind = getattr(self.goal, 'kind', STORY)
        from ..ledger import battle_ledger
        books = battle_ledger(self.data)
        if stance(kind, encounter, books, goal=getattr(self.goal, 'key', kind),
                  resources=lambda: books.snapshot(snapshot)) is not FLEE:
            return None
        return self.run_away(snapshot, mem)

    def run_away(self, snapshot, mem):
        """Start a run from this battle, which stance_flee counts as a failed try if the FIGHT menu comes back,
        or None when the game refused it recently."""
        action = self.battle_task(Flee(), snapshot, mem)
        if action:
            self.fleeing = True
            self.flees['attempts'] += 1
        return action

    def wanted(self, snapshot, catch, weaken):
        """What the wild foe gets this turn when a catch rule wants it (``catch``), or None when none does: the gentle
        hit ``weaken`` (capture_move) while there is one, else the first ball of ball_labels the bag holds.

        The FIGHT menu and the move list both ask this, so a wanted foe gets one answer whichever is on the screen.
        They once answered apart. In a Gold Headbutt hunt the blank box after "Go!" took the default A press, which
        landed on FIGHT unseen and opened the move list. The list answered as for any foe, with the strongest
        attack, and a level 100 lead's Mega Punch knocked out the level 10 target it held 20 Great Balls for.
        """
        if not catch:
            return None
        if weaken is not None:
            return Wanted(weaken, None)
        labels = [label.casefold() for label in self.ball_labels(snapshot)]
        balls = {self.data.item_names.get(item, '').casefold(): item for item, count in snapshot.pockets['balls'] if count}
        ball = next((balls[label] for label in labels if label in balls), None)
        return None if ball is None else Wanted(None, ball)

    def throw_refused(self, snapshot, mem, ball, species, shiny, escape):
        """What a wanted wild foe gets while the game refuses the Throw shortcut, which blocks it for a minute
        (policy.menus.block). Never an attack.

        The foe does nothing while the menu is open, so a refusal waits out its block on the menu and the Throw is
        asked again, as a run would cost the foe. A second refusal in the same battle runs from an ordinary foe when
        the battle lets the player leave and the stance has tries left. A shiny or a one-time foe (ledger.ONE_CHANCE,
        a battle a map script started) is never run from: each refusal logs a line and the wait goes on. The battle
        timeout bounds that wait (config.BATTLE_TIMEOUT_SECONDS, 15 minutes or about 14 refusals), reloading a save
        from before the battle, and REFUSAL_LIMIT refusals in a row fail the plan first if they come sooner.
        """
        from ...runtime.supervision import REFUSED_SHORTCUT
        from ..ledger import ONE_CHANCE
        until = self.blocked.get(block_key(Throw(ball), getattr(snapshot, 'active_box', None)), -1)
        if until <= self.clock:
            # Not blocked: the catching tutorial takes no input, or the shortcut gave no button this step.
            return Action(None, 0, 24)
        once = shiny or species in ONE_CHANCE or self.reads.battle.from_script
        # A block set before this battle began is no refusal of this foe.
        if until not in self.throw_blocks and until - REFUSED_SHORTCUT.frames >= (self.battle_began or 0):
            self.throw_blocks.add(until)
            if once:
                log.info('A refused Throw at a %s foe, species %d: waiting out the block, refusal %d in this battle',
                         'shiny' if shiny else 'one-time', species, len(self.throw_blocks))
        if len(self.throw_blocks) >= 2 and not once and escape and self.flee_tries < FLEE_TRIES:
            action = self.run_away(snapshot, mem)
            if action:
                return action
        return Action(None, 0, min(600, until - self.clock))

    def battle_task(self, task, snapshot, mem):
        """Start a Core battle shortcut now, or return None when the game refused it recently."""
        if not self.allowed(task, snapshot) or self.reads.battle.battle_type == 3:
            # Battle type 3 is the catching tutorial, which takes no input from the player.
            return None
        self.menu = task
        button = self.menu_step(snapshot, mem)
        if button:
            if isinstance(task, Flee):
                self.runs += 1
            self.catch_watch.pressed('run' if isinstance(task, Flee) else type(task).__name__.lower())
            return Action(None, 0, 24) if button == 'wait' else Action(button, 8, 28)
        if self.menu is task:
            self.menu = None
        return None

    def hopeless_battle(self, snapshot):
        """Whether a trainer battle under way can never be won.

        Nobody standing has an attack with PP that touches the foe, and each still has PP for some
        other move, so not even Struggle is left. A Vaporeon with only Rest and Growl left faced
        Lance's Gyarados this way, and Growl kept the foe from ever knocking it out. An Elixir in
        the bag would restore an attack, so the battle is not lost while one is there. A move that
        borrows another, like Transform or Metronome, may still bring an attack. A level 100 Ditto
        last in line at Koga was reloaded away before it could Transform, and once Transformed it
        was reloaded again for spending the copied attack, though Struggle was a few turns away.
        With no move that wins back HP the foe knocks everyone out in the end, so the battle ends in
        a loss. A Metapod with only Harden left at Falkner was reloaded back into the same battle.
        A healer the foe hits harder each turn than it heals is knocked out in the end too. A level 5
        Hoppip with Splash, Synthesis and Tail Whip, last in line at Chuck, was reloaded back into his
        Poliwrath's battle instead of blacking out and going to train.

        While the trainer sends out the next Pokémon the enemy slot reads species 0, so there is no
        foe to judge yet. A Silver run asked between two of Koga's Pokémon and the check crashed.

        Dream Eater lands only on a sleeping foe, so it counts while the foe sleeps, knows Rest or
        faces a sleep move. Snore lands only from a sleeping user, so it counts while the user
        sleeps, knows Rest or faces a foe with a sleep move. Counter, Mirror Coat and Bide return a
        foe's hit, so they count while the foe knows an attack of the kind they return.
        """
        if snapshot.in_battle != 2 or snapshot.enemy_species not in self.data.species:
            return False
        from ..champion_shop import elixir
        standing = [mon for mon in snapshot.party if mon.hp and not mon.egg]
        if not standing or any(not any(mon.pp) or elixir(self.data, snapshot, mon) for mon in standing):
            return False
        # The emulator asks between presses, so the battlers come from live memory, not one decision's reads.
        memory = getattr(self, 'memory', None)
        battlers = Battlers(memory, self.data.game) if memory is not None else None
        if not any(self.outlasts(snapshot, battlers, mon) for mon in standing):
            return False
        if battlers.player.transformed:
            # A Transformed battler has five PP for each borrowed move, so Struggle is never far off.
            # Only a healer that outlasts the foe gets this far, so the battlers were read for it.
            return False
        foe = battlers.enemy
        known = [move for mon in standing for move in mon.moves] + list(foe.moves)
        effect = {move: self.data.moves.get(move, {}).get('effect') for move in known}

        def lulls(moves):
            return any(effect[move] == 'EFFECT_SLEEP' for move in moves)
        foe_sleeps = foe.status & ASLEEP or REST in foe.moves or any(lulls(mon.moves) for mon in standing)
        hits = {self.data.moves[move]['type'] < 20 for move in foe.moves
                if self.data.moves.get(move, {}).get('power') and effect[move] not in NO_DIRECT_DAMAGE}
        returned = {'EFFECT_COUNTER': True in hits, 'EFFECT_MIRROR_COAT': False in hits, 'EFFECT_BIDE': bool(hits)}

        def lands(mon, move):
            if effect[move] == 'EFFECT_DREAM_EATER':
                return foe_sleeps
            if effect[move] == 'EFFECT_SNORE':
                return mon.status & ASLEEP or REST in mon.moves or lulls(foe.moves)
            if effect[move] in returned:
                return returned[effect[move]]
            return effect[move] in BORROWED_MOVES or self.move_score(move, mon, snapshot) > 0
        return not any(pp and lands(mon, move) for mon in standing for move, pp in zip(mon.moves, mon.pp))

    def outlasts(self, snapshot, battlers, mon):
        """Whether ``mon`` wins back more HP each turn than the foe's best hit takes from it.

        Rest heals fully and then sleeps two turns, so it wins back a third of the maximum each turn.
        Recover and the other full heals win back half, Morning Sun, Synthesis and Moonlight a quarter
        at least, and Leech Seed an eighth of the foe's maximum, unless the foe is Grass. Without the
        battle memory the foe's moves are unknown, so no healer counts and the battle timeout decides.
        A scenario asks before the policy's first step, when it holds no memory yet.
        """
        heals = [(move, self.data.moves[move]['effect']) for move, pp in zip(mon.moves, mon.pp)
                 if pp and self.data.moves.get(move, {}).get('effect') in HEALING_MOVES]
        if not heals or battlers is None:
            return False
        foe = battlers.enemy
        stats = foe.stats
        grass = GRASS in self.data.species.get(snapshot.enemy_species, {}).get('types', ())

        def heal(move, effect):
            if effect == 'EFFECT_LEECH_SEED':
                return 0 if grass else stats[0] / 8
            if effect == 'EFFECT_HEAL':
                return mon.max_hp / (3 if move == REST else 2)
            return mon.max_hp / 4
        attacker, target = foe_attacker(snapshot, foe), party_target(mon)
        hit = max((self.move_score(move, attacker, target) for move in foe.moves), default=0)
        return hit < max(heal(move, effect) for move, effect in heals)

    def move_choice(self, snapshot, mon, opponent, weaken):
        """The move slot to use this turn, or None when no move has PP."""
        disabled = self.reads.player.disabled_move
        options = [(self.move_score(move, mon, opponent), index)
                   for index, move in enumerate(mon.moves) if move and mon.pp[index] and move != disabled]
        if self.collection.get('tower'):
            reflected = {self.data.moves.get(move, {}).get('effect') for move in self.reads.enemy.moves}
            options = [(score * (0.1 if score < snapshot.enemy_hp
                        and ('EFFECT_COUNTER' if self.data.moves[mon.moves[index]]['type'] < 20
                             else 'EFFECT_MIRROR_COAT') in reflected else 1), index)
                       for score, index in options]
        if snapshot.in_battle == 2 and not self.collection.get('tower'):
            normal_available = any(self.data.moves.get(move, {}).get('type') == 0 and mon.pp[index]
                                   and self.move_score(move, mon, opponent) > 0
                                   for index, move in enumerate(mon.moves) if move and move != disabled)
            if normal_available:
                options = [(score * (0.25 if mon.pp[index] <= 5
                                    and self.data.moves[mon.moves[index]]['type'] != 0 else 1), index)
                           for score, index in options]
        recovery = self.recovery_move(snapshot, mon, options) if self.collection.get('tower') else None
        poison = self.poison_move(snapshot, mon, options) if self.collection.get('tower') else None
        for choice in (recovery, poison, weaken):
            if choice is not None:
                return choice
        return max(options)[1] if options else None

    def ball_labels(self, snapshot):
        from ..quests import beasts_roaming, static_wanted
        from ..ledger import master_target
        master = ()
        if self.wild_species(snapshot) in {243, 244, 245, 249, 250, 251}:
            master = ('MASTER BALL',) if master_target(self, snapshot, self.wild_species(snapshot)) else ()
        elif self.wild_shiny(snapshot) and not beasts_roaming(self, snapshot) and not static_wanted(self, snapshot):
            # A shiny may have the Master Ball once every other ball is spent, as it may never be seen
            # again, but not while a legend still to catch needs it.
            master = ('MASTER BALL',)
        labels = master + REGULAR_BALLS if self.roamer(snapshot) else REGULAR_BALLS + master
        # An ordinary catch leaves the Ultra Balls a due Lugia or Ho-Oh trip waits for (quests.reserved_ultras),
        # so with only those left it has no ball to throw. The ball floor asks the same predicate (ledger.spare_throw).
        from ..ledger import keeps_every_ball
        if keeps_every_ball(self, snapshot, self.wild_species(snapshot)):
            return labels
        from ..quests import reserved_ultras
        ultras = dict(snapshot.pockets['balls']).get(self.data.items['ULTRA_BALL'], 0)
        if ultras and ultras <= reserved_ultras(self, snapshot):
            return tuple(label for label in labels if label != 'ULTRA BALL')
        return labels

    def long_odds(self, snapshot, species, active, *, escape):
        """What a catch does when its battler cannot weaken the target and the next throw is under
        1 in 10 (planning.throws): the slot of a party member that can weaken it, LEAVE when nobody can
        and the target is untouched, or None to throw.

        A shiny, a legendary, a roamer, a one-time encounter and a contest catch always get throws, and
        so does a battle with no escape. So does a wild battle a map script started, which a run only
        meets again by talking to it, as the story does with the transmitter's Electrodes. Paralysis
        adds nothing to a Gen II throw, so a member that can only paralyze is not switched in for it.
        """
        from ...planning.throws import GEN2_BALLS, THROW_BAR, gen2_throw
        from ..ledger import ONE_CHANCE
        if self.wild_shiny(snapshot) or species in ONE_CHANCE or snapshot.bug_contest or self.reads.battle.from_script:
            return None
        held = {self.data.item_names.get(item, '').casefold() for item, count in snapshot.pockets['balls'] if count}
        ball = next((label for label in self.ball_labels(snapshot) if label.casefold() in held), None)
        if ball is None:
            return None
        rate, multiplier = self.data.species[species]['catch_rate'], GEN2_BALLS.get(ball, 1)
        enemy = self.reads.enemy
        chance = gen2_throw(rate, multiplier, snapshot.enemy_hp, snapshot.enemy_max_hp, enemy.status)
        if chance >= THROW_BAR:
            return None
        foe = foe_attacker(snapshot, enemy)
        attacks = [move for move in enemy.moves if move]
        for slot, mon in enumerate(snapshot.party):
            if slot == active or mon.egg or mon.hp <= mon.max_hp // 2:
                continue
            # A member the target knocks out in one hit weakens nothing. A level 40 Ursaring on Route 28
            # knocked out three members of level 26 or less in turn, and the run then left it anyway.
            if max((self.move_score(move, foe, party_target(mon)) for move in attacks), default=0) >= mon.hp:
                continue
            move = self.capture_move(snapshot, slot=slot)
            if move is not None and self.data.moves.get(mon.moves[move], {}).get('effect') != 'EFFECT_PARALYZE':
                return slot
        untouched = chance <= gen2_throw(rate, multiplier, snapshot.enemy_max_hp, snapshot.enemy_max_hp, 0)
        return LEAVE if escape and untouched else None

    def capture_move(self, snapshot, slot=None):
        master = self.data.items['MASTER_BALL']
        if (dict(snapshot.pockets['balls']).get(master) and (self.ball_labels(snapshot)[0] == 'MASTER BALL'
                or not any(item != master and count for item, count in snapshot.pockets['balls']))):
            return None
        if not snapshot.party:
            return None
        active = self.reads.battle.player_slot
        mon = snapshot.party[min(active if slot is None else slot, len(snapshot.party) - 1)]
        # A move the foe has disabled is refused with "Disabled!" and the turn never passes, so the battler
        # in now treats it as out of PP. A Psyduck on Route 35 disabled Stun Spore and a catch picked it
        # again for good. A member on the bench is not disabled.
        disabled = self.reads.player.disabled_move if slot is None or slot == active else None
        pp = tuple(0 if move == disabled else count for move, count in zip(mon.moves, mon.pp))
        enemy = self.reads.enemy
        roaming = self.roamer(snapshot)
        # A beast the lead's Mean Look holds cannot flee, so a lead slowed since then still puts it to sleep.
        if (roaming and not self.reads.player.holds_foe
                and mon.stats[3] // (4 if mon.status & 64 else 1) <= enemy.stats[3]):
            return None
        if roaming:
            # Beasts flee after a faster lead moves unless the lead has Mean Looked them or they sleep.
            # Sleep is also the only status that raises the Gen II catch rate, so never paralyze or hit.
            usable = [(index, self.data.moves.get(move, {})) for index, move in enumerate(mon.moves) if pp[index]]
            if not self.reads.player.holds_foe:
                trap = next((index for index, entry in usable if entry.get('effect') == 'EFFECT_MEAN_LOOK'), None)
                if trap is not None:
                    return trap
            if not enemy.status:
                sleep = [(entry['accuracy'], index) for index, entry in usable if entry.get('effect') == 'EFFECT_SLEEP'
                         and all(self.data.matchups.get((entry['type'], kind), 1)
                                 for kind in self.data.species[snapshot.enemy_species]['types'])]
                if sleep:
                    return max(sleep)[1]
            return None
        if self.static_legend(snapshot):
            return self.static_capture_move(snapshot, mon, pp)
        foe = SimpleNamespace(species=snapshot.enemy_species, hp=snapshot.enemy_hp, max_hp=snapshot.enemy_max_hp,
                              status=enemy.status, stats=enemy.stats)
        return self.weakening_move(mon, pp, foe)

    def weakening_move(self, mon, pp, foe):
        """The slot of the move ``mon`` weakens an ordinary wild ``foe`` with, or None: a sleep or paralysis
        move that can land while the foe has no status, else its strongest plain hit that leaves the foe
        standing with a margin for a critical hit, while the foe has over half its HP."""
        types = self.data.species[foe.species]['types']
        if not foe.status:
            for index, move in enumerate(mon.moves):
                entry = self.data.moves.get(move, {})
                if (pp[index] and entry.get('effect') in {'EFFECT_SLEEP', 'EFFECT_PARALYZE'}
                        and all(self.data.matchups.get((entry['type'], kind), 1) for kind in types)):
                    return index
        if foe.hp <= foe.max_hp // 2:
            return None
        options = []
        for index, move in enumerate(mon.moves):
            entry = self.data.moves.get(move, {})
            if not pp[index] or not entry.get('power') or entry.get('effect') not in PLAIN_HITS:
                continue
            special = entry['type'] >= 20
            defense = foe.stats[5 if special else 2]
            attack = mon.stats[4 if special else 1]
            factor = 1.5 if entry['type'] in self.data.species[mon.species]['types'] else 1
            for kind in set(types):
                factor *= self.data.matchups.get((entry['type'], kind), 1)
            damage = (((2 * mon.level // 5 + 2) * entry['power'] * attack / max(1, defense)) / 50 + 2) * factor
            # False Swipe is Normal, so a Ghost takes nothing from it either.
            if damage > 0 and (entry.get('effect') == 'EFFECT_FALSE_SWIPE' or damage * 2.5 < foe.hp):
                options.append((damage, index))
        return max(options)[1] if options else None

    def leaves_wild(self, snapshot, species, level):
        """Whether a catch of a wild ``species`` met at ``level`` would only run, judged before the trip:
        long_odds would answer LEAVE as the battle opens, with the balls held now and the party healed
        (planning.throws). The lead weakens with its own move as the battle does, so its paralysis
        is followed by its plain hits, and the bench must also outlast the foe's strongest hit."""
        from ...planning.throws import GEN2_BALLS, THROW_BAR, gen2_throw, wild_foe, wild_moves
        from ..ledger import ONE_CHANCE
        known = self.data.species.get(species)
        if known is None or species in ONE_CHANCE:
            return False
        held = {self.data.item_names.get(item, '').casefold() for item, count in snapshot.pockets['balls'] if count}
        ball = next((label for label in REGULAR_BALLS if label.casefold() in held), None)
        if ball is None:
            return False
        hp, high, low = wild_foe(known['stats'], level)
        if gen2_throw(known['catch_rate'], GEN2_BALLS.get(ball, 1), hp, hp, 0) >= THROW_BAR:
            return False
        foe = SimpleNamespace(species=species, hp=hp, max_hp=hp, status=0, stats=[hp, *high[1:]])
        attacker = SimpleNamespace(species=species, level=level, stats=[hp, *low[1:]])
        attacks = wild_moves(known['learnset'], level)
        team = [mon for mon in snapshot.party if not mon.egg]
        for slot, mon in enumerate(team):
            pp = tuple(1 if move else 0 for move in mon.moves)
            move = self.weakening_move(mon, pp, foe)
            if slot == 0:
                if (move is not None and self.data.moves.get(mon.moves[move], {}).get('effect') != 'EFFECT_PARALYZE'
                        or self.weakening_move(mon, pp, SimpleNamespace(**{**vars(foe), 'status': PARALYZED})) is not None):
                    return False
                continue
            target = SimpleNamespace(enemy_species=mon.species, enemy_level=mon.level, enemy_hp=mon.max_hp,
                                     enemy_defense=mon.stats[2], enemy_special_defense=mon.stats[5])
            if max((self.move_score(move, attacker, target) for move in attacks), default=0) >= mon.max_hp:
                continue
            if move is not None and self.data.moves.get(mon.moves[move], {}).get('effect') != 'EFFECT_PARALYZE':
                return False
        return True

    def battle_target(self, snapshot, measured=True):
        """The foe in battle as move_score's target. Unless ``measured``, as outside the Battle Tower,
        move_score estimates its defenses from its species."""
        enemy = self.reads.enemy
        target = SimpleNamespace(enemy_species=snapshot.enemy_species, enemy_level=snapshot.enemy_level,
                                 enemy_hp=snapshot.enemy_hp, enemy_status=enemy.status)
        if measured:
            target.enemy_defense, target.enemy_special_defense = enemy.stats[2], enemy.stats[5]
        return target

    def level_lead(self, snapshot):
        """The reorder the running goal's lead calls for, or None to keep the party's order.

        The goal that runs now owns the lead (Goal.lead), and no record another goal left behind decides it.
        A roaming search, a static legendary trip and a prepared Battle Tower challenge lead with the member
        they chose, and a PC errand keeps whoever leads, so none of them is reordered here. Chaotic Escape
        swapped a sleeper and its level 100 lead back and forth for half an hour at a PC. The training walk
        leads with a trainee that has no Exp. Share, then with the member its map calls for (training_lead).
        Every other goal falls to one rule: a trainee with no Exp. Share leads so it joins every battle, then
        the highest-level Pokémon moves to the front once the lead lags well behind it.
        """
        from ..training import level_lead_slot, trainee_slot, training_lead
        owner = self.goal.lead if self.goal is not None else None
        if owner in {'roam', 'static', 'tower', 'keep'}:
            return None
        slot = trainee_slot(self, snapshot)
        if slot is None and owner == 'train':
            slot = training_lead(self, snapshot)
        if slot is None:
            slot = level_lead_slot(snapshot.party)
        if not slot:
            return None
        mon = snapshot.party[slot]
        return Lead(slot, (mon.trainer_id, mon.dvs))

    def trainee_switch(self, snapshot, active):
        """Swap a leading trainee for the strongest healthy partner when it would lose the battle.

        A switch comes before the opponent's move, and every Pokémon sent out shares the experience, so the
        trainee still levels without an Exp. Share. It only happens while the trainee is out, so it never repeats.
        A trainee that leads the training walk with its Exp. Share (training_lead) switches out the same way.

        On the training walk a leading trainee races every wild foe while a partner that can damage it stands
        ready. It compares the turns each side needs to knock the other out (move_score), and a tie goes to the
        foe. A lost race hands the battle to the damaging partner with the most room before the foe's next hit, and
        a won race leaves the level rule below to decide. Three Crystal trainees 16 or 17 levels above a wild foe
        stayed in by level, needed four turns to knock it out against its two, and fainted before any experience.
        A Kingler one or two turns from knocking out each Golbat fought 165 of them and never fell below half,
        where leaving gave half of each battle's experience to partners at level 100, which gain none, so a won
        race keeps the trainee in. With no partner that can damage the foe, the level rule decides.
        A foe that can trap the trainee runs the race in any battle, since a trapped trainee cannot leave once its
        HP runs low: Mean Look in a trainer's battle too, as a Machoke at full HP fell twice to a Golbat's Mean
        Look, Confuse Ray and Wing Attack, six and four turns from knocking it out against three and four. A wild
        foe that knows a move that knocks out its user (EFFECTS.self_ko) takes the trainee from over half its HP to
        none before it can leave at half, as one did 11 times in 14 meetings in Crystal. A trapped trainee that
        loses with no damaging partner gives way to the fighter with the most room unless it can damage the foe.
        Any other member there LEAD_MARGIN above the foe that runs out of HP or
        strong PP mid battle (walk_fighters) gives way to the fighter with the most room, where a spent
        Electrode had used Explosion. A low sleeper that leads on purpose is never above the foe, so it stays.
        Every switch on the walk sends that fighter, so the member sent in is one the walk keeps in.
        """
        from ..ledger import EFFECTS
        from ..training import LEAD_MARGIN, trainee_index, trainee_slot, walk_fighters
        able = walk_fighters(self, snapshot)
        slot = trainee_slot(self, snapshot)
        if slot is None and able:
            slot = trainee_index(self, snapshot)
        if active >= len(snapshot.party):
            return None
        mon = snapshot.party[active]
        if active != slot:
            spent = able and active not in able and mon.level >= snapshot.enemy_level + LEAD_MARGIN
            return max(able, key=able.get) if spent else None
        others = {i: room for i, room in (able or {}).items() if i != active}
        fighter = max(others, key=others.get, default=None)
        foe = self.reads.enemy if fighter is not None else None
        effects = {self.data.moves.get(move, {}).get('effect') for move in foe.moves} if foe is not None else set()
        # Mean Look traps the trainee in any battle. Every other race is for the map's wild foes, and a trainer
        # that stops the walk is left to the level rule below.
        trap = 'EFFECT_MEAN_LOOK' in effects or (effects & EFFECTS.self_ko and snapshot.in_battle == 1)
        if foe is not None and (trap or snapshot.in_battle == 1):
            opponent = self.battle_target(snapshot)
            dealt = max((self.move_score(move, mon, opponent) for move, pp in zip(mon.moves, mon.pp) if pp), default=0)
            attacker, target = foe_attacker(snapshot, foe), party_target(mon)
            received = max((self.move_score(move, attacker, target) for move in foe.moves), default=0)
            if received and (not dealt or math.ceil(snapshot.enemy_hp / dealt) >= math.ceil(mon.hp / received)):
                # A partner that cannot damage this foe would be sent straight back for a trainee that can by the
                # zero-score switch (battle), so only one that can goes in. With none, a trapped trainee that can
                # damage it stays, and one that cannot is never sent back, so the fighter with the most room goes.
                damaging = {i: room for i, room in others.items()
                            if any(pp and self.move_score(move, snapshot.party[i], opponent)
                                   for move, pp in zip(snapshot.party[i].moves, snapshot.party[i].pp))}
                if trap:
                    return max(damaging, key=damaging.get, default=None) if damaging or dealt else fighter
                if damaging:
                    return max(damaging, key=damaging.get)
        if mon.level >= snapshot.enemy_level + LEAD_MARGIN and mon.hp * 2 > mon.max_hp:
            return None
        if fighter is not None:
            return fighter
        healthy = [i for i, row in enumerate(snapshot.party) if i != active and not row.egg and row.hp * 4 > row.max_hp]
        best = max(healthy, key=lambda i: snapshot.party[i].level, default=None)
        return best if best is not None and snapshot.party[best].level > mon.level else None

    def walk_send(self, snapshot, scores, slots):
        """The member of ``slots`` with the best move score (``scores``, by party slot), the one the switch after a
        faint and the switch away from a member that cannot damage the foe send in, or None with no slot.

        On the training walk it picks among the walk fighters that can damage the foe (walk_fighters), so a
        trainee too low to lead, which holds its Exp. Share behind them, is never sent into a battle it may not
        survive. Its faint alone would send the party to heal (training_spent). With no such fighter, the best
        score decides, as it does off the walk."""
        from ..training import walk_fighters
        able = walk_fighters(self, snapshot) or {}
        damaging = [i for i in slots if i in able and scores[i] > 0]
        return max(damaging or slots, key=scores.__getitem__, default=None)

    def tower_switch(self, snapshot, active):
        if active >= len(snapshot.party):
            return None
        foe = self.reads.enemy
        enemy = foe_attacker(snapshot, foe)
        moves = foe.moves
        opponent = self.battle_target(snapshot)
        rows = []
        for slot, mon in enumerate(snapshot.party):
            if not mon.hp or mon.egg:
                continue
            received = max((self.move_score(move, enemy, party_target(mon)) for move in moves), default=0)
            dealt = max((self.move_score(move, mon, opponent) for move, pp in zip(mon.moves, mon.pp) if pp), default=0)
            rows.append((slot, received / mon.hp, dealt, received))
        current = next((row for row in rows if row[0] == active), None)
        if current is None:
            return None
        healing = any(self.data.moves.get(move, {}).get('effect') in {'EFFECT_HEAL', 'EFFECT_MORNING_SUN',
                      'EFFECT_MOONLIGHT', 'EFFECT_SYNTHESIS'} for move in moves)
        if (healing and not foe.status and 92 not in snapshot.party[active].moves
                and not {3, 9}.intersection(self.data.species[snapshot.enemy_species]['types'])
                and current[2] * 2 < snapshot.enemy_hp):
            poison = next((slot for slot, _, _, received in rows
                           if slot != active and {92, 105} <= set(snapshot.party[slot].moves)
                           and snapshot.party[slot].pp[snapshot.party[slot].moves.index(92)]
                           and snapshot.party[slot].hp > received * 2.25), None)
            if poison is not None:
                return poison
        if current[1] < 0.65:
            return None
        def speed(mon):
            return mon.stats[3] / (4 if getattr(mon, 'status', 0) & 64 else 1)
        if current[2] >= snapshot.enemy_hp and speed(snapshot.party[active]) >= enemy.stats[3]:
            return None
        candidates = []
        for slot, danger, dealt, received in rows:
            mon = snapshot.party[slot]
            margin = 1.25 if speed(mon) >= enemy.stats[3] else 2.25
            if (slot != active and danger < current[1] * 0.65 and mon.hp > received * margin
                    and dealt >= snapshot.enemy_hp * 0.15):
                candidates.append((dealt / max(1, snapshot.enemy_hp) - danger, slot))
        return max(candidates)[1] if candidates else None

    def poison_move(self, snapshot, mon, options):
        if self.reads.enemy.status or {3, 9}.intersection(self.data.species[snapshot.enemy_species]['types']):
            return None
        if max((score for score, _ in options), default=0) * 2 >= snapshot.enemy_hp:
            return None
        return next((i for i, move in enumerate(mon.moves) if mon.pp[i]
                     and self.data.moves.get(move, {}).get('effect') == 'EFFECT_TOXIC'
                     and any(index == i for _, index in options)), None)

    def recovery_move(self, snapshot, mon, options):
        player, foe = self.reads.player, self.reads.enemy
        slot = next((i for i, move in enumerate(mon.moves) if mon.pp[i]
                     and self.data.moves.get(move, {}).get('effect') == 'EFFECT_HEAL'), None)
        if slot is None or player.disabled_move == mon.moves[slot]:
            return None
        reflected = {self.data.moves.get(move, {}).get('effect') for move in foe.moves}
        attacks = [self.data.moves.get(move, {}) for move in mon.moves if self.data.moves.get(move, {}).get('power')]
        if (foe.status & 8 and attacks
                and all(('EFFECT_COUNTER' if move['type'] < 20 else 'EFFECT_MIRROR_COAT') in reflected for move in attacks)):
            return slot
        hp, maximum = player.hp, player.stats[0]
        if not 0 < hp < maximum * 0.55 or max((score for score, _ in options), default=0) >= snapshot.enemy_hp:
            return None
        target = SimpleNamespace(enemy_species=mon.species, enemy_level=mon.level, enemy_hp=hp,
            enemy_defense=player.stats[2], enemy_special_defense=player.stats[5], enemy_status=player.status)
        attacker = foe_attacker(snapshot, foe)
        damage = max((self.move_score(move, attacker, target) for move in foe.moves), default=0)
        return slot if damage < maximum / 2 else None

    def move_score(self, mid, mon, snapshot):
        """The damage ``mon`` deals the target with move ``mid``, on average.

        ``mon`` needs its species, level and stats, and its status, DVs and friendship count when it
        has them. A stand-in for an opponent's Pokémon has the friendship all of them battle with.
        ``snapshot`` is the target: its species and level, and its HP, defenses and status when known.
        Dream Eater lands only on a sleeping target and Snore only from a sleeping user. Counter,
        Mirror Coat and Bide deal no damage of their own. A one-hit knockout has no listed power,
        fails on a higher-level target and gains 2 in 255 accuracy for each level the target is lower.
        """
        move = self.data.moves.get(mid, {})
        effect = move.get('effect')
        if not move.get('power') and effect != 'EFFECT_OHKO':
            return 0
        if effect == 'EFFECT_DREAM_EATER':
            if not getattr(snapshot, 'enemy_status', 0) & ASLEEP:
                return 0
        elif effect == 'EFFECT_SNORE':
            if not getattr(mon, 'status', 0) & ASLEEP:
                return 0
        elif effect in NO_DIRECT_DAMAGE:
            return 0
        kind, power = move_power(self.data, move, getattr(mon, 'dvs', None),
                                 getattr(mon, 'friendship', ENEMY_FRIENDSHIP))
        factor = 1
        for target_type in set(self.data.species.get(snapshot.enemy_species, {}).get('types', [])):
            factor *= self.data.matchups.get((kind, target_type), 1)
        if not factor:
            return 0
        accuracy = move.get('accuracy', 100) / 100
        level, hp = getattr(snapshot, 'enemy_level', mon.level), getattr(snapshot, 'enemy_hp', 0)
        if effect == 'EFFECT_OHKO':
            if level > mon.level:
                return 0
            accuracy = min(255, move.get('accuracy', 100) * 255 // 100 + 2 * (mon.level - level)) / 255
        fixed = fixed_damage(effect, power, mon.level, hp)
        if fixed is not None:
            return fixed * accuracy
        attack = mon.stats[1 if kind < 20 else 4]
        if kind < 20 and getattr(mon, 'status', 0) & 16:
            attack /= 2
        enemy = self.data.species.get(snapshot.enemy_species, {}).get('stats', [50] * 6)
        defense = getattr(snapshot, 'enemy_defense' if kind < 20 else 'enemy_special_defense', None)
        if defense is None:
            defense = (enemy[2 if kind < 20 else 5] + 8) * 2 * level / 100 + 5
        if effect == 'EFFECT_SELFDESTRUCT':
            # Selfdestruct and Explosion halve the target's defense.
            defense /= 2
        stab = 1.5 if kind in self.data.species[mon.species]['types'] else 1
        score = ((2 * mon.level / 5 + 2) * power * attack / max(1, defense) / 50 + 2) * factor * stab * accuracy
        score *= HITS.get(effect, 1)
        if effect == 'EFFECT_SELFDESTRUCT':
            score *= 0.1
        # A move that charges first, or one that must recharge after a hit that does not knock out.
        if effect in CHARGING or effect == 'EFFECT_HYPER_BEAM' and score < hp:
            score *= 0.5
        return score
