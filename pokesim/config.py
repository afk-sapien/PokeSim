import math
import os
from urllib.parse import urlsplit
from pathlib import Path

from pokecore.rom import KNOWN_ROM_SHA1 as KNOWN_ROM_SHA1

from .nicknames import NICKNAME_FIELDS, SPECIAL_WORDS, validate_words
from .yellow import YELLOW_NAME, YELLOW_SHA1

# Gen 1 cartridges whose verified layout PokeSim reads. Yellow uses translated Red addresses.
GEN1_ROM_SHA1 = {**KNOWN_ROM_SHA1, YELLOW_SHA1: YELLOW_NAME}


def _env(name, default):
    return os.environ.get(name, default)


ROM_PATH = Path(_env("ROM_PATH", "roms/pokered.gb"))
DATA_DIR = Path(_env("DATA_DIR", "data"))
PALETTE = _env("PALETTE", "original")
SPEED = float(_env("SPEED", "1"))            # emulation speed multiplier, 0 = unlimited
NICKNAMES = _env("NICKNAMES", "1") == "1"   # 0 = answer NO at every nickname prompt
NICKNAME_PREFIXES = tuple(filter(None, _env("NICKNAME_PREFIXES", "").split(",")))
NICKNAME_SUFFIXES = tuple(filter(None, _env("NICKNAME_SUFFIXES", "").split(",")))
NICKNAME_NAMES = tuple(filter(None, _env("NICKNAME_NAMES", "").split(",")))
NICKNAME_EXCLUDED_PREFIXES = tuple(filter(None, _env("NICKNAME_EXCLUDED_PREFIXES", "").split(",")))
NICKNAME_EXCLUDED_SUFFIXES = tuple(filter(None, _env("NICKNAME_EXCLUDED_SUFFIXES", "").split(",")))
NICKNAME_EXCLUDED_NAMES = tuple(filter(None, _env("NICKNAME_EXCLUDED_NAMES", "").split(",")))
# Unset keeps the default marker words. Set but empty means none, so those Pokémon get ordinary names.
NICKNAME_SHINY_PREFIXES, NICKNAME_SHINY_SUFFIXES, NICKNAME_PERFECT_PREFIXES, NICKNAME_PERFECT_SUFFIXES = (
    tuple(filter(None, _env(field.upper(), ",".join(words)).split(","))) for field, words in SPECIAL_WORDS.items())
POLICY = _env("POLICY", "strategic")
FAST_TEXT = _env("FAST_TEXT", "1") == "1"                  # force text speed FAST via wOptions
BATTLE_ANIMATIONS = _env("BATTLE_ANIMATIONS", "1") == "1"  # 0 = turn battle animations off (faster)
SEED = int(_env("SEED", "0")) or None
STARTER = _env("STARTER", "random").lower()
NTFY_URL = _env("NTFY_URL", "")              # e.g. https://ntfy.example.com/pokesim, empty = off
NTFY_TOKEN = _env("NTFY_TOKEN", "")
NTFY_MIN_PRIORITY = int(_env("NTFY_MIN_PRIORITY", "2"))   # 1..5: only push events at or above this priority
NTFY_MUTE = {t.strip() for t in _env("NTFY_MUTE", "").split(",") if t.strip()}   # event types never pushed
PUBLIC_URL = _env("PUBLIC_URL", "http://localhost:8000").rstrip("/")
PORT = int(_env("PORT", "8000"))
AUTOSAVE_SECONDS = int(_env("AUTOSAVE_SECONDS", "300"))
KEEP_AUTOSAVES = int(_env("KEEP_AUTOSAVES", "20"))
STUCK_RELOAD_SECONDS = int(_env("STUCK_RELOAD_SECONDS", "600"))
BATTLE_TIMEOUT_SECONDS = int(_env("BATTLE_TIMEOUT_SECONDS", "900"))
# Report a run with no achievement for this much game time and real time. 0 game minutes = off.
STALL_ALERT_GAME_MINUTES = int(_env("STALL_ALERT_GAME_MINUTES", "120"))
STALL_ALERT_REAL_MINUTES = int(_env("STALL_ALERT_REAL_MINUTES", "15"))
STALL_ALERT_REPEAT_HOURS = int(_env("STALL_ALERT_REPEAT_HOURS", "6"))
# Each stall keeps the moment it was noticed and the save from before it began. 0 = keep none.
KEEP_STALL_BUNDLES = int(_env("KEEP_STALL_BUNDLES", "5"))
# Record every press, tick and policy step in the adventure's states/trace folder, kept as long as the autosaves.
TRACE = _env("TRACE", "1") == "1"
STREAM_FPS = int(_env("STREAM_FPS", "15"))
FEED_TITLE = _env("FEED_TITLE", "pokesim")

