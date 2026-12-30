"""The bot's own jobs, as the queue lists them (docs/design/goal-queue.md section 7).

A job is a long goal with a Pokémon in it, a marathon or a turn at exploring. What the bot does on the way, such as
buying, healing or a League run for money, is no job. ``policies/jobs.py`` and ``gen2/jobs.py`` read them from each
game's own plan.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

KEY = 'bot-jobs-v1'
# The most jobs listed after the one that runs, and the most kept, since some are met before their turn.
SHOWN, KEPT = 3, 12

CATCH, BETTER, SHINY, TRAIN, EVOLVE, BREED, MARATHON, EXPLORE, SAFARI, STORY = (
    'catch', 'better', 'shiny', 'train', 'evolve', 'breed', 'marathon', 'explore', 'safari', 'story')
CATCHES = frozenset({CATCH, BETTER, SHINY})
CHAMPION = 'Become Champion'
# What a person can do to the bot's own turns (rotation.Rotation.steer).
SKIP, LEAD = 'skip-turn', 'lead-turns'
STEERS = frozenset({SKIP, LEAD})
GONE = 'That job is no longer in the list'
NEXT = 'It is next already'
FIXED = 'This cannot be skipped'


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
    # The name of its turn (rotation.Work), or None for a job that takes none.
    turn: str | None = None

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
    """What the bot does: its ``job`` or None, with a ``note`` on how far a story entry is or that the League pays for
    the job. A run whose job is not known has the note alone."""
    job: Job | None = None
    note: str | None = None


EARNING = 'Earning money for it'


# What a catch of a species already owned is for.
TRADE, PARTNER, ITEM = 'for a trade', 'to evolve or breed', 'for the item it holds'


def catch(name, species, owned, purpose=None):
    """``purpose`` says what another copy is for. Without it the copy is one handed over again, such as a gift."""
    if not owned:
        return Job(CATCH, f'Catch {name}', species, entry=True)
    return Job(CATCH, f'Catch {article(name)} {purpose}' if purpose else f'Get another {name}', species)


def breed(name, species, owned):
    return Job(BREED, f'Breed {article(name)}', species, entry=not owned)


def article(name):
    return f'{"an" if name[0] in "AEIOU" else "a"} {name}'


def better(name, species):
    return Job(BETTER, f'Get a better {name}', species)


def shiny(name, species):
    return Job(SHINY, f'Hunt a shiny {name}', species)


def train(name, species, level, key):
    return Job(TRAIN, f'Train {name} to level {level}', species, level, key)


def evolve(name, into, species, owned):
    return Job(EVOLVE, f'Evolve {name} into {into}', species, entry=not owned)


def marathon():
    return Job(MARATHON, 'Run the marathon')


def explore():
    """A turn at places never seen, trainers never beaten and ripe berries."""
    return Job(EXPLORE, 'Explore')


def safari():
    return Job(SAFARI, 'Visit the Safari Zone')


class Teller:
    """What a policy tells the queue about its own work. ``job_rules`` is the jobs module of its generation."""
    job_rules = None

    def bot_story(self, snapshot):
        return self.job_rules.story(self, snapshot)

    def bot_job(self, snapshot):
        return self.job_rules.now(self, snapshot)

    def bot_job_met(self, snapshot, job):
        return self.job_rules.met(snapshot, job)

    def steer(self, change):
        """Apply a person's edit of the bot's own turns."""
        self.rotation_of().steer(change)
        if self.jobs is not None:
            self.jobs.steer(change)


def distinct(jobs):
    """``jobs`` in order, with one for each subject. A species found in many places is one job."""
    found = {}
    for job in jobs:
        if job is not None:
            found.setdefault(job.subject, job)
    return tuple(found.values())[:KEPT]
