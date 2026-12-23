"""Prepare a legal Crystal Battle Tower team and play a seven-opponent challenge."""
from functools import cache
from itertools import combinations
import logging
from types import SimpleNamespace

from .menus import Give, Lead, Take, Teach, choose
from pokecore.gen2.battle_power import CHARGING, HITS, NO_DIRECT_DAMAGE, fixed_damage, move_power
from pokecore.gen2.ram import Memory, calculated_stats
from pokecore.gen2.state import TOWER_PRIZE_COPIES, battle_tower_prize
from ..planning.ledger import FIELD_MOVES
from ..planning.monitor import STAND_DOWNS, STOOD_DOWN, Backoff
from ..planning.stance import TRAVEL
from ..stalls import ended
from .ledger import STACK, make_room
from .standdown import DECISION_FRAMES, monitor, stand_down, standing_down
from . import kinds
from .teams import assemble, assembled, key, keys, no_room

MACHINES = ((70, 'HM04'), (57, 'HM03'), (19, 'HM02'), (94, 'TM29'), (89, 'TM26'), (188, 'TM36'), (247, 'TM30'))
# Taught beside Recover for foes that withstand direct attacks.
TOXIC = (92, 'TM06')
log = logging.getLogger(__name__)


def attack_value(data, mon, mid):
    """How hard move ``mid`` hits for ``mon`` against an opponent of its own level, or 0 for a move
    that deals no direct damage on its own.

    The opponent has Battle Power's reference 3L + 10 HP, so a move that ignores the stats scores its
    damage on the same scale as Seismic Toss, which deals the level and scores 250. Counter, Mirror
    Coat, Bide, Dream Eater and Snore hit only after the foe acts or while someone sleeps, which a
    team pick cannot know.
    """
    move = data.moves.get(mid)
    if not move:
        return 0
    effect = move['effect']
    if effect in NO_DIRECT_DAMAGE or not move['power'] and effect != 'EFFECT_OHKO':
        return 0
    kind, power = move_power(data, move, getattr(mon, 'dvs', None), getattr(mon, 'friendship', 0))
    accuracy = move['accuracy'] / 100
    fixed = fixed_damage(effect, power, mon.level, 3 * mon.level + 10)
    if fixed is not None:
        score = fixed * 250 / mon.level * accuracy
    else:
        attack = mon.stats[1 if kind < 20 else 4]
        stab = 1.5 if kind in data.species[mon.species]['types'] else 1
        score = power * attack / mon.level * stab * accuracy * HITS.get(effect, 1)
    if effect == 'EFFECT_SELFDESTRUCT':
        score *= 0.1
    if effect in CHARGING or effect == 'EFFECT_HYPER_BEAM':
        score *= 0.6
    return score


def upgrades(data, mon, inventory):
    return [move for move, item in MACHINES if inventory.get(data.items[item])
            and move in data.species[mon.species]['machines'] and move not in mon.moves]


def forecast(mon, cap):
    data = getattr(mon, 'data', None)
    if not data:
        return mon
    species = mon.species
    for _ in range(2):
        species = next((evo['species'] for evo in data.species[species]['evolutions']
                        if evo['method'] == 'level' and int(evo['requirements'][0]) <= cap), species)
    return SimpleNamespace(data=data, species=species, level=cap, moves=mon.moves, dvs=mon.dvs,
        friendship=getattr(mon, 'friendship', 0),
        stats=calculated_stats(data.species[species]['stats'], cap, mon.dvs, mon.stat_exp))


# A challenge that fell short backs its level cap off for 2 million frames (100000 decisions), doubling
# with each shortfall in a row up to 32 million. When the next challenge comes is the collection arbiter's
# call, which weighs a repeat challenge as filler (see collection.journey).
CAP_BACKOFF = Backoff(100000 * DECISION_FRAMES, doublings=4)
# The stand-down of a team that cannot be put together because storage is full, or of a won prize the bag
# cannot take.
ROOM_KEY = 'tower:room'


def prize_fits(snapshot, prize):
    """The receptionist's own check before she hands over a won prize (BattleTower_GiveReward): a free entry
    in the Items pocket, or an entry of the prize with room for every copy."""
    items = snapshot.pockets['items']
    return len(items) < 20 or any(item == prize and count + TOWER_PRIZE_COPIES <= STACK for item, count in items)


