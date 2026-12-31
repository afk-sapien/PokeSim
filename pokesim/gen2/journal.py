"""Gen II journal entries."""
from __future__ import annotations

from ..events import (HIGH, LOW, MINIMAL, MONEY_MILESTONES, NORMAL, PLAYTIME_MILESTONE_HOURS, URGENT, evolution_detail,
                      release_title)
from ..progress_events import mon_identity
from ..runtime.ledger import pokemon_key

# The legendary birds, Mewtwo and Mew, then Raikou, Entei, Suicune, Lugia, Ho-Oh and Celebi.
LEGENDARY_DEX = frozenset({144, 145, 146, 150, 151, 243, 244, 245, 249, 250, 251})

# pret constants/trainer_constants.asm, the same in Gold, Silver and Crystal up to Mysticalman.
TRAINER_NAMES = (
    None, 'Falkner', 'Whitney', 'Bugsy', 'Morty', 'Pryce', 'Jasmine', 'Chuck', 'Clair', 'Rival', 'Pokémon Prof.',
    'Will', 'Cal', 'Bruno', 'Karen', 'Koga', 'Lance', 'Brock', 'Misty', 'Lt. Surge', 'Scientist', 'Erika',
    'Youngster', 'Schoolboy', 'Bird Keeper', 'Lass', 'Janine', 'Cooltrainer', 'Cooltrainer', 'Beauty',
    'PokéManiac', 'Rocket Grunt', 'Gentleman', 'Skier', 'Teacher', 'Sabrina', 'Bug Catcher', 'Fisher', 'Swimmer',
    'Swimmer', 'Sailor', 'Super Nerd', 'Rival', 'Guitarist', 'Hiker', 'Biker', 'Blaine', 'Burglar', 'Firebreather',
    'Juggler', 'Blackbelt', 'Rocket Executive', 'Psychic', 'Picnicker', 'Camper', 'Rocket Executive', 'Sage',
    'Medium', 'Boarder', 'Pokéfan', 'Kimono Girl', 'Twins', 'Pokéfan', 'Red', 'Blue', 'Officer', 'Rocket Grunt',
    'Mysticalman')
RIVALS = frozenset({9, 42})
RED = 63
ELITE_FOUR = frozenset({11, 13, 14, 15, 16})        # Will, Bruno, Karen, Koga and the Champion, Lance
NOTABLE_TRAINERS = frozenset({1, 2, 3, 4, 5, 6, 7, 8, 17, 18, 19, 21, 26, 35, 46, 64, 51, 55, 63}) | RIVALS
UNNAMED = frozenset({'', '???'})                     # the cartridge names the rival ??? until the player does


def trainer_name(tc, rival):
    if tc in RIVALS:
        return 'the rival' if rival in UNNAMED else f'rival {rival}'
    return TRAINER_NAMES[tc] if 0 < tc < len(TRAINER_NAMES) else f'trainer #{tc}'


def _label(mon):
    return mon.nick if mon.nick and mon.nick.upper() != mon.name.upper() else mon.name


def _species(data, dex):
    return data.species.get(dex, {}).get('name') or f'#{dex}'


def catch(data, dex, before, snapshot, event):
    """The row for a new owned entry, from a catch, a gift, a trade, a hatch or an evolution."""
    battle = snapshot.in_battle == 1 or before is not None and before.in_battle == 1
    name = _species(data, dex)
    if dex in LEGENDARY_DEX and battle:
        level = snapshot.enemy_level or (before.enemy_level if before else 0)
        return event('catch', f'Caught the legendary {name}!',
                     f'A level {level} {name} on {snapshot.map_name}. Pokédex: {len(snapshot.owned)} owned.',
                     priority=URGENT, progress='dex', species=dex)
    return event('catch', f'{name} joined the Pokédex', priority=HIGH, progress='dex', species=dex)


def _key_items(data, snapshot):
    pockets = getattr(snapshot, 'pockets', None) or {}
    hms = {data.items.get(f'HM{i:02d}') for i in range(1, 8)} - {None}
    return [item for item, _ in pockets.get('key', ())] + [item for item, _ in pockets.get('machines', ()) if item in hms]


