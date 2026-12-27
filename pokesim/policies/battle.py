"""Generation I battle estimates and resource decisions.

Damage scores are estimates, not an exhaustive battle simulator. They use the
live battle stats, Generation I type categories, accuracy, and special effects.
"""
from dataclasses import dataclass, replace

from pokecore.dvs import hp_dv
from pokecore.gen1_battle_power import calculated_stat

from ..planning.boss import fighting
from ..planning.stance import FLEE, HUNT, STORY, TRAVEL, Encounter, stance
from ..planning.throws import THROW_BAR, gen1_throw
from ..ram import PartyMon
from ..strategy_data import ITEMS, MAPS, MATCHUPS, MOVES, PRICES, SPECIES

from pokecore.gen1 import (BIT_BADLY_POISONED, BIT_CONFUSED, BIT_SEEDED, BIT_TRANSFORMED, CANNOT_MOVE, W_BATTLE_MON,
                           W_ENEMY_BATTLE_STATUS1, W_ENEMY_BATTLE_STATUS2, W_ENEMY_MON, W_ENEMY_SPECIES2,
                           W_ENEMY_TOXIC_COUNTER, W_PLAYER_DISABLED_MOVE)
from pokecore.gen1 import W_ENEMY_BATTLE_STATUS3 as W_ENEMY_STATUS3

TRANSFORMED = 1 << BIT_TRANSFORMED
# The map and the opponent byte of the story's ghost in Pokémon Tower, a Marowak.
STORY_GHOST = (MAPS['POKEMON_TOWER_6F'], next(sid for sid, data in SPECIES.items() if data.get('name') == 'MAROWAK'))
BALLS = (ITEMS["POKE_BALL"], ITEMS["GREAT_BALL"], ITEMS["ULTRA_BALL"])
# Attacks a catch never weakens with: they cost the user, as recoil and a missed Jump Kick do, knock out
# at once, or hit too often to judge.
# The last three keep hitting after the turn they are picked. Rage hits until the battle ends and the
# battle menu never comes back, Thrash and Petal Dance hit for 2 or 3 turns with no menu, and a trapping
# move repeats its hit 2 to 5 times whatever FIGHT picks next (pokered engine/battle/core.asm 293 to 315).
RISKY_CHIPS = ('EXPLODE_EFFECT', 'RECOIL_EFFECT', 'JUMP_KICK_EFFECT', 'OHKO_EFFECT', 'TWO_TO_FIVE_ATTACKS_EFFECT',
               'RAGE_EFFECT', 'THRASH_PETAL_DANCE_EFFECT', 'TRAPPING_EFFECT')
# Hits a foe met once never takes either (priced_hit): a confusion self-hit, or the second tick of wear a
# charge or a recharge turn brings, can knock out the foe the hit left standing.
UNPRICED_CHIPS = ('CONFUSION_SIDE_EFFECT', 'CHARGE_EFFECT', 'FLY_EFFECT', 'HYPER_BEAM_EFFECT')
# Side effects that burn or poison a foe with no status, which then wears it after every turn.
NEW_WEAR = ('BURN_SIDE_EFFECT1', 'BURN_SIDE_EFFECT2', 'POISON_SIDE_EFFECT1', 'POISON_SIDE_EFFECT2', 'TWINEEDLE_EFFECT')
# The Pokédex numbers a catch always throws at: Snorlax and the four legends, each met only once.
ONE_TIME = (143, 144, 145, 146, 150)
LEGENDARIES = (144, 145, 146, 150)
# The move effect that ends a wild battle on the user's turn: Whirlwind, Roar and Teleport.
LEAVES = 'SWITCH_AND_TELEPORT_EFFECT'
# Self-Destruct and Explosion knock out their user, which ends a wild battle with nothing to catch.
KNOCKS_OUT_USER = 'EXPLODE_EFFECT'
# Moves that hit twice in one turn. The second hit repeats the first one's damage and critical.
TWO_HITS = ('ATTACK_TWICE_EFFECT', 'TWINEEDLE_EFFECT')
# The badge bit that raises each battle stat by an eighth when a party member is sent out: Boulder for
# Attack, Thunder for Defense, Soul for Speed and Volcano for Special.
BADGE_STATS = (('attack', 0), ('defense', 2), ('speed', 4), ('special', 6))
WEAKEN = 'Weaken the catch with a hit whose worst ordinary roll leaves it standing'
PRICED_OUT = 'Throw as it stands, since no hit raises the catch chance once a critical knockout is priced in'
# Balls a hunt stocks while the purse stays above funds_needed. Postgame hunts on three Red saves threw
# about five Ultra Balls a catch, so the collecting 15 sent them to a mart after every catch.
HUNT_STOCK = 30
HM_MOVES = {15, 19, 57, 70, 148}
FROZEN = 32
# Poison and burn wear a foe down every turn. Asleep is bits 0 to 2.
WEARING = 8 | 16
ASLEEP_OR_FROZEN = 7 | FROZEN
# The game's attack once every move is out of PP: Normal, so it cannot touch a Ghost.
STRUGGLE = 165
HOPELESS = 'Nobody here can act and this foe never attacks, so only an earlier save ends the battle'
HEALING = {ITEMS["POTION"]: 20, ITEMS["SUPER_POTION"]: 50, ITEMS["HYPER_POTION"]: 200,
           ITEMS["MAX_POTION"]: 999, ITEMS["FULL_RESTORE"]: 999,
           ITEMS["FRESH_WATER"]: 50, ITEMS["SODA_POP"]: 60, ITEMS["LEMONADE"]: 80}
CURES = {ITEMS["ANTIDOTE"]: 8, ITEMS["BURN_HEAL"]: 16, ITEMS["ICE_HEAL"]: 32,
         ITEMS["AWAKENING"]: 7, ITEMS["PARLYZ_HEAL"]: 64, ITEMS["FULL_HEAL"]: 127, ITEMS["FULL_RESTORE"]: 127}


@dataclass(frozen=True)
class Foe(PartyMon):
    """The battler across, with what its battle bytes add. ``form`` is the species in battle, which
    differs from ``species`` once Transform copied the player's. ``seeded`` and ``confused`` say Leech
    Seed or confusion is on it, and ``toxic`` is its Toxic counter while Toxic is on, else None."""
    form: int = 0
    seeded: bool = False
    toxic: int | None = None
    confused: bool = False


def read_battler(mem, base):
    b = bytes(mem[base:base + 29])
    word = lambda i: int.from_bytes(b[i:i + 2], "big")
    pp = [v & 63 for v in b[25:29]]
    if base == W_BATTLE_MON:
        # The upper nibble is a one-based move slot, the lower nibble counts turns.
        disabled = (mem[W_PLAYER_DISABLED_MOVE] >> 4) - 1
        if 0 <= disabled < len(pp):
            pp[disabled] = 0
    stats = (word(1), word(15), b[14], "", b[4], (b[5], b[6]), tuple(b[8:12]), tuple(pp),
             word(17), word(19), word(21), word(23))
    if base != W_ENEMY_MON:
        return PartyMon(b[0], *stats)
    # Transform copies the player's species over the foe's, and species2 keeps the one that was met.
    species = mem[W_ENEMY_SPECIES2] if mem[W_ENEMY_STATUS3] & TRANSFORMED else b[0]
    return Foe(species, *stats, dvs=enemy_dvs(mem), form=b[0], seeded=bool(mem[W_ENEMY_BATTLE_STATUS2] >> BIT_SEEDED & 1),
               toxic=mem[W_ENEMY_TOXIC_COUNTER] if mem[W_ENEMY_STATUS3] >> BIT_BADLY_POISONED & 1 else None,
               confused=bool(mem[W_ENEMY_BATTLE_STATUS1] >> BIT_CONFUSED & 1))


def enemy_dvs(mem):
    """The wild Pokémon's DVs, ordered HP, Attack, Defense, Speed, Special as stored copies are."""
    attack, defense = mem[W_ENEMY_MON + 12] >> 4, mem[W_ENEMY_MON + 12] & 15
    speed, special = mem[W_ENEMY_MON + 13] >> 4, mem[W_ENEMY_MON + 13] & 15
    return (hp_dv(attack, defense, speed, special), attack, defense, speed, special)


def effectiveness(move_type, defender_types):
    factor = 1.0
    for typ in set(defender_types):
        factor *= MATCHUPS.get((move_type, typ), 1.0)
    return factor


def foe_never_attacks(enemy, mon):
    """True when a trainer's Pokémon will only ever use a move that does nothing.

    The trainer routine favours any move whose type is super effective, even one without power.
    Rest and Agility are Psychic, so Lorelei's Dewgong rests and Lance's Dragonair speeds up forever
    against a Poison or Fighting partner, and a partner who cannot act is never knocked out."""
    favoured = [MOVES[mid] for mid in enemy.moves if mid in MOVES and effectiveness(MOVES[mid]['type'], mon.types) > 1]
    return bool(favoured) and not any(move['power'] for move in favoured)


