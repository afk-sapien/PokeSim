"""Opponent preparation and party development using observable team capabilities."""
from dataclasses import asdict, replace

from .battle import HEALING, damage, effectiveness, ranked_moves
from .. import investment
from ..game_data import current_variant
from ..planning import cost
from ..planning.readiness import hp_stat, matched, score as matchup, stat as trainer_stat
from ..pokemon import experience_at_level
from ..ram import BOX_CAPACITY, DEX_NAMES, PartyMon
from ..strategy_data import ITEMS, MAPS, MOVES, SPECIES, event_set

OPPONENTS = {
    1: ('Brock', 'ONIX', 14), 2: ('Misty', 'STARMIE', 21),
    4: ('Lt. Surge', 'RAICHU', 24), 8: ('Erika', 'VILEPLUME', 29),
    16: ('Koga', 'WEEZING', 43), 32: ('Sabrina', 'ALAKAZAM', 43),
    64: ('Blaine', 'ARCANINE', 47), 128: ('Giovanni', 'RHYDON', 50),
    256: ('Lorelei', 'LAPRAS', 56), 257: ('Bruno', 'MACHAMP', 58),
    258: ('Agatha', 'GENGAR', 60), 259: ('Lance', 'DRAGONITE', 62),
    260: ('the Champion', 'ALAKAZAM', 59),
}
if current_variant() == 'yellow':
    # Yellow's leaders field the teams from the anime, from pret/pokeyellow parties.asm.
    OPPONENTS.update({
        1: ('Brock', 'ONIX', 12), 4: ('Lt. Surge', 'RAICHU', 28), 8: ('Erika', 'WEEPINBELL', 32),
        16: ('Koga', 'VENOMOTH', 50), 32: ('Sabrina', 'ALAKAZAM', 50),
        64: ('Blaine', 'ARCANINE', 54), 128: ('Giovanni', 'RHYDON', 55),
    })
# A randomized adventure with shuffled trainers meets whatever now holds each ace's party slot.
from ..randomized import gen1_opponents
OPPONENTS = gen1_opponents(OPPONENTS, SPECIES)


# Yellow's Pikachu follows the player and loses friendship when it leaves the party,
# so it never becomes a deposit candidate there.
STAYS_IN_PARTY = ({sid for sid, data in SPECIES.items() if data.get('name') == 'PIKACHU'}
                  if current_variant() == 'yellow' else set())
FLASH = 148


def stays_in_party(s, mon):
    """Whether this party member is Yellow's starter Pikachu, which never leaves the party.

    pret/pokeyellow IsStarterPikachuAliveInOurParty treats a Pikachu as the starter only when its
    trainer ID is the player's. A Pikachu traded in from another game can go to the PC like any
    other Pokémon. Kept for every Pikachu, a party of HM holders and a traded Pikachu had no one
    left to deposit, so every trade into Yellow failed to make room.
    """
    species = mon['species'] if isinstance(mon, dict) else mon.species
    if species not in STAYS_IN_PARTY:
        return False
    player = getattr(s, 'player_id', None)
    trainer = mon.get('trainer_id') if isinstance(mon, dict) else getattr(mon, 'trainer_id', None)
    return player is None or trainer is None or trainer == player


def potential(species, teammates=()):
    data = SPECIES.get(species, {})
    covered = {t for p in teammates for t in p.types}
    return sum(data.get('stats', [0])) + 70 * len(set(data.get('types', [])) - covered)


def storage_headroom(s):
    """Free slots across every box."""
    return sum(BOX_CAPACITY - count for count in s.box_counts)


def evolutions():
    """Each Pokédex number's next stages from the game data, for pcvalue.Inputs.evolutions."""
    if not _EVOLUTIONS:
        from .collection import EVOS
        dex = lambda sid: SPECIES.get(sid, {}).get('dex', 0)  # noqa: E731
        _EVOLUTIONS.update({dex(sid): tuple(dex(row['species']) for row in rows) for sid, rows in EVOS.items() if dex(sid)})
    return _EVOLUTIONS