def prize_room(policy, snapshot):
    """None when no won prize is owed or the bag takes it, else the walk that frees an Items entry first, or
    False when nothing can go. While a prize is owed the receptionist offers only the prize, never a new
    challenge, so a talk with no room for it gets the full-bag refusal every time. A prize byte that names no
    known item is no prize owed, said once in the log."""
    prize = battle_tower_prize(policy.memory, 'crystal')
    if prize is None:
        return None
    if prize not in policy.data.item_attributes:
        unknown_prize(prize)
        return None
    return make_room(policy, snapshot, prize, ROOM_KEY, fit=prize_fits(snapshot, prize), entry=True)


@cache
def unknown_prize(prize):
    log.warning('Battle Tower prize byte %d is no known item, so no prize is owed', prize)


def cap_key(cap):
    return f'tower:{int(cap)}'


def migrate(policy):
    """Move a save's older per-cap records onto the monitor."""
    # Older saves kept a timer between challenges, which the collection arbiter replaces.
    policy.collection.pop('tower_after', None)
    failed = policy.collection.pop('tower_failed', None) or {}
    stood = policy.collection.setdefault(STOOD_DOWN, {})
    counts = policy.collection.setdefault(STAND_DOWNS, {})
    for cap, row in failed.items():
        streak = max(1, int(row.get('streak', 1)))
        counts[cap_key(cap)] = streak
        # These saves counted in decisions, which standdown.migrate turns into frames.
        stood[cap_key(cap)] = row.get('until', 0) - CAP_BACKOFF.wait(streak) // DECISION_FRAMES


def resting_caps(policy):
    """Level caps whose last challenge fell short of seven wins and are still backing off."""
    # The room stand-down shares the prefix, so only a key naming a level is a cap.
    caps = {int(key.split(':', 1)[1]) for key in policy.monitor_tables.get(STOOD_DOWN) or {}
            if key.startswith('tower:') and key.split(':', 1)[1].isdigit()}
    return {cap for cap in caps if standing_down(policy, cap_key(cap), CAP_BACKOFF)}


def record_result(policy, cap, wins):
    """Back a level cap off for longer after each challenge there that fell short of seven wins.

    Only a full set of seven earns the Tower prize, so a team that keeps losing at one cap would
    otherwise repeat the same challenge forever while other work waits.
    """
    if wins >= 7:
        monitor(policy, CAP_BACKOFF).clear(cap_key(cap))
        return
    stand_down(policy, cap_key(cap), CAP_BACKOFF)


def over_cap(snapshot, state):
    """Whether a chosen partner has grown past the challenge level since the team was chosen.

    Silver Cave training toward the level can overshoot it in one battle. The receptionist then
    answers "A party POKéMON tops this level." and returns to the same level question forever.
    """
    return any(mon.level > state['cap'] for mon, value in zip(snapshot.party, keys(snapshot.party, state['team']))
               if value in state['team'])


def holds_lead(policy):
    """Whether the prepared Tower team's lead is chosen by the Tower, not by level.

    The Tower leads with its strongest partner, which can sit more than five levels below another
    partner. A general reorder by level would swap it out after every Tower reorder, forever.
    """
    state = policy.collection.get('tower')
    return bool(state and state.get('preparation_center') and not state.get('returning'))


def select_team(snapshot, skip=()):
    def strength(mon):
        value = (sum(mon.stats) - mon.level - 35) / mon.level
        data = getattr(mon, 'data', None)
        if data:
            attacks = [attack_value(data, mon, mid) for mid in list(mon.moves) + upgrades(data, mon, dict(snapshot.items))]
            value *= (max(attacks, default=0) / 200) ** 0.5
            if 105 in mon.moves:
                value *= 1.6 if 92 in mon.moves else 1.3
        return value
    choices = []
    for cap in range(10, 101, 10):
        if cap in skip:
            continue
        candidates = []
        for mon in snapshot.party + snapshot.stored:
            if mon.egg or not cap - 20 < mon.level <= cap or cap < 70 and mon.species in {150, 151, 249, 250, 251}:
                continue
            expected = forecast(mon, cap)
            score = strength(expected) * (1 - (cap - mon.level) * 0.01)
            candidates.append((score, mon, expected))
        unique = {}
        for row in sorted(candidates, key=lambda row: row[0], reverse=True):
            unique.setdefault(row[2].species, row)
        candidates = list(unique.values())[:12]
        for rows in combinations(candidates, 3):
            if len({row[2].species for row in rows}) != 3:
                continue
            data = getattr(rows[0][2], 'data', None)
            exposed = 0
            if data:
                for attack in {kind for pair in data.matchups for kind in pair}:
                    factors = []
                    for _, _, mon in rows:
                        factor = 1
                        for kind in set(data.species[mon.species]['types']):
                            factor *= data.matchups.get((attack, kind), 1)
                        factors.append(factor)
                    exposed += sum(value > 1 for value in factors) >= 2 and min(factors) >= 1
            score = sum(row[0] for row in rows) * max(0.4, 1 - exposed * 0.12)
            choices.append((score, -cap, [row[1] for row in rows]))
    if not choices:
        return None
    _, cap, team = max(choices, key=lambda row: row[:2])
    return -cap, team


