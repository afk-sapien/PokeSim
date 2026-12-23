"""Nickname vocabulary and bounded global customization without game-data imports."""
import hashlib
from functools import lru_cache

from pokecore.dvs import shiny_bytes

TRAINER_NAMES = (
    "ALEX", "ASH", "AVERY", "BLAIR", "CASEY", "CHARLIE", "DREW", "ELLIOT",
    "FINN", "HARPER", "JAMIE", "JORDAN", "JULES", "KAI", "KIT", "LANE",
    "MORGAN", "PARKER", "QUINN", "REESE", "RILEY", "ROBIN", "ROWAN", "SAGE",
    "SAM", "SKYE", "TAYLOR", "TOBY", "WREN", "ZIGGY",
)
# The naming screen only types A-Z and the cartridge keeps ten characters, so every name has to
# be upper case letters and no longer than that.
NAME_LIMIT = 10

# Keep the original written names and append valid combinations for more variety.
# Pool order does not give written names extra weight during random selection.
CURATED_NAMES = (
    "TAXFRAUD", "MEATWIFI", "SOUPCRIME", "LORDHONK", "WETSOCK",
    "BEEFCHIEF", "HAMWIZARD", "EGGLORD", "SIRBURPS", "TOEMAYOR",
    "CRUMBOSS", "GOOSELAW", "BAGELCOP", "MILKTHIEF", "GRAVYBOAT",
    "TUBASOUP", "WIFIGOBLIN", "DIRTNAP", "BONGOWATER", "BEANCRIME",
    "MEATBALL", "SADNAPKIN", "WORMBOSS", "FLOORMILK", "CHEESELAW",
    "SCREAMBEAN", "SPOONLORD", "TOILETHAM", "PANTSDAWG", "HOTLETTUCE",
    "YELLNOODLE", "BURPSMITH", "FLATBREAD", "GASSTATION", "BEEFSTICK",
    "BONKJOVI", "ELBOWSOUP", "SOGGYJEFF", "CHONKWARD", "GRIMBISCUT",
    "HONKSAUCE", "FUNGBOSS", "DAMPSTEVE", "GOBLINMODE", "FISHJURY",
    "MEATDEPT", "TINYRIOT", "WORMLEASE", "WOBBLECOP", "FRIDGEHAM",
    "UNCLEBONK", "SHRIMPMODE", "NACHOMANCY", "YAWNATHAN", "BREADPITT",
    "FROGCOURT", "SOUPWIZARD", "BEEFJAM", "TROUSERBAT", "BLORBERT",
    "HONKCEO", "SPORKLORD", "GRAVYGHOST", "SNEEZEBAG", "GOBLINFAX",
    "SLOPMAYOR", "TOADDEBT", "MOPWATER", "DAMPBREAD", "CORNWIZARD",
    "BONGOBEAN", "SIRWOBBLE", "MEATPOCKET", "CRABRAVE", "CHEESEFEET",
    "GOOFJUICE", "FLOORLORD", "EGGSCANDAL", "MILKDRAMA", "BORKUS",
    "WETLASAGNA", "HAMCRIME", "YELLMAN", "BREADGHOST", "GRUNKLE",
    "SOUPTAX", "HONKDEPT", "DUSTBUNNY", "FISHFELONY", "SPAMWIZARD",
    "CHUNKMAIL", "BEEFALARM", "GOBLINMATH", "WORMUNION", "BONKSAUCE",
    "TOASTGHOST", "SMALLCLAIM", "SNAILBAIL", "FROGDAD", "CHEESEMAGE",
)
NAME_PREFIXES = (
    "MEAT", "SOUP", "HONK", "BEEF", "EGG", "HAM", "MILK", "BREAD", "GRAVY",
    "BEAN", "WORM", "FROG", "SNAIL", "TOAST", "CRUMB", "MOP", "SOCK", "SPOON",
    "FORK", "TUBA", "BONGO", "DIRT", "DUST", "FISH", "SHRIMP", "NACHO", "CORN",
    "PANTS", "ELBOW", "TOE", "BURP", "SNEEZE", "YAWN", "WOBBLE", "CHONK",
    "SLOP", "DAMP", "WET", "SOGGY", "FLOOR", "FRIDGE", "GOBLIN", "CHEESE",
    "GOOSE", "BAGEL", "NOODLE", "PICKLE", "GRUB", "SWAMP", "MOTH",
    "TACO", "WAFFLE", "DONUT", "MUFFIN", "COOKIE", "PUDDLE", "JELLY", "JAM",
    "PLUM", "PEACH", "MELON", "KIWI", "OLIVE", "ONION", "GARLIC", "RADISH",
    "TURNIP", "SPUD", "LEMON", "LIME", "PEANUT", "CASHEW", "OAT", "RICE",
    "CEREAL", "KETTLE", "BUCKET", "BROOM", "DINO", "DUCK", "YAK", "MOOSE",
    "OTTER", "CRAB", "CLAM", "SQUID", "SLOTH", "BAT", "MOSS", "MUD",
    "RUST", "FUZZ", "FLUFF", "WIGGLE", "SQUISH", "WOOZY", "DIZZY", "SLEEPY",
    "TINY", "LOUD",
)
NAME_SUFFIXES = (
    "LORD", "BOSS", "CHIEF", "MAYOR", "WIZARD", "MAGE", "COP", "LAW", "CRIME",
    "TAX", "DEBT", "JURY", "COURT", "DEPT", "UNION", "GHOST", "DAD", "SMITH",
    "CEO", "FAX", "MATH", "MODE", "ALARM", "RIOT", "DRAMA", "THIEF", "BAIL",
    "WATER", "JUICE", "MAIL", "CLERK", "JUDGE", "FUND", "AUDIT",
    "BARON", "DUKE", "KING", "QUEEN", "KNIGHT", "WITCH", "MONK", "NINJA",
    "PIRATE", "ROBOT", "PILOT", "CHEF", "COACH", "SCOUT", "AGENT", "BARD",
    "POET", "HERO", "BEAST", "FIEND", "TROLL", "GNOME", "YETI", "GREMLIN",
    "GURU", "PAL", "BUD", "UNIT", "CREW", "SQUAD", "CLUB", "ZONE",
    "LAB", "DESK", "FILE", "VAULT",
)


