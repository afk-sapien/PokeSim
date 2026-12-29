"""A policy that answers ``request_options`` as the bot's contract says, for tests of the pages and their API."""
from pokesim.planning import jobs
from pokesim.runtime.jobs import Jobs
from pokesim.runtime.requests import Requests
from pokesim.strategy_data import SPECIES
from pokesim.trade import preferences

NAMES = {row['dex']: row['name'].title() for row in SPECIES.values()}
HOUR = 60 * 3600
SHINY_OFF = 'Fair wild DVs is off, so no wild Pokémon here can be shiny'
STONES = [{'into': 134, 'name': 'Vaporeon', 'item': 32, 'item_name': 'Water Stone', 'why': None, 'frames': 6 * 3600},
          {'into': 135, 'name': 'Jolteon', 'item': 33, 'item_name': 'Thunder Stone', 'why': None, 'frames': None},
          {'into': 136, 'name': 'Flareon', 'item': 22, 'item_name': 'Fire Stone', 'why': 'No shop sells a Fire Stone here',
           'frames': None}]


def place(key, label, hours=0.5, why=None, blocked=None):
    base = hours * HOUR
    return {'key': key, 'label': label, 'why': why, 'blocked': blocked or {},
            'frames': {'any': base, 'shiny': base * 80, 'dvs2': base * 2, 'dvs3': base * 9, 'dvs4': None}}


def hunt_options(**fields):
    return {'offered': True, 'why': None, 'name': 'Pikachu',
            'places': [place('grass:51', 'Viridian Forest, grass'), place('grass:83', 'Power Plant, grass', 1.5),
                       place('super_rod:5', 'Vermilion City, Super Rod', 3, why='Needs a Super Rod')],
            'success': {'shiny': None, 'dvs2': None, 'dvs3': None, 'dvs4': None}, **fields}


def train_options(level=34, **fields):
    levels = list(range(level // 10 * 10 + 10, 101, 10))
    return {'offered': bool(levels), 'why': None, 'name': 'Eevee', 'level': level, 'levels': levels, 'evolves': True,
            'frames': {str(to): (to - level) * 0.2 * HOUR for to in levels}, **fields}


def evolve_options(**fields):
    return {'offered': True, 'why': None, 'name': 'Eevee', 'trade': [], 'choices': [dict(row) for row in STONES], **fields}


class FakePolicy:
    """``answers`` holds the options by kind. A test changes them, or puts a function of the target there."""

    def __init__(self, store=None):
        self.requests = Requests(store)
        self.answers = {'hunt': lambda target: hunt_options(name=NAMES.get(target['species'], 'Pikachu')),
'train': train_options(), 'evolve': evolve_options()}
        self.asked, self.steered = [], []
        self.story, self.now, self.ranked, self.done = None, jobs.Now(), (), set()
        self.jobs = Jobs(store) if store else None

    def bot_story(self, snapshot):
        return self.story

    def bot_job(self, snapshot):
        return self.now

    def bot_jobs(self, snapshot):
        return self.ranked

    def bot_pick(self):
        return self.ranked

    def bot_job_met(self, snapshot, job):
        return job.subject in self.done

    def steer(self, change):
        self.steered.append(change)
        self.jobs.steer(change)

    def request_options(self, snapshot, kind, target):
        self.asked.append((kind, target))
        answer = self.answers[kind]
        return answer(target) if callable(answer) else answer


def hunt(ident, label='Hunt a shiny Pikachu', species=25, success='shiny', hours=24, **fields):
    return {'id': ident, 'kind': 'hunt', 'label': label, 'hours': hours,
            'target': {'species': species, 'success': success, 'rating': None, 'place': None, 'method': 'wild'}, **fields}


def train(ident, mon, label='Train Eevee to level 50 without evolving', level=50, evolve=False, hours=12, **fields):
    return {'id': ident, 'kind': 'train', 'label': label, 'hours': hours,
            'target': {'key': preferences.tagged(preferences.identity(mon)), 'level': level, 'evolve': evolve}, **fields}


def fill(requests, *rows):
    for row in rows:
        requests.edit({'op': 'add', 'request': row})
    return requests