def blackout(data, fought, snapshot, event):
    """The row for a party that fainted in the battle ``fought``."""
    foe = f' fighting a {_species(data, fought.enemy_species)}' if fought.in_battle == 1 else ''
    red = fought.in_battle == 2 and fought.trainer_class == RED
    return event('blackout', 'Lost to Red' if red else 'Blacked out!',
                 f'The whole party fainted on {snapshot.map_name}{foe}.', priority=HIGH if red else LOW)


def events(before, snapshot, history, data, event, last=None):
    """The rows for what changed between two consecutive snapshots.

    ``history`` keeps the money and play time milestones across restarts. ``last`` (losses.LastBattle) must
    see every snapshot, since the one that first shows a blackout no longer reads the battle.
    """
    if not snapshot.valid or not snapshot.started:
        return []
    lost = None if last is None else last.observe(snapshot)
    if before is None or not before.valid or not before.started:
        return []
    out = []
    for dex in sorted(snapshot.seen - before.seen - (snapshot.owned - before.owned)):
        out.append(event('seen', f'Saw {_species(data, dex)} for the first time', priority=MINIMAL, notable=False))

    if len(before.party) == len(snapshot.party):
        for old, mon in zip(before.party, snapshot.party):
            if ((old.species, old.trainer_id, old.dvs) == (mon.species, mon.trainer_id, mon.dvs) and not mon.egg
                    and old.hp > 0 and mon.hp == 0 and not snapshot.all_fainted):
                out.append(event('faint', f'{_label(mon)} fainted', priority=MINIMAL, notable=False))
    if snapshot.all_fainted and not before.all_fainted:
        out.append(blackout(data, lost or snapshot, snapshot, event))

    if before.in_battle == 2 and snapshot.in_battle == 0 and not (before.all_fainted or snapshot.all_fainted):
        tc = before.trainer_class
        name = trainer_name(tc, snapshot.rival_name)
        priority = URGENT if tc in ELITE_FOUR else HIGH if tc in NOTABLE_TRAINERS else MINIMAL
        out.append(event('trainer', f'Defeated {name}', f'On {snapshot.map_name}.', priority=priority,
                         notable=priority > MINIMAL))

    held = set(_key_items(data, before))
    for item in dict.fromkeys(_key_items(data, snapshot)):
        if item not in held:
            out.append(event('item', f'Got the {data.item_names.get(item, f"item #{item}")}',
                             f'On {snapshot.map_name}.', priority=HIGH, progress='item', needed=True))

    reached = history.setdefault('money_milestones', [])
    for mark in MONEY_MILESTONES:
        if snapshot.money >= mark > before.money and mark not in reached:
            reached.append(mark)
            out.append(event('money', f'Wallet passed ${mark:,}', priority=NORMAL if mark >= 100_000 else MINIMAL,
                             notable=mark >= 100_000))

    if snapshot.rival_name not in UNNAMED and before.rival_name in UNNAMED:
        out.append(event('name', f'The rival is named {snapshot.rival_name}'))

    hours = snapshot.playtime[0]
    played = history.setdefault('playtime_milestones', [])
    if hours and hours % PLAYTIME_MILESTONE_HOURS == 0 and hours not in played and before.playtime[0] != hours:
        played.append(hours)
        out.append(event('playtime', f'{hours} hours of play time',
                         f'{len(snapshot.owned)} owned, {bin(snapshot.badges).count("1")} badges, on {snapshot.map_name}.',
                         priority=LOW))
    return out