# Words the screen classifiers look for as whole words. A nickname that equals
# one of these can be shown beside a menu (HUD, party list, naming field) and
# read as that menu, so such names are never generated or accepted.
MENU_WORDS = frozenset((
    # Gen 2 battle, party, pack and storage menus
    'FIGHT', 'PACK', 'RUN', 'ITEM', 'SWITCH', 'STATS', 'CANCEL', 'QUIT', 'USE', 'TYPE',
    'ABLE', 'TRADE', 'GIVE', 'TAKE', 'BUY', 'SELL', 'SAVE', 'SAVED', 'GEAR', 'LEVEL', 'BADGES',
    'NAME', 'DEL', 'END', 'GAME', 'CONTINUE', 'CHALLENGE', 'EXPLANATION', 'YES', 'NO',
    # Gen 1 menus and prompts
    'FORG', 'HEAL', 'FRESH', 'SODA', 'LEMONADE', 'RELEASED', 'PP', 'UP', 'TECHNIQUE',
))


def _paired_names():
    """Every prefix and suffix join that the cartridge can actually hold."""
    seen = set(CURATED_NAMES)
    names = []
    for prefix in NAME_PREFIXES:
        for suffix in NAME_SUFFIXES:
            name = prefix + suffix
            if len(name) <= NAME_LIMIT and name not in seen:
                seen.add(name)
                names.append(name)
    return tuple(names)


POKEMON_NAMES = CURATED_NAMES + _paired_names()


POOL_FIELDS = ('nickname_prefixes', 'nickname_suffixes', 'nickname_names',
               'nickname_excluded_prefixes', 'nickname_excluded_suffixes', 'nickname_excluded_names')
# The words that mark a shiny or perfect Pokémon's name. A saved list replaces its default, so a
# user can empty it.
SPECIAL_WORDS = {
    'nickname_shiny_prefixes': ('SHINY', 'STAR', 'GLOW', 'SPARK', 'PRISM'),
    'nickname_shiny_suffixes': ('SHINE', 'STAR', 'GLOW', 'SPARK', 'GLEAM'),
    'nickname_perfect_prefixes': ('ACE', 'ELITE', 'PRIME', 'GOD', 'MAX'),
    'nickname_perfect_suffixes': ('ACE', 'ELITE', 'PRIME', 'GOD', 'MAX'),
}
NICKNAME_FIELDS = (*POOL_FIELDS, *SPECIAL_WORDS)


def nickname_defaults():
    return {name: list(SPECIAL_WORDS.get(name, ())) for name in NICKNAME_FIELDS}


def validate_parts(values):
    if (not isinstance(values, dict) or not {'nickname_prefixes', 'nickname_suffixes'} <= set(values)
            or set(values) - set(NICKNAME_FIELDS)):
        raise ValueError('Provide nickname_prefixes and nickname_suffixes with supported nickname settings')
    # A pool that leaves no names is allowed. It means the bot keeps every species name.
    return {field: validate_words(field, parts) for field, parts in values.items()}