HOST = _env("HOST", "127.0.0.1")
VIEWER_ONLY = _env("VIEWER_ONLY", "0") == "1"
LEGENDARY_RETURN_STEPS = int(_env("LEGENDARY_RETURN_STEPS", "1000000"))
EVENT_RETURN_STEPS = int(_env('EVENT_RETURN_STEPS', '100000'))
MEW_RETURN_STEPS = int(_env('MEW_RETURN_STEPS', '1000000'))
# Headless and CLI runs keep gifts off unless asked. A managed adventure installs its own choice,
# and the create route turns both on, so every worker sets these before it plays.
LEAGUE_REWARDS = _env('LEAGUE_REWARDS', '0') == '1'
MEW_EVENT = _env('MEW_EVENT', '0') == '1'
FOSSIL_PREFERENCE = _env('FOSSIL_PREFERENCE', 'auto')
DOJO_PREFERENCE = _env('DOJO_PREFERENCE', 'auto')
EVENT_RETENTION_DAYS = int(_env("EVENT_RETENTION_DAYS", "0"))
EVENT_ATTACHMENT_KEEP = int(_env("EVENT_ATTACHMENT_KEEP", "500"))
EVENT_MILESTONE_SAVE_KEEP = int(_env("EVENT_MILESTONE_SAVE_KEEP", "1000"))
EVENT_MILESTONE_SHOT_KEEP = int(_env("EVENT_MILESTONE_SHOT_KEEP", "1000"))


def validate():
    """Reject invalid configuration before starting the emulator."""
    ranges = {
        "SPEED": (SPEED, 0, 16),
        "PORT": (PORT, 1, 65535),
        "AUTOSAVE_SECONDS": (AUTOSAVE_SECONDS, 1, 86400),
        "KEEP_AUTOSAVES": (KEEP_AUTOSAVES, 1, 10000),
        "STUCK_RELOAD_SECONDS": (STUCK_RELOAD_SECONDS, 1, 604800),
        "BATTLE_TIMEOUT_SECONDS": (BATTLE_TIMEOUT_SECONDS, 1, 604800),
        "STALL_ALERT_GAME_MINUTES": (STALL_ALERT_GAME_MINUTES, 0, 100000),
        "STALL_ALERT_REAL_MINUTES": (STALL_ALERT_REAL_MINUTES, 0, 100000),
        "STALL_ALERT_REPEAT_HOURS": (STALL_ALERT_REPEAT_HOURS, 1, 8760),
        "KEEP_STALL_BUNDLES": (KEEP_STALL_BUNDLES, 0, 1000),
        "STREAM_FPS": (STREAM_FPS, 1, 60),
        "NTFY_MIN_PRIORITY": (NTFY_MIN_PRIORITY, 1, 5),
        "EVENT_RETENTION_DAYS": (EVENT_RETENTION_DAYS, 0, 36500),
        "EVENT_ATTACHMENT_KEEP": (EVENT_ATTACHMENT_KEEP, 0, 10000000),
        "EVENT_MILESTONE_SAVE_KEEP": (EVENT_MILESTONE_SAVE_KEEP, 0, 10000000),
        "EVENT_MILESTONE_SHOT_KEEP": (EVENT_MILESTONE_SHOT_KEEP, 0, 10000000),
        "EVENT_RETURN_STEPS": (EVENT_RETURN_STEPS, 0, 1000000000),
        "MEW_RETURN_STEPS": (MEW_RETURN_STEPS, 0, 1000000000),
        "LEGENDARY_RETURN_STEPS": (LEGENDARY_RETURN_STEPS, 0, 1000000000),
    }
    for name, (value, low, high) in ranges.items():
        if not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{name} must be between {low} and {high}")
    if SPEED and SPEED < 0.1:
        raise ValueError("SPEED must be 0 for unlimited, or between 0.1 and 16")
    if POLICY not in {"strategic", "smart_random", "guided_random"}:
        raise ValueError("POLICY must be strategic, smart_random, or guided_random")
    if STARTER not in {"random", "bulbasaur", "charmander", "squirtle"}:
        raise ValueError("STARTER must be random, bulbasaur, charmander, or squirtle")
    # Kept as checked, so a word written in lower case can be typed.
    for field in NICKNAME_FIELDS:
        try:
            globals()[field.upper()] = tuple(validate_words(field, globals()[field.upper()]))
        except ValueError as error:
            raise ValueError(f"{field.upper()}: {error}") from error
    for name in ("FAST_TEXT", "BATTLE_ANIMATIONS", "VIEWER_ONLY"):
        if _env(name, "0") not in {"0", "1"}:
            raise ValueError(f"{name} must be 0 or 1")
    for name, value in (("PUBLIC_URL", PUBLIC_URL), ("NTFY_URL", NTFY_URL)):
        if name == "NTFY_URL" and not value:
            continue
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
            raise ValueError(f"{name} must be an HTTP or HTTPS URL without credentials")
    if not ROM_PATH.is_file():
        raise ValueError(f"ROM_PATH must point to a readable ROM file: {ROM_PATH}")
    with ROM_PATH.open("rb") as rom:
        if not rom.read(1):
            raise ValueError("ROM_PATH points to an empty file")

TRADE_TOKEN = _env("TRADE_TOKEN", "")
REMOVED_TRADING = ('TRADING_URL', 'TRADING_INSTANCE', 'BROKER_INSTANCES', 'BROKER_GAME_URL', 'BROKER_TRADING_DIR',
                   'BROKER_PREMIUM_LEVEL')


def warn_removed_trading(log):
    """Say once at startup that settings of the removed pair trading are ignored. Names only, never values."""
    names = [name for name in REMOVED_TRADING if _env(name, '')]
    if names:
        log.warning('Automatic trading between separate PokeSim installations was removed, so these settings do nothing '
                    'and can be deleted: %s. Trading between adventures in one PokeSim library still works.',
                    ', '.join(names))