def hurts(mon, enemy):
    """Whether ``mon`` can wear ``enemy`` down with what it has PP for: an attack that connects, poison
    that takes, or Dream Eater behind its own sleep move. A poisoned or burned foe is worn down already.
    With every move out of PP the game uses Struggle."""
    if enemy.status & WEARING:
        return True
    usable = [mid for mid, pp in zip(mon.moves, mon.pp) if mid in MOVES and pp] or [STRUGGLE]
    sleeps = any(MOVES[mid]['effect'] == 'SLEEP_EFFECT' for mid in usable)
    for mid in usable:
        move = MOVES[mid]
        if damage(mid, mon, enemy) > 0:
            return True
        if move['effect'] == 'DREAM_EATER_EFFECT' and sleeps and effectiveness(move['type'], enemy.types):
            return True
        if move['effect'] == 'POISON_EFFECT' and not enemy.status and 3 not in enemy.types:
            return True
    return False


def spent(mon):
    """Whether a move it knows is out of PP. A Kakuna that only ever had Harden is not spent."""
    return any(mid and not pp for mid, pp in zip(mon.moves, mon.pp))


def turn_never_comes(me, pick):
    """Whether the game skips this battler's turn with no end in sight. Sleep and freeze skip the turn, and
    nothing counts freeze down. Sleep counts down on the battler's own turn, which ends before the count
    while the pick byte holds CANNOT_MOVE. A foe's trapping move writes it there, and the battle loop gives
    a sleeper no move pick that would replace it (pokered engine/battle/core.asm 310 to 321, 3076 to 3079
    and 3331). ``pick`` is the player's pick byte, pokecore.gen1.W_PLAYER_SELECTED_MOVE."""
    counts_down = me.status & 7 and pick != CANNOT_MOVE
    return bool(me.status & ASLEEP_OR_FROZEN) and not counts_down


def lose_attempt(snapshot, enemy, active, slot):
    """Nobody can end the battle and this foe never knocks the battler out. A partner it does attack
    loses the attempt instead, and the blackout heals everyone at a Pokémon Center."""
    targets = [(max((damage(mid, enemy, mon) for mid in enemy.moves if mid), default=0) / mon.hp, i)
               for i, mon in enumerate(snapshot.party)
               if i != active and mon.hp > 0 and not foe_never_attacks(enemy, mon)]
    if targets:
        return Decision("switch", max(targets)[1], reason="Nobody can act, so let the foe end an attempt that cannot be won")
    return Decision("fight", slot, reason=HOPELESS, hopeless=True)