_EVOLUTIONS = {}


def hunt_focus(project):
    """The Pokédex number an open DV hunt works on, for pcvalue.Inputs.focus. Its best copy is locked
    until the hunt ends."""
    project = project or {}
    found = SPECIES.get(project.get('species'), {}).get('dex') if project.get('dv_hunt') else None
    return frozenset({found}) if found else frozenset()


def release_rated(s, preferences=None, roles=(), stock=(), partners=frozenset(), gifts=frozenset(),
                  rewards=frozenset(), requested=None, demand=None, favor=None, extra=(), team=frozenset(),
                  focus=frozenset()):
    """Every Pokémon scored with pcvalue.rate. ``demand`` maps a Pokédex number to the linked adventures
    missing it, which keeps that many copies and counts as trade demand. ``favor`` is the Favor shiny or
    Favor DVs setting, ``extra`` adds rows such as an incoming trade, ``team`` and ``focus`` are as in
    pcvalue.Inputs and the rest are as in ``entries``. The snapshot's Pokédex is Inputs.owned, so a
    family keeps copies for its missing stages."""
    from collections import Counter
    from ..investment import dex_rarity
    from ..pcvalue import Inputs, rate
    owned = getattr(s, 'owned', None)
    return rate([*entries(s, preferences, roles, stock, partners, gifts, rewards, requested), *extra],
                Inputs(demand=dict(demand or {}), wishes=Counter(demand or {}), favor=favor, rarity=dex_rarity,
                       team=frozenset(team), focus=frozenset(focus), evolutions=evolutions(),
                       owned=None if owned is None else frozenset(owned)))


def team_keys(party):
    """The (dex, DVs) of each party member with known DVs, for pcvalue.Inputs.team."""
    return frozenset((SPECIES.get(mon.species, {}).get('dex', 0), tuple(mon.dvs)) for mon in party
                     if len(getattr(mon, 'dvs', ())) == 5)


def spare_copies(s, stock=()):
    """Boxed duplicates that may be given up, lowest value first, as (box, position, level).

    Species in ``stock`` hold a plan role for their best copies (pcvalue.ROLE_COPIES).
    """
    from ..pcvalue import queue
    return [(*row.entry.slot, row.entry.level) for row in queue(release_rated(s, stock=stock))
            if row.status == 'spare' and not row.entry.requested]


# The last release_target inputs, its answer, and the chosen Pokémon's species and PC value text with
# whether nothing at all may go (release_note).
_RELEASE = [None, None, None]


def release_target(s, stock=(), reserved=(), partners=frozenset(), gifts=frozenset(), preferences=None,
                   demand=None, rewards=frozenset(), requested=None, roles=(), favor=None, team=frozenset(),
                   focus=frozenset()):
    """The next Pokémon to release as (box, position), or None (pcvalue.py). Only a stored spare may go:
    the party, a plan's trainee or partner and a ``team`` member deposited at this visit are floors.

    The lowest-value Pokémon that may go is chosen among the ones a refill needs, ordered for one PC
    visit: the open box first, then the box holding the most of them. This ranks every stored copy and
    is asked on every step while storage is tight, so the answer is kept until the party, the PC or the
    inputs change. A slot the PC list cannot reach, or whose release just failed, belongs in
    ``reserved``. The other inputs are as in ``entries``.
    """
    reserved = frozenset(reserved)
    freeze = lambda mapping: tuple(sorted((mapping or {}).items()))  # noqa: E731
    key = (tuple(s.party), getattr(s, 'stored_details', None), getattr(s, 'stored_pokemon', None),
           frozenset(stock.items() if isinstance(stock, dict) else stock), reserved, frozenset(partners), frozenset(gifts),
           getattr(s, 'player_id', None),
           getattr(s, 'active_box', None), tuple(getattr(s, 'box_counts', ()) or ()),
           tuple(sorted((key, (value or {}).get('state')) for key, value in (preferences or {}).items())),
           freeze(demand), frozenset(rewards), freeze(requested), frozenset(roles), favor, frozenset(team),
           frozenset(focus), frozenset(getattr(s, 'owned', ()) or ()))
    try:
        hash(key)
    except TypeError:
        key = object()
    if _RELEASE[0] != key:
        _RELEASE[:] = [key, *_release_target(s, stock, reserved, partners, gifts, preferences, demand, rewards,
                                             requested, roles, favor, team, focus)]
    return _RELEASE[1]