def party_events(before, snapshot, data, event):
    """A hatch, an evolution or a level gain of each party Pokémon since ``before``. One whose key matches
    more than one in ``before`` is skipped."""
    if not before:
        return []
    earlier = {}
    for old in before.party:
        key = pokemon_key(old)
        earlier[key] = None if key in earlier else old
    out = []
    for mon in snapshot.party:
        old = earlier.get(pokemon_key(mon))
        if old is None:
            continue
        if old.egg and not mon.egg:
            out.append(event('hatch', f'{mon.name} hatched from its Egg', priority=4, species=mon.species))
        elif old.species != mon.species and any(row['species'] == mon.species
                                               for row in data.species[old.species]['evolutions']):
            out.append(event('evolve', f'{old.name} evolved into {mon.name}', priority=4,
                             detail=evolution_detail(old.species, mon.species)))
        elif mon.level > old.level and not mon.egg:
            out.append(event('level', f'{mon.nick} grew to level {mon.level}',
                             priority=4 if mon.level in (50, 100) else 2, notable=mon.level % 10 == 0,
                             species=mon.species, identity=mon_identity(mon.trainer_id, mon.dvs, mon.species),
                             score=mon.level))
    return out


def level_ball(tracker, data, event):
    """The row for a catch with a Level Ball. A 'catch' row would count as progress, and a notable one is sent out."""
    species, tracker.level_ball = tracker.level_ball, None
    return [event('caught', f'Caught {_species(data, species)} with a Level Ball', 'Kurt in Azalea Town made the ball.',
                  priority=LOW, notable=False)] if species else []


def present(policy, data, event):
    """The row for a catch made to be traded (presents.py), as quiet as level_ball's."""
    species, policy.present_caught = policy.present_caught, None
    return [event('caught', f'Caught {_species(data, species)} to give to another of your games',
                  'It goes with the next trade.', priority=LOW, notable=False)] if species else []


def savings(menu, before, snapshot, event):
    """The row for money Mom handed over."""
    from .bank import Savings
    if not isinstance(menu, Savings) or before is None or snapshot.money <= before.money:
        return []
    return [event('money', f'Picked up ${snapshot.money - before.money:,} of savings from Mom', priority=LOW)]


def _member(mon):
    return [mon.species, mon.trainer_id, list(mon.dvs)]


def fed(menu, snapshot, event):
    """The one row of a visit to the bag that gave vitamins, once it closes the bag."""
    from .menus import Vitamins
    if not isinstance(menu, Vitamins) or menu.phase != 'exit' or menu.told or not menu.given:
        return []
    menu.told, data = True, snapshot.data
    counts = [f'{count} {data.item_names[data.items[name]]}' for name, count in menu.given.items()]
    mon = snapshot.party[menu.slot]
    return [event('item', f'{_label(mon)} got {" and ".join(filter(None, (", ".join(counts[:-1]), counts[-1])))}',
                  'Vitamins from the bag make it stronger before it trains toward level 100.', priority=LOW, species=mon.species)]


class Releases:
    """Journal a spare that a planner Release task let go.

    It counts as released once it is gone from the party and every box on two observations in a row, so a
    half-written box read is not a release. Link preparation logs its own releases.
    """
    def __init__(self):
        self.member = self.mon = None
        self.missing = 0
        self.value = ''

    def observe(self, menu, snapshot, data, event, value=None):
        """``value(snapshot, mon)`` gives the spare's PC value text."""
        from .menus import Release
        task = menu if isinstance(menu, Release) and menu.member else None
        if task is not None and task.member != self.member:
            mon = next((mon for mon in snapshot.stored if _member(mon) == task.member), None)
            if mon is not None:
                self.member, self.mon, self.missing = task.member, mon, 0
                self.value = value(snapshot, mon) if value else ''
        if self.member is None:
            return []
        if any(_member(mon) == self.member for mon in snapshot.party + snapshot.stored):
            self.missing = 0
            if task is None:
                # The task ended with the spare still here, so the game refused it.
                self.member = self.mon = None
            return []
        self.missing += 1
        if self.missing < 2:
            return []
        mon, self.member, self.mon = self.mon, None, None
        name = _species(data, mon.species)
        quote = f' PC value: {self.value}.' if self.value else ''
        return [event('release', release_title(name),
                      f'Storage was nearly full, so a duplicate {name} Lv {mon.level} was let go on {snapshot.map_name}.{quote}',
                      priority=MINIMAL, notable=False, species=mon.species)]
