"""Prepare a legal Crystal Battle Tower team and play a seven-opponent challenge."""
from functools import cache, partial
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
from .requests import queued, unasked
from .standdown import DECISION_FRAMES, monitor, stand_down, standing_down
from . import kinds
from .teams import assemble, assembled, key, keys, no_room

MACHINES = ((70, 'HM04'), (57, 'HM03'), (19, 'HM02'), (94, 'TM29'), (89, 'TM26'), (188, 'TM36'), (247, 'TM30'))
# Taught beside Recover for foes that withstand direct attacks.
TOXIC = (92, 'TM06')
log = logging.getLogger(__name__)


def attack_value(data, mon, mid):
    """How hard move ``mid`` hits for ``mon`` against an opponent of its own level with 3L + 10 HP, or 0 for a
    move that deals no direct damage on its own. The scale is set by Seismic Toss, which scores 250.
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


# A challenge that fell short backs its level cap off for 2 million frames, doubling up to 32 million.
CAP_BACKOFF = Backoff(100000 * DECISION_FRAMES, doublings=4)
# The stand-down of a team that cannot be put together because storage is full, or of a won prize the bag
# cannot take.
ROOM_KEY = 'tower:room'


def picked_trees(mem):
    """The berry trees picked today as a bit mask, tree one lowest. The first tree picked on a day clears the flags of
    the day before, so they count only while the daily flag is set."""
    if not mem.byte('wDailyFlags1') & 16:
        return 0
    return sum(mem.byte('wFruitTreeFlags', place) << 8 * place for place in range(4))


def prize_fits(snapshot, prize):
    """The receptionist's own check before she hands over a won prize (BattleTower_GiveReward): a free entry
    in the Items pocket, or an entry of the prize with room for every copy."""
    items = snapshot.pockets['items']
    return len(items) < 20 or any(item == prize and count + TOWER_PRIZE_COPIES <= STACK for item, count in items)


def prize_room(policy, snapshot):
    """None when no won prize is owed or the bag takes it, else the walk that frees an Items entry, or False when
    nothing can go. While a prize is owed the receptionist offers only the prize, never a new challenge."""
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
    """Move an older save's per-cap records onto the monitor."""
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
    # The room stand-down shares the prefix, so only a key naming a level is a cap.
    caps = {int(key.split(':', 1)[1]) for key in policy.monitor_tables.get(STOOD_DOWN) or {}
            if key.startswith('tower:') and key.split(':', 1)[1].isdigit()}
    return {cap for cap in caps if standing_down(policy, cap_key(cap), CAP_BACKOFF)}


def record_result(policy, cap, wins):
    """Back a level cap off for longer after each challenge there that fell short. Only seven wins earn the
    prize."""
    if wins >= 7:
        monitor(policy, CAP_BACKOFF).clear(cap_key(cap))
        return
    stand_down(policy, cap_key(cap), CAP_BACKOFF)


def over_cap(snapshot, state):
    """Whether a chosen partner has grown past the challenge level since the team was chosen.

    The receptionist then refuses the level and asks the same question forever.
    """
    return any(mon.level > state['cap'] for mon, value in zip(snapshot.party, keys(snapshot.party, state['team']))
               if value in state['team'])


def holds_lead(policy):
    """Whether the Tower chooses the lead. A general reorder by level would undo every Tower reorder, forever."""
    state = policy.collection.get('tower')
    return bool(state and state.get('preparation_center') and not state.get('returning'))


def twin_levels(mons):
    """{key: the highest level of its Pokémon}. Twins share a key (teams.key), so the PC could bring one above the
    challenge level in place of the chosen one."""
    highest = {}
    for mon in mons:
        highest[key(mon)] = max(mon.level, highest.get(key(mon), 0))
    return highest


def select_team(snapshot, skip=(), kept=lambda mon: False):
    """The best level cap with its team. ``kept`` says which Pokémon stay out, since the challenge trains its team
    and teaches it moves."""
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
    held = [mon for mon in snapshot.party + snapshot.stored if not kept(mon)]
    highest = twin_levels(snapshot.party + snapshot.stored)
    for cap in range(10, 101, 10):
        if cap in skip:
            continue
        candidates = []
        for mon in held:
            if (mon.egg or mon.level <= cap - 20 or highest[key(mon)] > cap
                    or cap < 70 and mon.species in {150, 151, 249, 250, 251}):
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
    from .quests import own
    goal = challenge(policy, snapshot, Goal)
    return own(goal, 'tower') if holds_lead(policy) else goal


def enlist(policy, snapshot, mem, Goal):
    """The goal that readies a challenge. With nothing left to do it returns None and picks the team, which starts the
    challenge, unless no team can play."""
    from .collection import weekday
    # Played for fun, once a game day.
    if standing_down(policy, ROOM_KEY) or policy.collection.get('tower_day') == weekday(mem):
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
    # Violet City's tree is number nine, counted from one.
    if (not picked_trees(mem) >> 8 & 1 and len(snapshot.pockets['items']) < 20 and not dict(snapshot.items).get(berry)
            and not any(mon.held_item == berry for mon in snapshot.party + snapshot.stored)):
        return policy.person(snapshot, 'tower_berry', 'Collect a paralysis-curing berry for the Tower',
                             'VIOLET_CITY', 'VioletCityFruitTree')
    selected = select_team(snapshot, resting_caps(policy), partial(queued, policy))
    if not selected:
        return None
    cap, team = selected
    if no_room(policy, snapshot, [key(mon) for mon in team]):
        # The team cannot be put together until a box slot frees up.
        stand_down(policy, ROOM_KEY)
        return None
    policy.collection['tower'] = {'team': [key(mon) for mon in team],
        'original': [key(mon) for mon in snapshot.party], 'cap': cap, 'entered': False, 'returning': False,
        'previous_training': policy.collection.get('training')}
    return None