def release_note():
    """The last release_target answer's (species, PC value text), None when it found none, and whether
    nothing at all may go, so the journal can say why and say once that the PC is full."""
    note = _RELEASE[2]
    return (note[0] if note else None), bool(note and note[1])


def stock_kind(stock, species):
    """'plan', 'trade' or None for a species in ``stock``. A plain set counts as plan stock."""
    if species not in stock:
        return None
    return stock[species] if isinstance(stock, dict) else 'plan'


def entries(s, preferences=None, roles=(), stock=(), partners=frozenset(), gifts=frozenset(), rewards=frozenset(),
            requested=None):
    """The party and PC as pcvalue rows.

    ``preferences`` are the stored trade preferences: Keep locks a Pokémon, and an offered one is
    capped stock. ``roles`` are the trade keys of the Pokémon a running project relies on and ``stock``
    the species it works with (a dict from plan_inputs marks a trade's give 'trade', which holds a role
    but no floor), ``partners`` the linked adventures' trainer ids, ``gifts`` the species this version
    gives only as a gift or fossil, ``rewards`` the League reward marks (rewards.marks) and
    ``requested`` maps a trade key to an owner's release request, which goes to the one Pokémon it
    names (named_requests).
    """
    from ..pcvalue import Entry, held_origin
    from ..rewards import mark
    from ..trade.preferences import identity, legacy_lock
    preferences, requested = preferences or {}, requested or {}
    player = getattr(s, 'player_id', None)
    rows = []
    mons = held(s)
    named = named_requests(s, requested, mons)
    for index, mon in enumerate(mons):
        data = SPECIES.get(mon['species'], {})
        dex, trainer, dvs = data.get('dex', 0), mon.get('trainer_id'), tuple(mon.get('dvs') or ())
        state = (preferences.get(identity(mon)) or {}).get('state') if preferences and trainer is not None else None
        kind = stock_kind(stock, mon['species'])
        origin = held_origin(dex, reward=trainer is not None and len(dvs) == 5 and mark(trainer, dvs) in rewards,
                             gift=trainer == player and mon['species'] in gifts,
                             stranger=player is not None and trainer is not None and trainer != player
                             and trainer not in partners)
        rows.append(Entry(
            None if mon['box'] is None else (mon['box'], mon['position']), (dex, 0),
            DEX_NAMES.get(dex, data.get('name', '?').replace('_', ' ').title()),
            mon['level'], mon.get('experience', 0), dvs, tuple(mon.get('stat_exp') or ()), False, origin,
            state in ('locked', 'withdrawn') or bool(preferences) and legacy_lock(preferences, mon),
            trainer is not None and identity(mon) in roles, state == 'offered' or kind is not None,
            requested[named[index]] if index in named else '', mon,
            kind == 'trade' or state == 'offered' and kind != 'plan'))
    return rows


def held(s):
    """The party, then the boxed rows, as entries rates them."""
    return [*(asdict(mon) | {'box': None} for mon in s.party), *s.storage_entries()]


def _reader(s, mons):
    """The family keys of ``mons``, held(s), and a reader of one as the PC page lists it (preferences.answering)."""
    from functools import cache
    from ..trade.preferences import identity
    from ..web.pokedex import party_record, stored_record
    party = len(s.party)

    @cache
    def game():
        return s.to_dict()

    def listed(index):
        if index < party:
            return party_record(game()['party'][index], index + 1)
        return stored_record(game()['storage']['pokemon'][index - party])
    return [identity(mon) for mon in mons], listed