def validate_words(field, parts):
    """The words of one nickname list in upper case, each once, or a ValueError for one the bot cannot type."""
    full_names = field.endswith('_names')
    maximum = 500 if full_names else 100
    limit = NAME_LIMIT if full_names else 7
    if not isinstance(parts, (list, tuple)) or len(parts) > maximum:
        raise ValueError(f'Use at most {maximum} entries per nickname list')
    cleaned = []
    for part in parts:
        if not isinstance(part, str):
            raise ValueError('Nickname entries must be text')
        part = part.strip().upper()
        if not 1 <= len(part) <= limit or any(c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' for c in part):
            raise ValueError(f'Each nickname entry must contain 1 to {limit} letters A to Z')
        if full_names and part in MENU_WORDS:
            raise ValueError(f'{part} is a game menu word and would confuse the bot, pick another nickname')
        if part not in cleaned:
            cleaned.append(part)
    return cleaned


def saved_parts(registry):
    """The nickname lists the Library saved, without any it never saved.

    The marker words have their own key. A release before them refuses to start an adventure when
    ``nickname_parts`` holds a field it does not know, so a rollback would stop them all.
    """
    return {**registry.setting('nickname_parts', {}), **registry.setting('nickname_markers', {})}


def save_parts(registry, parts):
    registry.set_setting('nickname_markers', {field: parts[field] for field in SPECIAL_WORDS})
    registry.set_setting('nickname_parts', {field: parts[field] for field in POOL_FIELDS})


@lru_cache(maxsize=16)
def name_pool(prefixes=(), suffixes=(), full_names=(), excluded_prefixes=(), excluded_suffixes=(), excluded_names=()):
    """The names a pool gives. User parts add to the built-ins, so only exclusions can empty it.

    A Library that never saved a pool sends six empty lists, which is the built-in pool.
    """
    if not any((prefixes, suffixes, full_names, excluded_prefixes, excluded_suffixes, excluded_names)):
        return tuple(name for name in POKEMON_NAMES if name not in MENU_WORDS)
    names = dict.fromkeys(name for name in (*CURATED_NAMES, *full_names) if name not in MENU_WORDS)
    for prefix in (*NAME_PREFIXES, *prefixes):
        if prefix in excluded_prefixes:
            continue
        for suffix in (*NAME_SUFFIXES, *suffixes):
            if suffix not in excluded_suffixes and len(prefix + suffix) <= NAME_LIMIT and prefix + suffix not in MENU_WORDS:
                names[prefix + suffix] = None
    return tuple(name for name in names if name not in excluded_names)


def configured_pool():
    """Names the bot may give in this adventure. Empty means keep the species name.

    It is empty when the adventure turns nicknames off or the saved pool leaves no names.
    """
    from . import config
    if not getattr(config, 'NICKNAMES', True):
        return ()
    return name_pool(*_configured(POOL_FIELDS))


def _configured(fields):
    from . import config
    return tuple(tuple(getattr(config, field.upper(), ())) for field in fields)


def special_kind(dvs):
    """'shiny' or 'perfect' for the two stored DV bytes, by the badge's own rules, else None."""
    if dvs is None:
        return None
    return 'shiny' if shiny_bytes(dvs) else 'perfect' if bytes(dvs) == b'\xff\xff' else None


@lru_cache(maxsize=16)
def _special_pool(marker_prefixes, marker_suffixes, pool_parts):
    """A marker word joined to any word of the normal pool, never a name the normal pool can give."""
    prefixes, suffixes, _, excluded_prefixes, excluded_suffixes, excluded_names = pool_parts
    excluded = {*excluded_prefixes, *excluded_suffixes}
    words = dict.fromkeys(word for word in (*NAME_PREFIXES, *prefixes, *NAME_SUFFIXES, *suffixes)
                          if word not in excluded)
    names = [marker + word for marker in marker_prefixes if marker not in excluded_prefixes for word in words]
    names += [word + marker for marker in marker_suffixes if marker not in excluded_suffixes for word in words]
    refused = {*MENU_WORDS, *excluded_names, *name_pool(*pool_parts)}
    return tuple(dict.fromkeys(name for name in names if len(name) <= NAME_LIMIT and name not in refused))


def special_name(dvs, ordinary, occupied=()):
    """The name that shows a shiny or perfect Pokémon, or None to keep its ``ordinary`` name.

    ``ordinary`` is the name already drawn for it. The choice hashes that name instead of drawing
    again, so it repeats on a retry and every later ordinary name stays the same.
    """
    kind = special_kind(dvs)
    if kind is None or not configured_pool():
        return None
    markers = _configured((f'nickname_{kind}_prefixes', f'nickname_{kind}_suffixes'))
    pool = _special_pool(*markers, _configured(POOL_FIELDS))
    choices = [name for name in pool if name not in occupied] or pool
    if not choices:
        return None
    digest = hashlib.sha256(f'{kind}:{ordinary}'.encode()).digest()
    return choices[int.from_bytes(digest, 'big') % len(choices)]


def nickname_catalog(values):
    complete = {**nickname_defaults(), **values}
    pool = name_pool(*(tuple(complete[key]) for key in POOL_FIELDS))
    return {'prefixes': NAME_PREFIXES, 'suffixes': NAME_SUFFIXES, 'names': CURATED_NAMES,
            'special': {field.removeprefix('nickname_'): words for field, words in SPECIAL_WORDS.items()},
            'available': len(pool), 'examples': list(pool[:8])}


def validate_trainer_name(value):
    """Empty names retain random selection for older adventures and clients."""
    if not isinstance(value, str):
        raise ValueError('Trainer and rival names must be text')
    value = value.strip()
    if not value.isascii() or len(value) > 7 or any(c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' for c in value.upper()):
        raise ValueError('Trainer and rival names must use 1 to 7 letters A to Z')
    return value.upper()