def count_opponent(policy, state, number):
    """Note the opponent the challenge is at. The next one comes only once the last is beaten, a sign of life for the
    stall watch."""
    if number > max(1, state.get('wins', 0)):
        ended(policy)
    state['wins'] = number


def challenge(policy, snapshot, Goal):
    from .collection import weekday
    if policy.data.game != 'crystal':
        return None
    state = policy.collection.get('tower')
    mem = Memory(policy.memory, policy.data)
    if state is None:
        # A team picked now starts the challenge in this decision.
        goal = enlist(policy, snapshot, mem, Goal)
        state = policy.collection.get('tower')
        if state is None:
            return goal
    else:
        # A build never edits a value the state held before it, so the challenge writes its own copy.
        state = policy.collection['tower'] = dict(state)
    name = policy.data.maps[snapshot.map]['constant']
    if name in {'BATTLE_TOWER_BATTLE_ROOM', 'BATTLE_TOWER_HALLWAY', 'BATTLE_TOWER_ELEVATOR'}:
        state['entered'] = True
        count_opponent(policy, state, min(7, mem.byte('sNrOfBeatenBattleTowerTrainers')))
        return Goal('tower_battle', 'Challenge the Battle Tower opponents', name, snapshot.x, snapshot.y)
    if state['entered'] and name == 'BATTLE_TOWER_1F':
        # The cartridge increments this counter when an opponent is loaded.
        state['wins'] = max(0, min(7, mem.byte('sNrOfBeatenBattleTowerTrainers'))
                            - int(mem.byte('wBattleResult') != 0))
        state['returning'] = True
    if not state['entered'] and not state['returning'] and not state.get('preparation_center') and no_room(
            policy, snapshot, state['team']):
        # Storage filled up before the team was assembled.
        state['abandoned'] = state['returning'] = True
        stand_down(policy, ROOM_KEY)
    if state['returning']:
        goal = assemble(policy, snapshot, state['original'], Goal, 'Restore the adventure team after the Battle Tower')
        if goal:
            return goal
        if not state.get('abandoned'):
            policy.collection['tower_result'] = {'wins': state.get('wins', 0), 'level': state['cap']}
            policy.completed['tower'] = snapshot.frame
            policy.collection['tower_day'] = weekday(mem)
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
        mons = unasked(policy, snapshot.party + snapshot.stored)
        partner = next((mon for mon, value in zip(mons, keys(mons, state['team']))
                        if value in state['team'] and mon.level < state['cap']), None)
        if partner:
            begin(policy, kinds.project({'identity': identity(partner), 'target': partner.species,
                'item': None, 'species': partner.species, 'terminal': True, 'level_goal': state['cap']}), snapshot)
            goal = train(policy, snapshot, mem, Goal)
            if goal:
                return goal
            if policy.menu:
                return Goal('tower_training_menu', 'Finish preparing the Tower training partner', name, snapshot.x,
                            snapshot.y, lead='train')
        state['trained'] = True
        begin(policy, state['previous_training'])
    if not state.get('preparation_center'):
        if name == 'OLIVINE_POKECENTER_1F':
            state['preparation_center'] = True
        else:
            # A catch on the way comes along, as Olivine has a PC.
            goal = assemble(policy, snapshot, state['original'], Goal, 'Prepare the adventure team for travel to Olivine',
                            extras=True)
            if goal:
                return goal
            # TRAVEL runs from plain wild battles. The lead is often a slow staller, and long fights would send
            # it back to heal.
            return Goal('tower_travel', 'Travel to Olivine before preparing the Tower team', 'OLIVINE_POKECENTER_1F', 5, 6,
                        kind=TRAVEL)
    goal = assemble(policy, snapshot, state['team'], Goal, 'Prepare three partners for the Battle Tower')
    if goal:
        return goal
    if not assembled(snapshot, state['team']):
        # A partner is gone or storage has no room left.
        state['abandoned'] = state['returning'] = True
        return journey(policy, snapshot, Goal)
    if over_cap(snapshot, state):
        # The Tower refuses this level now, so it backs off like a lost challenge.
        state['abandoned'] = state['returning'] = True
        record_result(policy, state['cap'], 0)
        return journey(policy, snapshot, Goal)
    options = []
    toxic, machine = TOXIC
    protected = FIELD_MOVES | {105, toxic}
    team = [(slot, mon) for slot, mon in enumerate(snapshot.party) if not queued(policy, mon)]
    for slot, mon in team:
        if (105 in mon.moves and toxic not in mon.moves and toxic in policy.data.species[mon.species]['machines']
                and dict(snapshot.items).get(policy.data.items[machine])):
            weakest = min((move for move in mon.moves if move not in protected),
                          key=lambda move: attack_value(policy.data, mon, move), default=None)
            goal = weakest is not None and prepare(policy, snapshot, Teach(toxic, slot, replace_move=weakest), Goal, name,
                                                   'tower_toxic', 'Prepare Toxic for opponents that withstand direct attacks')
            if goal:
                return goal
    for slot, mon in team:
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
        # The receptionist would only offer the prize again.
        state['abandoned'] = state['returning'] = True
        return journey(policy, snapshot, Goal)
    if goal:
        return goal
    return Goal('tower_enter', 'Enter the Battle Tower challenge', 'BATTLE_TOWER_1F', 7, 7, 'up')


def prepare(policy, snapshot, task, Goal, name, key, label):
    """The preparation goal that runs ``task``, or None while the game refuses it."""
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