def named_requests(s, requested, mons=None):
    """{index in held(s): the key of the owner's release request that names it} (preferences.picked)."""
    from ..trade.preferences import picked
    if not requested:
        return {}
    return picked(requested, *_reader(s, held(s) if mons is None else mons))


def request_slots(s, key):
    """The (box, position) of each held Pokémon a release request's key names, None for a party copy."""
    from ..trade.preferences import answering
    mons = held(s)
    return [None if mons[index]['box'] is None else (mons[index]['box'], mons[index]['position'])
            for index in answering(key, *_reader(s, mons))]


def requested_slots(s, requested, preferences=None, reserved=()):
    """The boxed slots of the owner's release requests that a release may take, outside ``reserved``.
    A Keep, party, egg or unconfirmed last copy request waits, so it never starts a visit."""
    from ..pcvalue import requested as asked
    if not requested:
        return []
    return [row.entry.slot for row in asked(release_rated(s, preferences, requested=requested))
            if row.entry.slot not in frozenset(reserved)]


def held_requests(s, requested):
    """The keys of the owner's release requests that name a held Pokémon, or None while a boxed row is
    only the compact species and level fallback, which names no trainer, so no request can be told gone."""
    if any(mon.get('trainer_id') is None for mon in s.storage_entries()):
        return None
    return set(named_requests(s, requested).values())


def _release_target(s, stock, reserved, partners, gifts, preferences, demand, rewards, requested, roles, favor, team=frozenset(),
                    focus=frozenset()):
    from ..planning.ledger import box_wanted
    from ..pcvalue import deadlocked, releases, requested as asked
    every = release_rated(s, preferences, roles, stock, partners, gifts, rewards, requested, demand, favor, team=team,
                          focus=focus)
    rated = [row for row in every if row.entry.slot not in reserved]
    # The visit takes every owner request, as in Gold, Silver and Crystal (gen2/ledger.py).
    chosen = releases(rated, max(box_wanted(storage_headroom(s), True), len(asked(rated)), 1),
                      getattr(s, 'active_box', None))
    row = chosen[0] if chosen else None
    return (row.entry.slot if row else None,
            ((row.entry.record['species'], row.describe()) if row else None,
             deadlocked(every, storage_headroom(s))))


def dark_cave_ahead(s):
    """Whether Rock Tunnel, Kanto's only dark cave and the road to Lavender Town, is still ahead.

    A snapshot without the towns entered (a Gen II one) has no Rock Tunnel to light.
    """
    visited = getattr(s, 'towns_visited', None)
    return visited is not None and not visited >> MAPS['LAVENDER_TOWN'] & 1


def reserve_to_deposit(s, *, prefer_completed=False):
    strongest = max(range(len(s.party)), key=lambda i: s.party[i].level, default=None)
    # The party's only Flash user stays until the run reaches Lavender Town. A Clefairy taught Flash
    # on Route 2 was swapped at a Pokémon Center for a stronger Diglett before Rock Tunnel, and the
    # run walked the cave dark after making the trip for the HM.
    kept = (15, 19, 57, 70) + ((FLASH,) if dark_cave_ahead(s) else ())
    candidates = [i for i, p in enumerate(s.party) if i != strongest and not stays_in_party(s, p)
                  and not any(move in kept
                              and not any(move in other.moves for j, other in enumerate(s.party) if j != i)
                              for move in p.moves)]
    return min(candidates, key=lambda i: (not (prefer_completed and s.party[i].level >= 100),
                                         s.party[i].level * 10 + potential(s.party[i].species))) if candidates else None


def battles_to_level(mon, gain):
    """The wild battles ``mon`` needs for its next level when each pays ``gain`` experience."""
    growth = SPECIES.get(mon.species, {}).get('growth')
    have = max(mon.experience, experience_at_level(mon.level, growth))
    return (experience_at_level(mon.level + 1, growth) - have) / max(1, gain)