def battle_stats(move, attacker, defender):
    """The attack and the defense the cartridge divides for ``move``: Attack over Defense for a physical
    type and Special over Special for a special one, both quartered once either is over 255 (pokered
    GetDamageVarsForPlayerAttack), and the defense halved for Self-Destruct and Explosion
    (CalculateDamage)."""
    physical = move['type'] < 20
    attack = attacker.attack if physical else attacker.special
    defense = defender.defense if physical else defender.special
    if attack > 255 or defense > 255:
        attack, defense = max(1, attack >> 2 & 255), defense >> 2 & 255
    if move['effect'] == 'EXPLODE_EFFECT':
        defense = max(1, defense // 2)
    return attack, defense


def damage_division_safe(move_id, attacker, defender):
    """Reject attacks whose scaled defensive stat becomes a zero divisor in Gen I."""
    move = MOVES.get(move_id)
    if not move or not move['power'] or move['effect'] == 'OHKO_EFFECT':
        return True
    return battle_stats(move, attacker, defender)[1] > 0


def critical_odds(move_id, attacker):
    """The chance one hit of ``move_id`` is critical. Generation I uses species base Speed and gives these
    moves a much higher critical rate."""
    base_speed = SPECIES.get(attacker.species, {}).get("stats", [0, 0, 0, attacker.speed])[3]
    threshold = base_speed // 2
    if MOVES[move_id]["name"] in ("RAZOR_LEAF", "SLASH", "CRABHAMMER", "KARATE_CHOP"):
        threshold *= 8
    return min(255, threshold) / 256


def damage(move_id, attacker, defender, worst=False, critical=False):
    """Expected connected-hit damage before accuracy, including common special moves. ``worst`` gives the
    worst ordinary hit instead: the top damage roll and every hit of a multi-hit move. It assumes no
    critical, but keeps the expected critical share, so it never falls under the expected hit.
    ``critical`` makes every hit critical, so with ``worst`` it gives the worst critical hit."""
    move = MOVES.get(move_id)
    if not move:
        return 0.0
    name, effect = move["name"], move["effect"]
    # These set their damage and skip the type chart, so a Ghost takes them too (pokered SetDamageEffects).
    # Night Shade's data power is 0, so they come before the power check.
    if name in ("SEISMIC_TOSS", "NIGHT_SHADE"):
        return float(attacker.level)
    if name in ("SONICBOOM", "DRAGON_RAGE"):
        return 20.0 if name == "SONICBOOM" else 40.0
    if name == "SUPER_FANG":
        return float(max(1, defender.hp // 2))
    if name == "PSYWAVE":
        # A roll under one and a half times the user's level.
        return max(1.0, attacker.level * 3 // 2 - 1.0 if worst else attacker.level * 0.75)
    if not move["power"]:
        return 0.0
    # Generation I Dream Eater does nothing unless the target is asleep (status bits 0-2).
    if effect == "DREAM_EATER_EFFECT" and not getattr(defender, "status", 0) & 7:
        return 0.0
    factor = effectiveness(move["type"], defender.types)
    if not factor:
        return 0.0
    if effect == "OHKO_EFFECT":
        return float(defender.hp) if attacker.speed >= defender.speed else 0.0
    # The Gen I data gives Counter no effect and a power of 1, so only its name marks it.
    if effect == "BIDE_EFFECT" or name == "COUNTER":
        return 0.0
    attack, defense = battle_stats(move, attacker, defender)
    power, same_type = move["power"], move["type"] in attacker.types

    def top_roll(level):
        # A critical doubles the level. The sum stops at 997 before the 2 is added, and the same type
        # adds half, rounded down (pokered CalculateDamage and AdjustDamageForMoveType).
        dealt = min(997, (2 * level // 5 + 2) * power * max(1, attack) // max(1, defense) // 50) + 2
        return (dealt + dealt // 2 if same_type else dealt) * factor

    chance = critical_odds(move_id, attacker)
    raw = top_roll(2 * attacker.level)
    if not critical:
        raw = (1 - chance) * top_roll(attacker.level) + chance * raw
    # The damage roll runs from 217 to 255 out of 255.
    raw *= 1 if worst else 0.925
    if effect in TWO_HITS:
        raw *= 2
    elif effect == "TWO_TO_FIVE_ATTACKS_EFFECT":
        # Three hits on average, and five one turn in eight.
        raw *= 5 if worst else 3
    return raw


def move_score(move_id, attacker, defender, used_status=()):
    move = MOVES.get(move_id)
    if not move:
        return -1.0
    accuracy = min(255, move["accuracy"] * 255 // 100) / 256
    connected = damage(move_id, attacker, defender)
    if connected:
        score = min(connected, defender.hp) * accuracy
        if connected >= defender.hp:
            score += defender.hp * accuracy * 0.35
        if move["effect"] in ("CHARGE_EFFECT", "FLY_EFFECT") or move["name"] == "DIG":
            score *= 0.55
        if move["effect"] == "HYPER_BEAM_EFFECT" and connected < defender.hp:
            score *= 0.6
        if move["effect"] == "RECOIL_EFFECT":
            score -= min(connected, defender.hp) * 0.25
        if move["effect"] == "EXPLODE_EFFECT":
            score -= attacker.hp * 1.5
        return score
    if move_id in used_status:
        return -0.5
    effect = move["effect"]
    if effect in ("SLEEP_EFFECT", "PARALYZE_EFFECT", "POISON_EFFECT"):
        if defender.status or not effectiveness(move["type"], defender.types):
            return -0.5
        if effect == "POISON_EFFECT" and 3 in defender.types:
            return -0.5
        return min(defender.hp * 0.25, 15) * accuracy
    if effect == "HEAL_EFFECT" and attacker.hp < attacker.max_hp * 0.5:
        return (attacker.max_hp - attacker.hp) * 0.65
    if effect.endswith(("UP1_EFFECT", "UP2_EFFECT", "DOWN1_EFFECT", "DOWN2_EFFECT")):
        return 2.0 if defender.hp > 15 else 0.0
    return -0.25


def throw_chance(rate, ball, enemy, hp=None):
    """The chance one throw of ``ball``, an item, catches ``enemy`` at ``hp``, or as it stands."""
    name = ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL')[BALLS.index(ball)]
    return gen1_throw(rate, name, enemy.hp if hp is None else hp, enemy.max_hp, enemy.status)


def long_odds(rate, ball, enemy):
    """Whether one throw of ``ball`` catches ``enemy`` as it stands less than one time in ten."""
    return throw_chance(rate, ball, enemy) < THROW_BAR


def calming(mid, enemy):
    """Whether move ``mid`` puts ``enemy`` to sleep or paralyzes it, which helps a catch."""
    move = MOVES.get(mid, {})
    return move.get('effect') in ('SLEEP_EFFECT', 'PARALYZE_EFFECT') and bool(effectiveness(move['type'], enemy.types))


def wear_ticks(mon, turns=1):
    """How many times poison or burn and a Leech Seed take from ``mon`` over its next ``turns`` turns."""
    return turns * ((1 if mon.status & WEARING else 0) + bool(getattr(mon, 'seeded', False)))


def wear(mon, turns=1):
    """What poison or burn and a Leech Seed take from ``mon`` over its next ``turns`` turns, a sixteenth of its
    HP a tick. Toxic multiplies each tick by its counter, which rises first, and a Leech Seed tick uses and
    raises the same counter (pokered HandlePoisonBurnLeechSeed_DecreaseOwnHP)."""
    base, ticks, counter = max(1, mon.max_hp // 16), wear_ticks(mon, turns), getattr(mon, 'toxic', None)
    return base * ticks if counter is None else base * sum(range(counter + 1, counter + ticks + 1))


def worn(mon, turns=1):
    """``mon`` after ``turns`` turns of wear, with its Toxic counter moved on."""
    changes = {'hp': max(0, mon.hp - wear(mon, turns))}
    if getattr(mon, 'toxic', None) is not None:
        changes['toxic'] = mon.toxic + wear_ticks(mon, turns)
    return replace(mon, **changes)


def gentle_hit(mid, mon, enemy):
    """Whether ``mon`` can weaken a catch with move ``mid``: a safe attack whose worst ordinary hit leaves
    ``enemy`` standing, after the poison or burn it takes. weakened_catch prices a critical."""
    if not mid or MOVES.get(mid, {}).get('effect') in RISKY_CHIPS or not damage_division_safe(mid, mon, enemy):
        return False
    hit = damage(mid, mon, enemy, worst=True)
    return 0 < hit and hit + wear(enemy) < enemy.hp


def unmodified(enemy):
    """``enemy`` with the Attack, Defense, Speed and Special a critical hit on it uses: the cartridge
    recomputes them from the species, level and DVs with no stat experience, so a raised stat stage does
    not count (pokered GetEnemyMonStat). A transformed foe uses the species it turned into, whose DVs
    Transform copied too. A foe read without DVs keeps the stats it has."""
    base = SPECIES.get(getattr(enemy, 'form', 0) or enemy.species, {}).get('stats')
    if not base or len(enemy.dvs) != 5:
        return enemy
    attack, defense, speed, special = (calculated_stat(stat, enemy.level, dv, 0)
                                       for stat, dv in zip(base[1:], enemy.dvs[1:]))
    return replace(enemy, attack=attack, defense=defense, speed=speed, special=special)


def sent_out(mon, badges):
    """Party member ``mon`` with the battle stats it has once sent out: an eighth more for each badge
    in BADGE_STATS, up to 999."""
    return replace(mon, **{stat: min(999, getattr(mon, stat) * 9 // 8)
                           for stat, bit in BADGE_STATS if badges >> bit & 1})


def gentle_odds(mid, mon, enemy, party=None):
    """The chance a gentle hit of ``mid`` from battler ``mon`` leaves ``enemy`` standing, and the HP its
    expected hit leaves. Generation I rolls the critical and the damage once a move and each hit of a
    two-hit move repeats them, so one critical roll decides whether every hit at the critical top roll
    knocks the foe out. A critical uses ``party``, the battler's party copy, against the foe's unmodified
    stats, so a stat stage or a badge on either side never hides a knockout. A critical that leaves the foe
    where its own turn can knock it out (knocks_itself_out) counts as that knockout."""
    top = damage(mid, party or mon, unmodified(enemy), worst=True, critical=True)
    falls = top + wear(enemy) >= enemy.hp or knocks_itself_out(enemy, mon, enemy.hp - top, party)
    standing = 1 - critical_odds(mid, mon) if falls else 1.0
    return standing, max(1, enemy.hp - int(damage(mid, mon, enemy)))


def weakened_catch(mid, mon, enemy, rate, ball, party=None):
    """The chance one throw of ``ball`` catches ``enemy`` after a gentle hit of ``mid``, times the chance no
    critical hit knocks it out first (gentle_odds)."""
    standing, left = gentle_odds(mid, mon, enemy, party)
    return standing * throw_chance(rate, ball, enemy, left)


def bag_catch(items, rate, enemy, hp=None, master=False, throws=float('inf'), hit=False):
    """The chance the balls in ``items`` catch ``enemy`` at ``hp``, or as it stands, within ``throws``
    throws. The battle throws its best ball first and a ``master`` Ball the foe may take last, or on the
    last turn the foe's wear leaves it standing (choose_battle), which catches for sure. The foe's wear
    comes after each miss, and after a ``hit`` before the first throw, so a ball thrown once the foe would
    have fainted counts nothing."""
    caught, missed = 0.0, 1.0
    for ball, left in bag_throws(items, enemy, hp, master, throws, hit):
        if ball == ITEMS['MASTER_BALL']:
            # Every throw before it found the foe standing, so the Master Ball makes the catch sure.
            return 1.0
        chance = throw_chance(rate, ball, enemy, left)
        caught, missed = caught + missed * chance, missed * (1 - chance)
    return caught


def bag_throws(items, enemy, hp=None, master=False, throws=float('inf'), hit=False):
    """The balls bag_catch throws, in order, each with the foe's HP when it is thrown. A Master Ball ends them."""
    hp = enemy.hp if hp is None else hp
    order = [ball for ball in reversed(BALLS) for item, qty in items if item == ball for _ in range(qty)]
    for turn, ball in enumerate(order + [ITEMS['MASTER_BALL']] * master, hit):
        left = hp - wear(enemy, turn)
        if turn - hit >= throws or left <= 0:
            return
        if master and hp - wear(enemy, turn + 1) <= 0:
            ball = ITEMS['MASTER_BALL']
        yield ball, left
        if ball == ITEMS['MASTER_BALL']:
            return


def knocks_itself_out(enemy, target, hp=None, party=None):
    """Whether the foe's own turn into battler ``target`` can knock it out at ``hp``, or as it stands, with
    its wear after: an explosion, a recoil move's quarter of the most it can deal, which stops at
    ``target``'s HP, or the 1 a missed Jump Kick costs. Its critical uses ``party``, the target's party
    copy, as in gentle_odds."""
    hp = enemy.hp if hp is None else hp
    for mid in enemy.moves:
        effect = MOVES.get(mid, {}).get('effect') if mid else None
        if effect == KNOCKS_OUT_USER:
            return True
        if effect == 'RECOIL_EFFECT':
            top = max(damage(mid, enemy, target, worst=True),
                      damage(mid, unmodified(enemy), party or target, worst=True, critical=True))
            cost = max(1, int(min(top, target.hp)) // 4)
        elif effect == 'JUMP_KICK_EFFECT':
            cost = 1
        else:
            continue
        if cost + wear(enemy) >= hp:
            return True
    return False


def unpriced_risk(mid, mon, enemy, party=None):
    """Whether a gentle hit of ``mid`` from battler ``mon`` risks a knockout no price covers, so a wanted foe
    never takes it: the foe is confused, the move is in UNPRICED_CHIPS or in NEW_WEAR while the foe has no
    status, or the foe's own turn after the hit's worst ordinary roll can knock it out (knocks_itself_out).
    A critical before that turn is priced (gentle_odds). ``party`` is as in gentle_odds."""
    effect = MOVES.get(mid, {}).get('effect')
    return (getattr(enemy, 'confused', False) or effect in UNPRICED_CHIPS or effect in NEW_WEAR and not enemy.status
            or knocks_itself_out(enemy, mon, enemy.hp - damage(mid, mon, enemy, worst=True), party))


def priced_hit(items, mon, enemy, rate, ball, master, slots, party=None, throws=float('inf'), current=None):
    """The best gentle hit among battler ``mon``'s move ``slots`` on a foe met once, a shiny or a legendary,
    as (chance it leaves the foe standing times the chance the bag catches it after the hit, slot), or None
    when no hit beats the bag as it stands (bag_catch), whose ``throws`` the throw cap leaves. A hit that
    cannot knock the foe out wins whenever it keeps that chance and raises the chance one throw of ``ball``
    catches it. No hit with an unpriced_risk counts. ``party`` is as in gentle_odds. ``current`` is the foe on
    the current menu when ``enemy`` is the foe after a switch turn, so the hit must beat throwing now."""
    current = current or enemy
    now, throw = bag_catch(items, rate, current, master=master, throws=throws), throw_chance(rate, ball, current)
    hits = []
    for slot in slots:
        mid = mon.moves[slot]
        if not gentle_hit(mid, mon, enemy) or unpriced_risk(mid, mon, enemy, party):
            continue
        standing, left = gentle_odds(mid, mon, enemy, party)
        after = standing * bag_catch(items, rate, enemy, left, master, throws, hit=True)
        better = throw_chance(rate, ball, enemy, left - wear(enemy)) > throw
        if master and after == now == 1.0:
            # The Master Ball makes both plans sure, so the one with more ordinary throws before it is likelier
            # to keep it.
            ordinary = [sum(b != ITEMS['MASTER_BALL'] for b, _ in bag_throws(items, foe, hp, master, throws, hit))
                        for foe, hp, hit in ((enemy, left, True), (current, None, False))]
            better = ordinary[0] > ordinary[1] or ordinary[0] == ordinary[1] and better
        if after > now or standing == 1 and after >= now and better:
            hits.append((after, slot))
    return max(hits, default=None)


def leaves_wild(party, items, species, level, map_id=None):
    """Whether a catch of a wild ``species`` met at ``level`` on ``map_id`` would only run, judged
    before the trip: choose_battle would leave it as the battle opens, with the balls in ``items`` and
    the party healed (planning.throws). The lead weakens with sleep, paralysis or a gentle hit, and a
    partner on the bench must also outlast the foe's strongest hit."""
    from ..planning.throws import wild_foe, wild_moves
    known = SPECIES.get(species)
    if not known or not party or known.get('dex') in ONE_TIME or known.get('dex') in (100, 101) and map_id == MAPS['POWER_PLANT']:
        return False
    held = [item for item in BALLS if dict(items).get(item)]
    if not held:
        return False
    hp, high, low = wild_foe(known['stats'], level)
    moves = tuple(wild_moves(known['learnset'], level, known.get('initial_moves', ())))
    foe = PartyMon(species, hp, hp, level, '', types=tuple(known['types']), moves=moves, attack=high[1],
                   defense=high[2], speed=low[3], special=high[4])
    if not long_odds(known['catch_rate'], held[-1], foe):
        return False
    attacker = replace(foe, attack=low[1], defense=low[2], special=low[4])
    for slot, mon in enumerate(party):
        if slot and mon.max_hp <= max((damage(mid, attacker, mon) for mid in moves), default=0):
            continue
        if any(calming(mid, foe) or gentle_hit(mid, mon, foe) for mid in mon.moves if mid):
            return False
    return True


def ranked_moves(me, enemy, used_status=()):
    return sorted([(move_score(mid, me, enemy, used_status), slot) for slot, (mid, pp)
                   in enumerate(zip(me.moves, me.pp))
                   if mid and pp and damage_division_safe(mid, me, enemy)], reverse=True)


def replacement_slot(mon, new_move):
    """Use the actual attacking stats and coverage while preserving field moves."""
    from ..battle_power import best_replacement, moveset_score
    slot = best_replacement(mon, new_move, HM_MOVES)
    if slot is not None or new_move not in HM_MOVES or new_move in mon.moves:
        return slot
    choices = [i for i, mid in enumerate(mon.moves) if mid not in HM_MOVES]
    return min(choices, key=lambda i: moveset_score(mon, (mon.moves[i],)), default=None)


def field_cure(items, mon, league=False):
    """The cure to use on ``mon`` outside battle, the cheapest in ``items`` that clears its status, or None.

    Outside the League a Full Restore is kept for the HP it restores."""
    if not mon.hp or not mon.status:
        return None
    found = [(item in HEALING, PRICES.get(item, 1000), item) for item, qty in items
             if qty and mon.status & CURES.get(item, 0) and (league or item not in HEALING)]
    return min(found)[2] if found else None


def cured(party, items):
    """``party`` once the field cures in ``items`` clear what they can, one cure a Pokémon."""
    stock = dict(items)
    treated = []
    for mon in party:
        cure = field_cure(tuple(stock.items()), mon)
        if cure is not None:
            stock[cure] -= 1
            mon = replace(mon, status=0)
        treated.append(mon)
    return tuple(treated)


def needs_healing(party, items=()):
    """Whether the party is due at a Pokémon Center. A status a cure in ``items`` clears in the field is
    left out, since the cure goes first. Fuchsia made four trips to poison at 164 of 169 HP otherwise."""
    if not party:
        return False
    # PC withdrawal can retain stored HP above the recalculated maximum.
    # The nurse repairs this through normal play before the party leaves the Center.
    if any(p.hp > p.max_hp for p in party):
        return True
    # The heal line is the battle stance's HP and PP budget (planner design S5), so one rule decides both.
    from .ledger import walk_spent
    return walk_spent(cured(party, items) if items else party)


def healing_item(items, mon, incoming=0):
    if mon.hp <= 0:
        return None
    missing = mon.max_hp - mon.hp
    choices = []
    for index, (item, qty) in enumerate(items):
        if qty <= 0:
            continue
        if mon.status & CURES.get(item, 0):
            choices.append((PRICES.get(item, 1000), index))
        amount = HEALING.get(item, 0)
        if missing >= 10 and min(missing, amount) > incoming and mon.hp < mon.max_hp * 0.4:
            choices.append((PRICES.get(item, 1000) + max(0, amount - missing), index))
    return min(choices)[1] if choices else None


def fighter_revive(snapshot, active):
    """(The bag index of a Revive, the strongest fainted fighter) when no fighter but ``active`` stands, or None.

    A fighter is a member the League kit is spent on (planning/boss.fighting). Between League rooms
    boss.treatment revives a fainted one, but inside a room nothing did, so the low members fell one by
    one with Revives still in the bag. 13 of 14 Blue League blackouts on seeds 7 to 16 held one. A Revive
    is used before a Max Revive, as between rooms.
    """
    party = snapshot.party
    fighters = fighting(party)
    if any(i != active and party[i].hp > 0 for i in fighters):
        return None
    fainted = [(party[i].level, i) for i in fighters if party[i].hp <= 0]
    revive = next((i for name in ("REVIVE", "MAX_REVIVE") for i, (item, qty) in enumerate(snapshot.items)
                   if item == ITEMS[name] and qty > 0), None)
    return (revive, max(fainted)[1]) if fainted and revive is not None else None


def shopping_item(items, stock, money, league=False, collecting=False, legendary=False, reserve=300,
                  hunt_reserve=None, cure_room=False, restore_room=False, ball_room=False, league_trip=False):
    """The next item to buy, or None. ``hunt_reserve``, during a hunt, is the money kept back while
    the ball stock grows past the collecting 15 toward HUNT_STOCK. ``cure_room``, ``restore_room`` and
    ``ball_room`` let a first cure, restore and ball into a bag past the 18 entries a new kind needs
    (shopping.cure_room, shopping.supply_room). ``league_trip``, at the League's counter, is a walk
    into its rooms, and a ball there spends only what the League kit leaves over."""
    counts = dict(items)
    if legendary and not counts.get(ITEMS['MASTER_BALL']):
        if ITEMS['ULTRA_BALL'] not in stock:
            return None
        repels = ('MAX_REPEL', 'SUPER_REPEL', 'REPEL')
        repel = next((name for name in repels if ITEMS[name] in stock), 'MAX_REPEL')
        # The best repel in the bag is the one used and kept, and a crowded bag sells weaker ones as
        # spare (ledger.room_units). A mart whose best repel is weaker than one held sells none to the
        # kit, since the shop would sell it again before the next buy. Fuchsia Mart, with no Max Repel,
        # bought and sold Super Repels until a Red run's money was gone.
        held = next((name for name in repels if counts.get(ITEMS[name])), repel)
        kit = (('ULTRA_BALL', 20),) + (((repel, 3),) if repels.index(repel) <= repels.index(held) else ())
        for name, target in kit + (('HYPER_POTION', 5),):
            item = ITEMS[name]
            if item in stock and counts.get(item, 0) < target and PRICES[item] <= money - reserve:
                if item in counts or len(items) < 20:
                    return item
        return None
    desired = {ITEMS["POKE_BALL"]: 5, ITEMS["POTION"]: 3, ITEMS["SUPER_POTION"]: 3,
               ITEMS["ANTIDOTE"]: 2, ITEMS["PARLYZ_HEAL"]: 1}
    ball_count = sum(counts.get(i, 0) for i in BALLS)
    heal_count = sum(counts.get(i, 0) for i in HEALING)
    heal_target = 3
    # Money a ball leaves untouched, past the cash reserve.
    kept = 0
    if league:
        # The League kit is sized for its rooms with money kept for a second run (planning/boss.py kit),
        # the same rule Gold, Silver and Crystal shop by.
        # The Indigo Plateau mart sells no Hyper Potion, so its cheapest strong restore is the kit's.
        from ..planning import boss
        strong = sorted((ITEMS[name] for name in ("HYPER_POTION", "MAX_POTION", "FULL_RESTORE") if ITEMS[name] in stock),
                        key=lambda item: PRICES[item])
        revives = counts.get(ITEMS["REVIVE"], 0) + counts.get(ITEMS["MAX_REVIVE"], 0)
        prices = PRICES[strong[0] if strong else ITEMS["HYPER_POTION"]], PRICES[ITEMS["REVIVE"]]
        restores, extra = boss.kit(heal_count, revives, money - reserve, *prices)
        heal_target = heal_count + restores
        desired[ITEMS["REVIVE"]] = counts.get(ITEMS["REVIVE"], 0) + extra
        # Freeze never thaws, and Lance's Dragonair can stall forever against a frozen last partner.
        desired[ITEMS["FULL_HEAL"]] = 3
        # On a walk into the League a ball spends only what the whole kit, with the share it keeps for a
        # second run, leaves over. With 9,587, the purse a Red run reached the lobby with, the counter sold
        # one Max Potion, one Revive and four Ultra Balls, no Full Heal, and left 787. Any other visit buys
        # balls as an ordinary mart does: north of Victory Road the lobby is the only counter a walk reaches.
        kept = boss.kit_floor(heal_count, revives, *prices) if league_trip else 0
    elif ITEMS["ANTIDOTE"] not in stock:
        # Fuchsia, Saffron and Cinnabar sell no Antidote, so their cure is a Full Heal.
        desired[ITEMS["FULL_HEAL"]] = max(0, 2 - counts.get(ITEMS["ANTIDOTE"], 0))
    # The League's counter sells the kit first: strong restores, then Revives, then Full Heals.
    kit = (*strong, ITEMS["REVIVE"], ITEMS["FULL_HEAL"]) if league else ()
    order = sorted(stock, key=lambda item: kit.index(item) if item in kit else len(kit)) if league else stock
    for item in order:
        target = desired.get(item, 0)
        if item in BALLS:
            target = max(0, (15 if collecting else 5) - ball_count + counts.get(item, 0))
            if hunt_reserve is not None and PRICES.get(item, 0) <= money - hunt_reserve:
                target = max(target, HUNT_STOCK - ball_count + counts.get(item, 0))
        if item in HEALING:
            target = max(0, heal_target - heal_count + counts.get(item, 0))
        first = ((cure_room and item in CURES and item not in HEALING) or (restore_room and item in HEALING)
                 or (ball_room and item in BALLS))
        if counts.get(item, 0) >= target or (len(items) >= (20 if league else 18) and item not in counts
                                             and not first):
            continue
        if 0 < PRICES.get(item, 0) <= money - reserve - (kept if item in BALLS else 0):
            return item
    return None


@dataclass(frozen=True)
class Decision:
    kind: str
    index: int = 0
    target: int = 0
    reason: str = ""
    # A run the battle stance chose, which the policy counts as a flee attempt.
    stance: bool = False
    # A run from a catch nobody can weaken, which leaves its species for a new move, member or ball.
    defer: bool = False
    # A battle nobody here can end (lose_attempt), so only an earlier save ends it.
    hopeless: bool = False
    # A decision from a catch rule, which starts the policy's CatchWatch.
    catch: bool = False


def catching(*args, **changes):
    """A decision from a catch rule."""
    return Decision(*args, catch=True, **changes)


# Why the battle stance runs, by goal kind, with the shiny case first.
FLEE_REASONS = {
    'shiny': 'Run from the shiny rather than knock it out without a way to catch it',
    TRAVEL: 'Run from the wild battle and keep travelling',
    HUNT: 'Run from the wild battle and keep hunting for the target',
    STORY: 'Run from the wild battle to save HP and PP for the walk to the next stop',
}


def useful_capture(snapshot, species, level, required_move=None, keeps=None):
    """Whether an incidental capture is worth a ball.

    A field-move carrier and a missing entry keep their own rules. An owned species is caught only
    when ``keeps``, the PC's catch rule (collection.improves), says the PC would keep the wild copy.
    Its rarity has no level term, so a higher level or a new type is no reason, and without ``keeps``
    an owned species is not caught. A missing entry is a keep under that rule anyway.
    """
    known = SPECIES.get(species, {})
    if required_move and required_move in known.get('hms', []):
        return True
    if known.get('dex') not in snapshot.owned:
        team_level = max((p.level for p in snapshot.party), default=1)
        return len(snapshot.party) < 3 or level >= team_level * 0.4
    return keeps is not None and bool(keeps())


def useful_throws(snapshot, enemy, ball, attempts, required=False):
    """The throws an incidental capture (useful_capture) has left after ``attempts``: the first 12 for a
    field-move carrier and 5 for any other, and past them one more while the balls above the shop's
    reserve (shopping.BALL_RESERVE) hold the throws one catch of ``enemy`` at its HP is expected to take
    with ``ball``, an item. A Red run threw five Ultra Balls at a full-HP foe and then fought it with the
    rest still in the bag. A throw past the first ones never takes the bag under the reserve, so it never
    starts a restock trip."""
    from .shopping import BALL_RESERVE
    first = (12 if required else 5) - attempts
    chance = throw_chance(SPECIES.get(enemy.species, {}).get('catch_rate', 255), ball, enemy)
    spare = sum(qty for item, qty in snapshot.items if item in BALLS) - BALL_RESERVE
    held = int(spare - 1 / chance) + 1 if chance and spare >= 1 / chance else 0
    return max(first, held, 0)


def legendary_wanted(snapshot):
    """Whether a legendary is still missing from the Pokédex, so a legendary goal still wants the Master Ball."""
    return any(dex not in snapshot.owned for dex in LEGENDARIES)


def can_leave(enemy):
    """Whether the foe knows a move that ends a wild battle on its own turn."""
    return any(MOVES.get(mid, {}).get('effect') == LEAVES for mid in enemy.moves if mid)


def ends_wild_battle(enemy):
    """Whether the foe knows a move that ends a wild battle on its own turn before a catch: one that
    leaves (can_leave), or one that knocks out its user, which leaves the target fainted."""
    return can_leave(enemy) or any(MOVES.get(mid, {}).get('effect') == KNOCKS_OUT_USER for mid in enemy.moves if mid)


def survives_next_turn(mon, enemy):
    """Whether ``mon`` outlasts the foe's worst ordinary hit plus its own poison or burn damage this turn. The
    expected hit let a five-hit turn or the top damage roll knock out a catcher that threw."""
    hit = max((damage(mid, enemy, mon, worst=True) for mid in enemy.moves if mid), default=mon.max_hp * 0.2)
    return mon.hp > hit + wear(mon)


def enters_safely(mon, enemy):
    """Whether party member ``mon`` can come in on a foe the battle wants to catch: it outlasts the foe's
    worst hit on the switch turn (survives_next_turn), and that free turn cannot knock the foe out
    (knocks_itself_out)."""
    return survives_next_turn(mon, enemy) and not knocks_itself_out(enemy, mon)


def wanted_wild_foe(snapshot, me, enemy, active, moves, ball, incoming, can_switch, stuck, patient, reason,
                    throws=float('inf')):
    """What a wild battle does with a foe it wants to catch, a collection target or a capture the PC would
    keep (useful_capture). A foe that can end the battle gets a ball first. A catcher the next hit could
    finish is healed, then sleep or paralysis helps, or a partner who has it comes in. Then a gentle hit
    weakens, before or after a status lands, whenever the chance no critical knocks the foe out times the
    chance a ball catches after the hit beats the chance it catches now, and otherwise the ball is thrown.
    No hit with an unpriced_risk is used. A shiny or a legendary prices the hit over every ball in the bag
    instead, and brings in a partner with such a hit when the battler has none, priced on the foe after the
    switch turn's wear and over the ``throws`` the throw cap leaves, against the bag thrown now. A ``patient`` catch under 1 in 10 a throw that the battler cannot weaken brings in a partner who can, or
    waits for a new move, member or ball (planning.throws). Every partner must enter safely (enters_safely).
    Anything else gets ``ball``, a (bag index, item) pair, as it stands, with ``reason``."""
    known = SPECIES.get(enemy.species, {})
    legendary = known.get('dex') in LEGENDARIES
    shiny = snapshot.enemy_shiny
    if not legendary and ends_wild_battle(enemy):
        # The foe can end the battle on its own turn, and a switch, status move or weakening hit
        # each gives it that turn. A legendary keeps its own order: the Master Ball first, and status
        # before a throw at its low catch rate, with the retreat and retry if it leaves.
        return catching('item', ball[0], reason='Throw first, since the foe knows a move that ends a wild battle')
    healing = healing_item(snapshot.items, me, incoming)
    if me.hp <= incoming * 1.5 and healing is not None:
        return catching('item', healing, active, 'Keep the catcher healthy while preserving the wild Pokémon')
    # What this tries, leaves_wild predicts before a hunt travels.
    status_moves = [(MOVES[mid]['accuracy'], i) for i, (mid, pp) in enumerate(zip(me.moves, me.pp))
                    if pp and calming(mid, enemy) and not stuck]
    if not enemy.status and status_moves and (me.hp > incoming or me.speed > enemy.speed):
        return catching('fight', max(status_moves)[1], reason='Use sleep or paralysis to help the catch')
    if can_switch and not enemy.status and not status_moves:
        catchers = [(p.hp, i) for i, p in enumerate(snapshot.party) if i != active and p.hp > p.max_hp * 0.7 and not p.status
                    and any(pp and calming(mid, enemy) for mid, pp in zip(p.moves, p.pp)) and enters_safely(p, enemy)]
        if catchers:
            return catching('switch', max(catchers)[1], reason='Bring in a healthy catcher with sleep or paralysis')
    # The same test runs before and after a status lands. A critical is a risk priced against the gain.
    rate = known.get('catch_rate', 255)
    gentle = [] if stuck else [(score, i) for score, i in moves if gentle_hit(me.moves[i], me, enemy)]
    if legendary or shiny:
        # A foe met once prices the hit over every ball in the bag (priced_hit), and a partner with such a
        # hit comes in when the battler has none. A shiny threw 14 balls at full HP and lost.
        master = master_allowed(snapshot, legendary, shiny) and dict(snapshot.items).get(ITEMS['MASTER_BALL'], 0) > 0
        hit = priced_hit(snapshot.items, me, enemy, rate, ball[1], master, [i for _, i in gentle], snapshot.party[active],
                         throws)
        if hit:
            return catching('fight', hit[1], reason=WEAKEN)
        partners = [(i, p) for i, p in enumerate(snapshot.party) if can_switch and i != active
                    and p.hp > p.max_hp * 0.7 and not p.status and enters_safely(p, enemy)]
        offers = [(priced_hit(snapshot.items, sent_out(p, snapshot.badges), worn(enemy), rate, ball[1], master,
                              [j for _, j in ranked_moves(p, enemy)], p, throws, current=enemy), i) for i, p in partners]
        offers = [(offer, i) for offer, i in offers if offer]
        if offers:
            return catching('switch', max(offers)[1], reason='Bring in a partner whose hit raises the chance the bag catches it')
    else:
        weakening = max(((weakened_catch(me.moves[i], me, enemy, rate, ball[1], snapshot.party[active]), score, i)
                         for score, i in gentle if not unpriced_risk(me.moves[i], me, enemy, snapshot.party[active])),
                        default=None)
        if weakening and weakening[0] > throw_chance(rate, ball[1], enemy):
            return catching('fight', weakening[2], reason=WEAKEN)
    if gentle:
        return catching('item', ball[0], reason=PRICED_OUT)
    if patient and enemy.hp > enemy.max_hp * 0.4 and not enemy.status and long_odds(rate, ball[1], enemy):
        # Under 1 in 10 a throw and the battler cannot weaken it (planning.throws).
        chippers = [(p.hp, i) for i, p in enumerate(snapshot.party) if i != active and p.hp > p.max_hp * 0.5
                    and not p.status and enters_safely(p, enemy)
                    and any(pp and gentle_hit(mid, p, worn(enemy)) for mid, pp in zip(p.moves, p.pp))]
        if can_switch and chippers:
            return catching('switch', max(chippers)[1],
                            reason='Bring in a partner that can weaken the target without a knockout')
        if can_switch and not status_moves and enemy.hp >= enemy.max_hp:
            return catching('run', reason='Leave a catch under 1 in 10 a throw that nobody here can weaken',
                            defer=True)
    return catching('item', ball[0], reason=reason)


def master_allowed(snapshot, legendary, shiny):
    """Whether this catch may throw the Master Ball: a legendary always, a shiny only once no legendary
    goal still wants it."""
    return legendary or shiny and not legendary_wanted(snapshot)


def shiny_refusal(snapshot, refused=False):
    """Why a wild shiny cannot be caught, or None when it can or the battle is no wild shiny.

    ``refused`` says the upgrade reserve refused the catch this battle. Storage is checked in any battle
    type, as before. Other battle types keep their own rules and get no reason here."""
    if snapshot.in_battle != 1 or not snapshot.enemy_shiny:
        return None
    if not snapshot.can_catch:
        return 'no storage space'
    if snapshot.battle_type != 0:
        return None
    if refused:
        return 'the last free slot is kept for a better copy'
    bag = dict(snapshot.items)
    if any(bag.get(ball) for ball in BALLS):
        return None
    if not bag.get(ITEMS['MASTER_BALL']):
        return 'no balls'
    dex = SPECIES.get(snapshot.enemy_species, {}).get('dex')
    if master_allowed(snapshot, dex in LEGENDARIES, True):
        return None
    return 'only the Master Ball, kept for a legendary'


def story_ghost(snapshot):
    """Whether this battle is the ghost under Pokémon Tower's last stairs, with the Silph Scope that makes it a
    foe the party can beat. It is the one wild battle of the story that starts again after a run: its script
    steps the player back, and the way up crosses the same tile (pokered PokemonTower6F.asm). Snorlax is gone
    after a run. The script names its opponent, and a random encounter there leaves that byte 0."""
    return (snapshot.in_battle == 1 and (snapshot.map, snapshot.opponent) == STORY_GHOST
            and bool(dict(snapshot.items).get(ITEMS['SILPH_SCOPE'])))


def next_hit(enemy, mon):
    """The most HP one expected hit of ``enemy`` takes from ``mon``."""
    return max((damage(mid, enemy, mon) for mid in enemy.moves if mid), default=mon.max_hp * 0.2)


def exchange(mon, enemy, hits=0):
    """How well ``mon`` trades hits with ``enemy``, to compare one party: the damage it deals before it falls,
    after ``hits`` free hits on it, and the damage of its best attack."""
    strength = max((damage(mon.moves[slot], mon, enemy) * MOVES[mon.moves[slot]]['accuracy'] / 100
                    for _, slot in ranked_moves(mon, enemy)), default=0)
    hit = next_hit(enemy, mon)
    return strength * max(0, mon.hp - hits * hit) / max(1, hit), strength


@dataclass(frozen=True)
class Turn:
    """The battle as one decision sees it. ``slot`` is the best move, ``incoming`` one expected hit of the foe,
    and ``stuck`` a battler whose turn never comes, which the catch rules give no move to use."""
    snapshot: object
    me: object
    enemy: object
    active: int
    can_switch: bool
    moves: list
    slot: int
    incoming: float
    ghost: bool
    stuck: bool

    @property
    def safe(self):
        return self.me.hp > self.incoming * 1.5 and not self.me.status

    @property
    def in_band(self):
        """The throw band: a foe this worn gets a ball whenever the catcher survives the next turn."""
        return self.enemy.hp <= self.enemy.max_hp * 0.35


@dataclass
class Aim:
    """What catching this foe is worth. ``target`` is a collection target, ``repeat`` one of an owned species
    and ``useful`` an incidental capture. ``throws`` are the ones a useful capture has left."""
    wild: bool
    shiny: bool
    legendary: bool
    missing: bool
    required: bool
    one_time: bool
    attempts: int
    balls: list
    target: bool = False
    repeat: bool = False
    useful: bool = False
    master: int | None = None
    limit: float = 0
    ball: tuple | None = None
    throws: int = 0

    @property
    def supplied(self):
        return bool(self.balls) or self.master is not None

    @property
    def open(self):
        """Whether the collection wants this foe and has a throw left for it."""
        return self.target and self.attempts < self.limit and self.supplied


def foe_facts(turn, attempts, required_move):
    """The Aim with what holds for this foe whatever the collection wants."""
    snapshot, known = turn.snapshot, SPECIES.get(turn.enemy.species, {})
    dex = known.get('dex')
    return Aim(
        # Only a wild battle ends in a catch, so a trainer's Pokémon asks neither the catch rules nor the
        # reserve, whose refusal of a missing entry asks the owner for room (boxes_full). The story's ghost
        # takes no ball, and is fought to its end like a trainer.
        wild=snapshot.in_battle == 1 and snapshot.battle_type == 0 and not turn.ghost,
        shiny=snapshot.in_battle == 1 and snapshot.enemy_shiny,
        legendary=dex in LEGENDARIES,
        missing=dex not in snapshot.owned,
        required=required_move in known.get('hms', []) if required_move else False,
        # A foe met once per adventure, which a run to wait for better odds would lose for good.
        one_time=dex == 143 or dex in (100, 101) and snapshot.map == MAPS['POWER_PLANT'],
        attempts=attempts,
        balls=[(i, item) for item in BALLS for i, (bag_item, qty) in enumerate(snapshot.items)
               if bag_item == item and qty > 0])


def set_targets(aim, turn, required_move, collect_missing, capture_species, repeat_species, keeps, reserve):
    """Whether the collection wants this foe, as a target, a repeat or a useful capture."""
    snapshot, enemy, wild = turn.snapshot, turn.enemy, aim.wild
    allowed = capture_species is None or enemy.species == capture_species or aim.legendary or aim.shiny
    aim.useful = wild and useful_capture(snapshot, enemy.species, enemy.level, required_move, keeps) and allowed
    aim.target = wild and (collect_missing or aim.legendary) and aim.missing and allowed
    aim.repeat = wild and enemy.species == repeat_species and not aim.missing
    if waits_for_box(aim, snapshot):
        aim.useful = aim.repeat = False
    aim.target |= aim.repeat or wild and aim.shiny
    if ((aim.target and not aim.repeat or aim.useful and (aim.missing or aim.required))
            and reserve is not None and not reserve()):
        aim.target = aim.useful = False


def waits_for_box(aim, snapshot):
    """The active box's last slot is kept for a shiny or a missing entry until the PC visit that switches boxes
    (Snapshot.switch_box). A better copy waits for the next box, a legendary does not."""
    return (getattr(snapshot, 'switch_box', None) is not None
            and not (aim.missing or aim.required or aim.shiny or aim.legendary))


def set_supplies(aim, snapshot):
    """The throws this foe is worth and the Master Ball, when it may be used on it."""
    from .ledger import LEGENDARY_THROWS
    aim.limit = float('inf') if aim.shiny else LEGENDARY_THROWS if aim.legendary else 5 if aim.repeat else 20
    master = next((i for i, (item, qty) in enumerate(snapshot.items) if item == ITEMS['MASTER_BALL'] and qty), None)
    if master is not None and master_allowed(snapshot, aim.legendary, aim.shiny):
        aim.master = master


def set_useful_throws(aim, turn):
    """The ball and the throws of a useful capture: the best ball for a hard catch, the cheapest for an easy one."""
    if aim.balls:
        hard = SPECIES.get(turn.enemy.species, {}).get('catch_rate', 255) < 100
        aim.ball = aim.balls[-1] if hard else aim.balls[0]
        if aim.useful:
            aim.throws = useful_throws(turn.snapshot, turn.enemy, aim.ball[1], aim.attempts, aim.required)


def choose_battle(snapshot, me, enemy, active, used_status=(), can_switch=True, catch_attempts=0, required_move=None, collect_missing=False, capture_species=None, repeat_species=None, training_index=None,
                  kind=STORY, flee_tries=0, keeps=None, reserve=None, pick=None):
    """The next battle decision: the first step below that has one. ``kind`` is the goal kind the battle stance
    follows (planning/stance.py), ``flee_tries`` counts the failed runs in this battle and ``keeps`` is as in
    useful_capture. ``reserve`` says whether a catch with its own rule may take the upgrade slot
    (collection.reserve_allows). An owned species asks ``keeps``, which holds the slot already.
    ``pick`` is the player's pick byte, as in turn_never_comes."""
    if (snapshot.in_battle == 1
            and MAPS['POKEMON_TOWER_1F'] <= snapshot.map <= MAPS['POKEMON_TOWER_7F']
            and not dict(snapshot.items).get(ITEMS['SILPH_SCOPE'])):
        return Decision('run', reason='Leave the unidentified ghost until the Silph Scope is obtained')
    moves = ranked_moves(me, enemy, used_status)
    turn = Turn(snapshot, me, enemy, active, can_switch, moves, slot=moves[0][1] if moves else 0,
                incoming=next_hit(enemy, me), ghost=story_ghost(snapshot), stuck=turn_never_comes(me, pick))
    aim = foe_facts(turn, catch_attempts, required_move)
    set_targets(aim, turn, required_move, collect_missing, capture_species, repeat_species, keeps, reserve)
    set_supplies(aim, snapshot)
    return (retreat(turn, aim) or flee(turn, aim, kind, flee_tries)
            or catch_target(turn, aim) or catch_useful(turn, aim)
            or harmless(turn) or heal(turn) or turn_lost(turn) or revive_fighter(turn)
            or change_or_fight(turn, training_index))


def retreat(turn, aim):
    """Leave a legendary whose catch supplies are spent. Past this step ``aim`` knows its useful throws."""
    from .ledger import legendary_retreat
    if aim.legendary and legendary_retreat(turn.snapshot, aim.attempts, aim.missing or aim.repeat):
        return Decision('run', reason='Retreat and prepare another legendary attempt with balls and storage space')
    set_useful_throws(aim, turn)
    return None


def flee(turn, aim, kind, tries):
    """Run when the battle stance says so. What the run wants and can catch now is a collection target, or a
    useful capture, exactly when a catch rule below fires. The stance catches it whatever the goal, and runs
    from a shiny it cannot catch."""
    from .ledger import battle_ledger, catch_spent
    snapshot = turn.snapshot
    exhausted = catch_spent(snapshot, aim.attempts, aim.limit) or not aim.supplied
    # A field-move carrier stays wanted while the catcher is unsafe, so its hunt fights for it.
    wanted = aim.wild and snapshot.can_catch and (
        aim.open or aim.throws and (turn.safe or aim.required or turn.in_band))
    encounter = Encounter(wild=aim.wild, wanted=bool(wanted), shiny=bool(aim.wild and aim.shiny and exhausted), tries=tries)
    books = battle_ledger()
    if stance(kind, encounter, books, goal=kind, resources=lambda: books.snapshot(snapshot.party)) is FLEE:
        return Decision('run', reason=FLEE_REASONS.get(kind if not encounter.shiny else 'shiny', FLEE_REASONS[STORY]),
                        stance=True)
    return None


def catch_target(turn, aim):
    """Catch a foe the collection wants."""
    enemy, master, balls = turn.enemy, aim.master, aim.balls
    if not (turn.snapshot.can_catch and aim.open):
        return None
    if aim.legendary and master is not None:
        return catching('item', master, reason='Secure the legendary with the Master Ball')
    if not balls or master is not None and enemy.hp <= wear(enemy):
        # A shiny gets the Master Ball last, once every other ball is spent or on the last turn its
        # poison, burn or Leech Seed leaves it standing (bag_catch).
        return catching('item', master, reason='Secure the shiny with the Master Ball')
    return wanted_wild_foe(turn.snapshot, turn.me, enemy, turn.active, turn.moves, balls[-1], turn.incoming,
                           turn.can_switch, turn.stuck,
                           patient=not (aim.legendary or aim.shiny or aim.one_time),
                           reason='Catch the shiny without risking a knockout' if aim.shiny
                           else 'Catch the returned legendary' if aim.repeat and aim.legendary
                           else 'Catch another partner for the collection or a useful trade' if aim.repeat
                           else 'Catch the missing Pokédex entry without risking a knockout',
                           throws=aim.limit - aim.attempts)


def catch_useful(turn, aim):
    """Catch a foe the PC would keep, while its catcher is safe or the foe is worn down."""
    snapshot, ball, required = turn.snapshot, aim.ball, aim.required
    if not (aim.wild and snapshot.can_catch and aim.throws and (turn.safe or turn.in_band)):
        return None
    if turn.in_band:
        return throw_in_band(turn, ball)
    if not turn.moves:
        return catching('item', ball[0], reason='Catch a missing species, a needed partner, or a stronger reserve')
    # Every goal treats a capture the PC would keep as the collection path treats a missing entry, a foe
    # with a status too. A story or training goal that fought one it could not weaken safely knocked it
    # out, 30 of 35 lost catches in a Red trace.
    return wanted_wild_foe(snapshot, turn.me, turn.enemy, turn.active, turn.moves, aim.balls[0] if required else ball,
                           turn.incoming, turn.can_switch, turn.stuck,
                           patient=not (required or aim.legendary or aim.shiny or aim.one_time),
                           reason='Catch the field-move partner without knocking it out' if required
                           else 'Catch the capture as it stands, since every move would knock it out',
                           throws=aim.throws)


def throw_in_band(turn, ball):
    """Inside the throw band a throw needs only a catcher that survives the foe's next hit plus its own poison
    or burn. A Red catcher at 9% HP, or poisoned, fought kept copies there and knocked them out. One the next
    turn would knock out leaves the throw to a partner who survives it, or runs."""
    enemy = turn.enemy
    if survives_next_turn(turn.me, enemy):
        return catching('item', ball[0], reason='Catch a missing species, a needed partner, or a stronger reserve')
    partners = [(p.hp, i) for i, p in enumerate(turn.snapshot.party) if i != turn.active and p.hp > 0
                and not p.status & ASLEEP_OR_FROZEN and survives_next_turn(p, enemy)]
    if turn.can_switch and partners:
        return catching('switch', max(partners)[1], reason='Bring in a partner who survives the next hit to throw')
    return catching('run', reason='Leave the catch, since the next hit would knock out the catcher')


def hurting_partners(turn):
    """(Best move score, HP, party index) of every awake partner who can hurt the foe."""
    partners = []
    for i, mon in enumerate(turn.snapshot.party):
        if i == turn.active or mon.hp <= 0 or mon.status & ASLEEP_OR_FROZEN or not hurts(mon, turn.enemy):
            continue
        offense = ranked_moves(mon, turn.enemy)
        partners.append((offense[0][0] if offense else 0, mon.hp, i))
    return partners


def harmless(turn):
    """Bring in a partner for a battler that cannot hurt the foe, or play on with one that is spent."""
    snapshot, me, enemy, active = turn.snapshot, turn.me, turn.enemy, turn.active
    if snapshot.in_battle and not turn.stuck and not hurts(me, enemy):
        # Every turn this battler stays in deals the foe nothing, such as Sandslash's Normal moves into
        # Agatha's Gengar. The partner that hurts the foe most comes in, whatever its HP against the foe's
        # next hit. No switch brings back a battler that cannot hurt the foe, so this one skips the wait
        # between switches.
        partners = hurting_partners(turn)
        if partners:
            return Decision("switch", max(partners)[2], reason="Nothing here can hurt the foe, so bring in the partner who hurts it most")
        if snapshot.in_battle == 2 and spent(me):
            # Items spent on a spent battler only lengthen a battle it cannot win. A battler that never
            # had an attack, such as an early Kakuna, keeps the usual path.
            if foe_never_attacks(enemy, me):
                return lose_attempt(snapshot, enemy, active, turn.slot)
            return Decision("fight", turn.slot, reason="Nothing left here can hurt the foe, so spend no items keeping it in")
    return None


def heal(turn):
    item_index = healing_item(turn.snapshot.items, turn.me, turn.incoming)
    if item_index is not None:
        return Decision("item", item_index, turn.active, "Recover HP or cure status before attacking")
    return None


def turn_lost(turn):
    """The way out for a battler whose turn never comes."""
    snapshot, active = turn.snapshot, turn.active
    if turn.stuck:
        # Choosing FIGHT only passes the turn. Against a foe that cannot finish the battle either, such as
        # Normal attacks into a Ghost, it loops forever, and a Blue Route 7 battle lost 1 HP a turn to Wrap
        # for about 200 turns. A switch leaves the pick byte, so a sleeping partner is no way out either.
        partners = [(mon.level, i) for i, mon in enumerate(snapshot.party)
                    if i != active and mon.hp > 0 and not mon.status & ASLEEP_OR_FROZEN]
        if partners:
            return Decision("switch", max(partners)[1], reason="This Pokémon's turn never comes, so bring in a partner")
        fainted = [(mon.level, i) for i, mon in enumerate(snapshot.party) if i != active and mon.hp <= 0]
        revive = next((i for name in ("MAX_REVIVE", "REVIVE") for i, (item, qty) in enumerate(snapshot.items)
                       if item == ITEMS[name] and qty > 0), None)
        if fainted and revive is not None:
            return Decision("item", revive, max(fainted)[1], "Revive a partner because this Pokémon's turn never comes")
        if snapshot.in_battle == 1:
            return Decision("run", reason="Leave a battle that a Pokémon whose turn never comes cannot finish")
        if foe_never_attacks(turn.enemy, turn.me):
            return lose_attempt(snapshot, turn.enemy, active, turn.slot)
    return None


def revive_fighter(turn):
    snapshot, me, enemy = turn.snapshot, turn.me, turn.enemy
    revive = fighter_revive(snapshot, turn.active) if snapshot.in_battle == 2 else None
    if (revive is not None and me.hp <= turn.incoming * 2
            and not (turn.moves and damage(me.moves[turn.slot], me, enemy) >= enemy.hp)):
        # Only when this battler falls within two of the foe's hits, and its attack would not end the foe.
        return Decision("item", *revive, "Revive a fighter, since no other fighter stands and this one falls soon")
    return None


def better_matchups(turn):
    """(How well it trades hits, party index) of every partner who hurts the foe and takes two of its hits."""
    enemy, candidates = turn.enemy, []
    for i, mon in enumerate(turn.snapshot.party):
        if i == turn.active or mon.hp <= 0 or mon.status & ASLEEP_OR_FROZEN:
            continue
        offense = ranked_moves(mon, enemy)
        threat = next_hit(enemy, mon)
        if offense and any(damage(mon.moves[slot], mon, enemy) > 0 for _, slot in offense) and mon.hp > threat * 2:
            candidates.append((offense[0][0] / max(1, threat), i))
    return candidates


def productive_trainee(turn, training_index):
    """Whether the battler is the member in training, takes two hits and hurts the foe, so it stays in."""
    me, enemy = turn.me, turn.enemy
    return (turn.active == training_index and me.level < 100 and me.hp > turn.incoming * 2
            and any(score > 0 and damage(me.moves[index], me, enemy) > 0 for score, index in turn.moves))


def risks_freeze(turn):
    """Whether a move here can freeze the game's damage calculation and no other one is worth picking."""
    unsafe_moves = any(mid and pp and not damage_division_safe(mid, turn.me, turn.enemy)
                       for mid, pp in zip(turn.me.moves, turn.me.pp))
    return unsafe_moves and not any(score > 0 for score, _ in turn.moves)


def change_or_fight(turn, training_index):
    """The last step, which always decides: a better partner, a run from a likely loss, or the best move."""
    snapshot, me, moves, incoming = turn.snapshot, turn.me, turn.moves, turn.incoming
    needs_safe_partner = risks_freeze(turn)
    candidates = better_matchups(turn) if turn.can_switch or needs_safe_partner else []
    current_ratio = (moves[0][0] if moves else 0) / max(1, incoming)
    trainee = productive_trainee(turn, training_index)
    if candidates and (needs_safe_partner or me.hp <= incoming or not moves
                       or not trainee and max(candidates)[0] > current_ratio * 2.5):
        return Decision("switch", max(candidates)[1], reason="Bring in a healthier Pokémon with a better matchup")
    if turn.ghost:
        return fight_ghost(turn, needs_safe_partner, candidates)
    if snapshot.in_battle == 1 and needs_safe_partner and not candidates:
        return Decision('run', reason='Leave a matchup that risks the original game’s damage calculation freeze')
    if snapshot.in_battle == 1 and (not moves or me.hp <= incoming) and not candidates:
        return Decision("run", reason="Avoid a likely blackout in a wild encounter")
    return Decision("fight", turn.slot, reason="Choose the strongest expected outcome from moves with PP")


def fight_ghost(turn, needs_safe_partner, candidates):
    """The story's ghost is never left: the partner with the best chance comes in, or the battler fights on."""
    snapshot, me, enemy, active = turn.snapshot, turn.me, turn.enemy, turn.active
    if not candidates and (needs_safe_partner or turn.can_switch and (not turn.moves or me.hp <= turn.incoming)):
        # A Yellow run met it with its best fighter at 91 of 119 HP, under two of the ghost's hits, and ran from
        # it for six game hours. A run only starts the battle again, and a loss heals the party.
        partners = [(*exchange(mon, enemy, hits=1), i) for i, mon in enumerate(snapshot.party)
                    if i != active and mon.hp > 0 and not mon.status & ASLEEP_OR_FROZEN]
        best = max((row for row in partners if row[1] > 0), default=None)
        if best and (needs_safe_partner or best[0] > exchange(me, enemy)[0]):
            return Decision("switch", best[2], reason="Bring in the best chance against the ghost that blocks the way")
    return Decision("fight", turn.slot, reason="Fight on, since the ghost blocks the way until it is beaten")