def journey(policy, snapshot, Goal):
    """The next step of the Battle Tower challenge. Once the team is prepared, each step owns the lead
    (Goal.lead), and a training walk for a partner names its own owner."""
    from .quests import own
    goal = challenge(policy, snapshot, Goal)
    return own(goal, 'tower') if holds_lead(policy) else goal


def challenge(policy, snapshot, Goal):
    if policy.data.game != 'crystal':
        return None
    state = policy.collection.get('tower')
    if state is None:
        if standing_down(policy, ROOM_KEY):
            return None
        goal = prize_room(policy, snapshot)
        if goal is not None:
            return goal or None
        for flag, area, script in [('EVENT_GOT_TM29_PSYCHIC', 'MR_PSYCHICS_HOUSE', 'MrPsychic'),
                                    ('EVENT_VICTORY_ROAD_TM_EARTHQUAKE', 'VICTORY_ROAD', 'VictoryRoadTMEarthquake'),
                                    ('EVENT_GOT_TM36_SLUDGE_BOMB', 'ROUTE_43_GATE', 'OfficerScript_GuardWithSludgeBomb')]:
            if not snapshot.event(flag):
                return policy.person(snapshot, 'tower_machine', 'Collect a move for the Battle Tower team', area, script)
        if not snapshot.event('EVENT_FOUND_LEFTOVERS_IN_CELADON_CAFE'):
            # The cafe's bin keeps the Leftovers while the Items pocket is full.
            goal = make_room(policy, snapshot, policy.data.items['LEFTOVERS'], ROOM_KEY)
            if goal is not None:
                return goal or None
            return Goal('tower_leftovers', 'Collect Leftovers for the Tower team', 'CELADON_CAFE', 7, 2, 'up')
        berry = policy.data.items['PRZCUREBERRY']
        mem = Memory(policy.memory, policy.data)
        # Violet City's tree is number nine. The daily flag gates its native reset.
        fruit_ready = not mem.byte('wDailyFlags1') & 16 or not mem.byte('wFruitTreeFlags', 1) & 1
        if (fruit_ready and len(snapshot.pockets['items']) < 20 and not dict(snapshot.items).get(berry)
                and not any(mon.held_item == berry for mon in snapshot.party + snapshot.stored)):
            return policy.person(snapshot, 'tower_berry', 'Collect a paralysis-curing berry for the Tower',
                                 'VIOLET_CITY', 'VioletCityFruitTree')
        selected = select_team(snapshot, resting_caps(policy))
        if not selected:
            return None
        cap, team = selected
        if no_room(policy, snapshot, [key(mon) for mon in team]):
            # The team cannot be put together until a box slot frees up, so travelling to Olivine
            # would only end in standing down again. The other activities keep the time instead.
            stand_down(policy, ROOM_KEY)
            return None
        state = policy.collection['tower'] = {'team': [key(mon) for mon in team],
            'original': [key(mon) for mon in snapshot.party], 'cap': cap, 'entered': False, 'returning': False,
            'previous_training': policy.collection.get('training')}
    else:
        # A build never edits a value the state held before it, so the challenge writes its own copy.
        state = policy.collection['tower'] = dict(state)
    mem = Memory(policy.memory, policy.data)
    name = policy.data.maps[snapshot.map]['constant']
    if name in {'BATTLE_TOWER_BATTLE_ROOM', 'BATTLE_TOWER_HALLWAY', 'BATTLE_TOWER_ELEVATOR'}:
        state['entered'] = True
        state['wins'] = min(7, mem.byte('sNrOfBeatenBattleTowerTrainers'))
        return Goal('tower_battle', 'Challenge the Battle Tower opponents', name, snapshot.x, snapshot.y)
    if state['entered'] and name == 'BATTLE_TOWER_1F':
        # The cartridge increments this counter when an opponent is loaded.
        state['wins'] = max(0, min(7, mem.byte('sNrOfBeatenBattleTowerTrainers'))
                            - int(mem.byte('wBattleResult') != 0))
        state['returning'] = True
    if not state['entered'] and not state['returning'] and not state.get('preparation_center') and no_room(
            policy, snapshot, state['team']):
        # Storage filled up before the team was assembled, so the challenge stands down now, and a new
        # one waits for the stand-down to end.
        state['abandoned'] = state['returning'] = True
        stand_down(policy, ROOM_KEY)
    if state['returning']:
        goal = assemble(policy, snapshot, state['original'], Goal, 'Restore the adventure team after the Battle Tower')
        if goal:
            return goal
        if not state.get('abandoned'):
            policy.collection['tower_result'] = {'wins': state.get('wins', 0), 'level': state['cap']}
            policy.completed['tower'] = snapshot.frame
            record_result(policy, state['cap'], state.get('wins', 0))
            # A challenge played to its end, won or lost, is a sign of life for the stall watch.
            ended(policy)
        if 'previous_training' in state:
            from .training import begin
            begin(policy, state['previous_training'])
        policy.collection.pop('tower', None)
        return None
    if not state.get('trained') and 'previous_training' in state:
        from .training import begin, identity, journey as train
        mons = snapshot.party + snapshot.stored
        partner = next((mon for mon, value in zip(mons, keys(mons, state['team']))
                        if value in state['team'] and mon.level < state['cap']), None)
        if partner:
            begin(policy, kinds.project({'identity': identity(partner), 'target': partner.species,
                'item': None, 'species': partner.species, 'terminal': True, 'level_goal': state['cap']}), snapshot)
            goal = train(policy, snapshot, mem, Goal)
            if goal:
                return goal
            if policy.menu:
                # The menu belongs to the partner's training walk, so it owns the lead as the walk does.
                return Goal('tower_training_menu', 'Finish preparing the Tower training partner', name, snapshot.x,
                            snapshot.y, lead='train')
        state['trained'] = True
        begin(policy, state['previous_training'])
    if not state.get('preparation_center'):
        if name == 'OLIVINE_POKECENTER_1F':
            state['preparation_center'] = True
        else:
            goal = assemble(policy, snapshot, state['original'], Goal, 'Prepare the adventure team for travel to Olivine')
            if goal:
                return goal
            # The walk is travel, so it runs from plain wild battles. Its lead is the adventure team's,
            # often a slow staller, and long fights there sent it back to heal.
            return Goal('tower_travel', 'Travel to Olivine before preparing the Tower team', 'OLIVINE_POKECENTER_1F', 5, 6,
                        kind=TRAVEL)
    goal = assemble(policy, snapshot, state['team'], Goal, 'Prepare three partners for the Battle Tower')
    if goal:
        return goal
    if not assembled(snapshot, state['team']):
        # A partner is gone or storage has no room left, so this challenge stands down.
        state['abandoned'] = state['returning'] = True
        return journey(policy, snapshot, Goal)
    if over_cap(snapshot, state):
        # The Tower refuses this level now, so the challenge stands down and the level backs off
        # like a lost challenge. The next one is chosen from the partners' current levels.
        state['abandoned'] = state['returning'] = True
        record_result(policy, state['cap'], 0)
        return journey(policy, snapshot, Goal)
    options = []
    # Recover and Toxic stay too, since they are what this swap is for.
    toxic, machine = TOXIC
    protected = FIELD_MOVES | {105, toxic}
    for slot, mon in enumerate(snapshot.party):
        if (105 in mon.moves and toxic not in mon.moves and toxic in policy.data.species[mon.species]['machines']
                and dict(snapshot.items).get(policy.data.items[machine])):
            weakest = min((move for move in mon.moves if move not in protected),
                          key=lambda move: attack_value(policy.data, mon, move), default=None)
            goal = weakest is not None and prepare(policy, snapshot, Teach(toxic, slot, replace_move=weakest), Goal, name,
                                                   'tower_toxic', 'Prepare Toxic for opponents that withstand direct attacks')
            if goal:
                return goal
    for slot, mon in enumerate(snapshot.party):
        for move in upgrades(policy.data, mon, dict(snapshot.items)):
            kind = policy.data.moves[move]['type']
            same_type = max((attack_value(policy.data, mon, known) for known in mon.moves
                             if policy.data.moves.get(known, {}).get('type') == kind), default=0)
            weakest = min((known for known in mon.moves if known not in protected),
                          key=lambda known: attack_value(policy.data, mon, known), default=None)
            if weakest is not None:
                gain = attack_value(policy.data, mon, move) - max(same_type, attack_value(policy.data, mon, weakest))
                if gain > 20:
                    options.append((gain, slot, move, weakest))
    if options:
        _, slot, move, weakest = max(options)
        goal = prepare(policy, snapshot, Teach(move, slot, replace_move=weakest), Goal, name,
                       'tower_move', 'Prepare attacks for the Tower opponents')
        if goal:
            return goal
    lead = max(range(len(snapshot.party)), key=lambda slot: sum(snapshot.party[slot].stats)
               * (1.3 if {92, 105} <= set(snapshot.party[slot].moves) else 1))
    if lead:
        mon = snapshot.party[lead]
        goal = prepare(policy, snapshot, Lead(lead, (mon.trainer_id, mon.dvs)), Goal, name,
                       'tower_lead', 'Lead with the strongest Tower partner')
        if goal:
            return goal
    leftovers = policy.data.items['LEFTOVERS']
    if dict(snapshot.items).get(leftovers) and not any(mon.held_item == leftovers for mon in snapshot.party):
        goal = prepare(policy, snapshot, Take(0) if snapshot.party[0].held_item else Give(leftovers, 0), Goal, name,
                       'tower_leftovers', 'Equip Leftovers for the Tower challenge')
        if goal:
            return goal
    berry = policy.data.items['PRZCUREBERRY']
    if dict(snapshot.items).get(berry) and not any(mon.held_item == berry for mon in snapshot.party):
        candidates = [slot for slot, mon in enumerate(snapshot.party)
                      if mon.held_item in {0, policy.data.items['EXP_SHARE']} and 105 not in mon.moves]
        if candidates:
            slot = max(candidates, key=lambda slot: snapshot.party[slot].stats[1])
            goal = prepare(policy, snapshot, Take(slot) if snapshot.party[slot].held_item else Give(berry, slot), Goal,
                           name, 'tower_berry', 'Equip a paralysis-curing berry for the Tower')
            if goal:
                return goal
    items = set()
    for slot, mon in enumerate(snapshot.party):
        if mon.held_item and mon.held_item in items:
            goal = prepare(policy, snapshot, Take(slot), Goal, name,
                           'tower_items', 'Remove a duplicate held item for the Battle Tower')
            if goal:
                return goal
        items.add(mon.held_item)
    goal = prize_room(policy, snapshot)
    if goal is False:
        # The receptionist would only offer the prize again, so the challenge stands down (make_room).
        state['abandoned'] = state['returning'] = True
        return journey(policy, snapshot, Goal)
    if goal:
        return goal
    return Goal('tower_enter', 'Enter the Battle Tower challenge', 'BATTLE_TOWER_1F', 7, 7, 'up')