def development_candidate(s, encounter_level, gain=None):
    """The party slot a development excursion on this map trains, or None.

    ``gain`` is the experience one wild battle here pays at the map's top encounter level, from the
    cartridge's tables. A trainee the worth oracle says is not worth the battles (pcvalue.trains) is not
    trained here. Without the tables the rule is not applied.
    """
    from ..pcvalue import trains
    if len(s.party) < 2:
        return None
    lead_level = max(p.level for p in s.party)
    worth = lambda p: trains(None if gain is None else battles_to_level(p, gain))
    # Yellow's Pikachu cannot be boxed, so it is trained first. Battle switching covers a tougher opponent
    # and shares the experience.
    candidates = [i for i, p in enumerate(s.party)
                  if p.level < lead_level * 0.8 and stays_in_party(s, p) and p.level + 12 >= encounter_level
                  and p.hp >= p.max_hp * 0.85 and not p.status and worth(p)
                  and any(MOVES.get(m, {}).get('power') and pp for m, pp in zip(p.moves, p.pp))]
    if candidates:
        return candidates[0]
    candidates = [i for i, p in enumerate(s.party)
                  if p.level < lead_level * 0.8 and p.level + 2 >= encounter_level
                  and p.hp >= p.max_hp * 0.85 and not p.status and worth(p)
                  and any(MOVES.get(m, {}).get('power') and pp for m, pp in zip(p.moves, p.pp))]
    return max(candidates, key=lambda i: potential(s.party[i].species, [p for j, p in enumerate(s.party) if i != j])) if candidates else None


def next_opponent(s):
    for bit in (1, 2, 4, 8, 16, 32, 64, 128):
        if not s.badges & bit:
            return bit
    flags = ('EVENT_BEAT_LORELEIS_ROOM_TRAINER_0', 'EVENT_BEAT_BRUNOS_ROOM_TRAINER_0',
             'EVENT_BEAT_AGATHAS_ROOM_TRAINER_0', 'EVENT_BEAT_LANCE')
    rooms = ('LORELEIS_ROOM', 'BRUNOS_ROOM', 'AGATHAS_ROOM', 'LANCES_ROOM', 'CHAMPIONS_ROOM')
    current = next((i for i, room in enumerate(rooms) if MAPS[room] == s.map), None)
    if current is None:
        return 256
    return min(260, 256 + current + int(current < 4 and event_set(s.event_flags, flags[current])))


_READINESS = {}


def rested(mon):
    """``mon`` as the nurse hands it back: full HP, no status and full PP."""
    return replace(mon, hp=mon.max_hp, status=0,
                   pp=tuple(mon.max_pp) or tuple(MOVES.get(move, {}).get('pp', 0) for move in mon.moves))


def readiness(s, bit=None, real=False):
    """Estimate the party against the next opponent, or the one ``bit`` names, with ``real`` against the moves
    a gym leader has on this run's cartridge (foe).

    The planner asks several times per step, so each answer is kept until the opponent, the
    party or the bag changes. Callers get their own copy, as a fresh estimate would give them.
    """
    bit = bit or next_opponent(s)
    tables = (id(SPECIES), id(MOVES), id(OPPONENTS), id(HEALING), id(ITEMS), investment.cartridge_path(),
              damage, ranked_moves, effectiveness)
    if _READINESS.get('tables') != tables or len(_READINESS) > 64:
        _READINESS.clear()
        _READINESS['tables'] = tables
    key = (bit, real, tuple(s.party), tuple(s.items))
    try:
        hash(key)
    except TypeError:
        # Stand-in party members that cannot be hashed are estimated every time.
        return _readiness(s, bit, real)
    result = _READINESS.get(key)
    if result is None:
        result = _READINESS[key] = _readiness(s, bit, real)
    return {**result, 'members': [dict(row) for row in result['members']], 'concerns': list(result['concerns'])}


# The guessed last move of each ace. The waits before a gym leader read the cartridge's own (gym_leaders), and
# the League keeps its guess there too until a follow-up reads the League's moves as well.
GUESSED_MOVES = {1: 'BIDE', 2: 'BUBBLEBEAM', 4: 'THUNDERBOLT', 8: 'MEGA_DRAIN',
                 16: 'TOXIC', 32: 'PSYWAVE', 64: 'FIRE_BLAST', 128: 'FISSURE',
                 256: 'BLIZZARD', 257: 'FISSURE', 258: 'TOXIC', 259: 'BARRIER'}


