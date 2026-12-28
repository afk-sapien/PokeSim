"""Where each story step happens, read from gen1.json and gen2.json beside this file.

Rows are in play order. A key may hold several rows, and code asks for the first one that is not done.

- x, y and the way to face, or the object to walk up to.
- "done_when": what the game holds once the step is done.
- "yellow": {"y": 0} overrides fields for one game. "games" limits a row. Red stands for Red and Blue.
- "{starter}" and "{fossil}" are filled with the run's choice.
- "at" and "off": for a step the game marks with nothing, the maps the player must or must not be on.
  Only the replay's span trace reads them, and they must match the policy's own place checks.
- "points": the spots a moving target can stand at, in the game's own order (Ilex Forest's Farfetch'd).
- "then": where a scene puts the player once the step is done.
- "places": tiles and objects off the story chain.
"""
import json
from functools import lru_cache
from importlib import resources

GAMES = frozenset({'red', 'yellow', 'gold', 'silver', 'crystal'})


@lru_cache(maxsize=None)
def manifest(generation):
    text = resources.files(__name__).joinpath(f'gen{generation}.json').read_text(encoding='utf-8')
    return json.loads(text)


def merged(entries, game):
    found = []
    for entry in entries:
        if game in entry.get('games', (game,)):
            shared = {key: value for key, value in entry.items() if key not in GAMES and key != 'games'}
            found.append({**shared, **entry.get(game, {})})
    return tuple(found)


@lru_cache(maxsize=None)
def steps(generation, game):
    return merged(manifest(generation)['steps'], game)


@lru_cache(maxsize=None)
def place(generation, game, key):
    found = [entry for entry in merged(manifest(generation).get('places', ()), game) if entry['key'] == key]
    if len(found) != 1:
        raise KeyError(f'{key} has {len(found)} places in {game}')
    return found[0]


def start(generation):
    """{map, x, y} of a new game."""
    return manifest(generation)['start']


def rows(generation, game, key):
    found = tuple(row for row in steps(generation, game) if row['key'] == key)
    if not found:
        raise KeyError(f'No story row named {key} in {game}')
    return found


def row(generation, game, key):
    found = rows(generation, game, key)
    if len(found) != 1:
        raise KeyError(f'{key} has {len(found)} story rows in {game}, so name the row to use')
    return found[0]


def fill(text, **choices):
    return text.format(**choices) if '{' in text else text
