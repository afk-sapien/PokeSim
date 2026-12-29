"""The bot's own jobs, as the queue lists them (docs/design/goal-queue.md section 7).

A job is a long goal with a Pokémon in it, or a marathon. What the bot does on the way, such as buying, healing or
a League run for money, is no job. ``policies/jobs.py`` and ``gen2/jobs.py`` read them from each game's own plan.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

KEY = 'bot-jobs-v1'
# The most jobs listed after the one that runs, and the most kept, since some are met before their turn.
SHOWN, KEPT = 3, 12

CATCH, BETTER, SHINY, TRAIN, EVOLVE, MARATHON, STORY = 'catch', 'better', 'shiny', 'train', 'evolve', 'marathon', 'story'
CHAMPION = 'Become Champion'
AFTER_LEAGUE = 'Starts after this League run'


@dataclass(frozen=True)
class Job:
    kind: str
    title: str
    # The Pokédex number it is about.
    species: int | None = None
    # A training's level and the key of the Pokémon it raises.
    level: int | None = None
    key: str | None = None
    # Whether it is done once the species is owned.
    entry: bool = False

    @property
    def subject(self):
        return self.kind, self.key or self.species

    @property
    def id(self):
        """Names the row on the page. The key stays out of it, since it tells a Pokémon's DVs."""
        return f'{self.kind}-{self.species or 0}-{self.level or 0}'

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        return cls(**data)


@dataclass(frozen=True)
class Now:
    """What the bot does: its ``job`` or None, the work that serves it as a ``note``, and ``why`` no job runs."""
    job: Job | None = None
    note: str | None = None
    why: str | None = None


def catch(name, species, owned):
    return Job(CATCH, f'Catch another {name}' if owned else f'Catch {name}', species, entry=not owned)


def better(name, species):
    return Job(BETTER, f'Get a better {name}', species)


def train(name, species, level, key):
    return Job(TRAIN, f'Train {name} to level {level}', species, level, key)


def evolve(name, into, species, owned):
    return Job(EVOLVE, f'Evolve {name} into {into}', species, entry=not owned)


def marathon():
    return Job(MARATHON, 'Run the marathon')


def after(goal):
    return f'Starts after this: {goal}'


def distinct(jobs):
    """``jobs`` in order, with one for each subject. A species found in many places is one job."""
    found = {}
    for job in jobs:
        if job is not None:
            found.setdefault(job.subject, job)
    return tuple(found.values())[:KEPT]