def gym_leaders():
    """The gym leaders on this run's cartridge (cost.gym_leaders), or none when the run names no cartridge."""
    return cost.gym_leaders(investment.cartridge_path(), current_variant()) if investment.rom_configured() else {}


def foe(bit, real=False):
    """The ace the boss ``bit`` is judged by, with the guessed move over its last, or, with ``real``, a gym
    leader's ace with the moves the cartridge writes over its level-up moves."""
    name, species_name, level = OPPONENTS[bit]
    sid, data = next(((sid, data) for sid, data in SPECIES.items() if data.get('name') == species_name))
    hp, attack, defense, speed, special = data['stats']
    stat = lambda base: trainer_stat(base, level)  # noqa: E731
    max_hp = hp_stat(hp, level)
    moves = list(data.get('initial_moves', [33]))
    for learned_level, mid in data.get('learnset', []):
        if learned_level <= level and mid not in moves:
            moves = [*moves, mid][-4:]
    if real:
        party, rows = gym_leaders().get(bit, ((), ()))
        ace = next((i for i, mon in enumerate(party) if (mon['species'], mon['level']) == (sid, level)), None)
        moves += [0] * (4 - len(moves))
        for member, slot, move in rows:
            if member == ace:
                moves[slot] = move
        moves = [move for move in moves if move]
    elif guess := next((mid for mid, move in MOVES.items() if move['name'] == GUESSED_MOVES.get(bit)), None):
        moves = moves[:3] + [guess]
    moves = tuple(moves)
    return PartyMon(sid, max_hp, max_hp, level, name, types=tuple(data['types']), moves=moves,
                    pp=(20,) * len(moves), attack=stat(attack), defense=stat(defense),
                    speed=stat(speed), special=stat(special))


def _readiness(s, bit, real):
    enemy = foe(bit, real)
    members = []
    for i, p in enumerate(s.party):
        moves = ranked_moves(p, enemy)
        attack_damage = max((damage(p.moves[k], p, enemy) * MOVES[p.moves[k]]['accuracy'] / 100
                             for _, k in moves), default=0)
        incoming = max((damage(mid, enemy, p) * MOVES[mid]['accuracy'] / 100 for mid in enemy.moves), default=1)
        score = matchup(p.hp, attack_damage, incoming, enemy.hp, p.speed < enemy.speed)
        if p.status:
            score //= 2
        members.append({'index': i, 'name': p.nick or p.name, 'level': p.level, 'score': score,
                        'coverage': any(effectiveness(MOVES[p.moves[k]]['type'], enemy.types) > 1 for _, k in moves),
                        'pp': sum(pp for m, pp in zip(p.moves, p.pp) if MOVES.get(m, {}).get('power'))})
    best = max(members, key=lambda row: row['score'], default=None)
    healing = sum(qty for item, qty in s.items if item in HEALING)
    revives = dict(s.items).get(ITEMS['REVIVE'], 0)
    concerns = []
    if not best or not matched(best['score']):
        concerns.append('The strongest matchup still needs preparation')
    if any(p.status or not p.hp and not p.pending for p in s.party):
        concerns.append('Heal fainted partners or status conditions')
    if best and best['pp'] < 8:
        concerns.append('Restore attack PP before the next challenge')
    if healing < (6 if bit >= 256 else 2):
        concerns.append('Carry more healing items')
    if bit >= 256 and revives < 2:
        concerns.append('Bring Revives for the League')
    return {'opponent': enemy.nick, 'score': best['score'] if best else 0,
            'lead': best['index'] if best else 0, 'members': members, 'concerns': concerns,
            'status': 'Prepared' if not concerns else 'Preparing',
            'note': 'Estimate against a representative opponent, not a win probability'}