def prepare(policy, snapshot, task, Goal, name, key, label):
    """The preparation goal that runs ``task``, or None while the game refuses it (MenuPart.allowed), so
    the next preparation goes first instead of the refused task being set again every decision."""
    if not policy.allowed(task, snapshot):
        return None
    if policy.menu is None:
        policy.menu = task
    return Goal(key, label, name, snapshot.x, snapshot.y)


def control(policy, snapshot, mem):
    state = policy.collection.get('tower')
    if not state or policy.data.maps[snapshot.map]['constant'] != 'BATTLE_TOWER_1F':
        return None
    text = snapshot.text.upper()
    if state.get('abandoned') or not state['entered'] and over_cap(snapshot, state):
        # A challenge that stood down at the level question cancels it instead of choosing a level.
        if 'CANCEL YOUR' in text and 'YES' in text:
            return choose(snapshot.tiles, 'YES', exact=True) or 'a'
        if 'LEVEL' in text and mem.byte('wBattleTowerRoomMenuJumptableIndex') == 2:
            return 'b'
        return None
    if 'LEVEL' in text and mem.byte('wBattleTowerRoomMenuJumptableIndex') == 2:
        current = mem.byte('wcd4f')
        target = state['cap'] // 10
        return 'a' if current == target else 'up' if current < target else 'down'
    if 'CHALLENGE' in text and 'EXPLANATION' in text:
        return choose(snapshot.tiles, 'CHALLENGE', exact=True) or 'a'
    if 'HEAR ABOUT' in text and 'YES' in text:
        return choose(snapshot.tiles, 'NO', exact=True) or 'a'
    return None
