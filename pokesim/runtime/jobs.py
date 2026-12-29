"""The bot's own jobs of a live game, which the Queue page lists after the requests."""
from __future__ import annotations

from ..planning import jobs as record


class Jobs:
    """Keeps the ranking the bot made its last pick from. It stands until the next pick, and each save of the game
    writes it."""

    def __init__(self, store):
        self.store = store
        self.ranked = self.saved = tuple(map(record.Job.from_dict, store.get(record.KEY) or ()))
        self.now, self.pick = record.Now(), None
        # The turn a person skipped while it ran, until the bot leaves it.
        self.leaving = None

    def tick(self, policy, snapshot):
        """Called after every decision."""
        if snapshot.in_battle or not snapshot.valid:
            return
        now, pick = policy.bot_job(snapshot), policy.bot_pick()
        picked = pick is not self.pick or now.job not in (None, self.now.job)
        self.now, self.pick = now, pick
        ranked = policy.bot_jobs(snapshot) if picked else None
        if ranked is not None:
            self.ranked, self.leaving = ranked, None

    def new_game(self):
        """The restart emptied the store's copy."""
        self.ranked, self.saved, self.now, self.pick, self.leaving = (), (), record.Now(), None, None

    def flush(self):
        if self.ranked != self.saved:
            self.store.set(record.KEY, [job.to_dict() for job in self.ranked])
            self.saved = self.ranked

    def _listed(self, policy, snapshot):
        """(the job that runs or None, the ones after it) as the page shows them."""
        now, left = self.now, [job for job in self.ranked if not policy.bot_job_met(snapshot, job)]
        running = now.job
        if running is None and now.note:
            # The money goes to the next catch, whose balls or prize it pays for.
            running = next((job for job in left if job.kind in record.CATCHES), None)
        following = [job for job in left if running is None or job.subject != running.subject]
        return running, following[:record.SHOWN]

    def view(self, policy, snapshot):
        """The story and the jobs in order, as the page shows them. ``skip`` and ``up`` say what a person can do."""
        story = policy.bot_story(snapshot)
        if story is not None:
            return {'story': story, 'jobs': []}
        running, following = self._listed(policy, snapshot)
        rows = []
        if running is not None:
            leaving = running.turn is not None and running.turn == self.leaving
            rows.append({'id': running.id, 'kind': running.kind, 'title': running.title, 'note': self.now.note,
                         'state': 'leaving' if leaving else 'running', 'skip': self._skips(running), 'up': False})
        rows += [{'id': job.id, 'kind': job.kind, 'title': job.title, 'note': None, 'state': 'next',
                  'skip': job.turn is not None, 'up': place > 0 and job.turn is not None}
                 for place, job in enumerate(following)]
        return {'story': None, 'jobs': rows}

    def _skips(self, running):
        """A League run that earns money for the job is not a turn, so there is nothing to leave."""
        return running.turn not in (None, self.leaving) and not self.now.note

    def change(self, policy, snapshot, op, wanted):
        """What ``policy.steer`` takes for a person's ``op``, skip or up, on the row with id ``wanted``. A ValueError
        says why not."""
        running, following = (None, []) if policy.bot_story(snapshot) else self._listed(policy, snapshot)
        if op == 'skip' and running is not None and running.id == wanted:
            if not self._skips(running):
                raise ValueError(record.FIXED)
            return {'op': record.SKIP, 'turn': running.turn}
        place = next((place for place, job in enumerate(following) if job.id == wanted), None)
        if place is None:
            raise ValueError(record.GONE)
        job = following[place]
        if job.turn is None:
            raise ValueError(record.FIXED)
        if op == 'skip':
            return {'op': record.SKIP, 'turn': job.turn}
        if place == 0:
            raise ValueError(record.NEXT)
        ahead = [*following[:place - 1], job, following[place - 1]]
        return {'op': record.LEAD, 'turns': [other.turn for other in ahead if other.turn]}

    def steer(self, change):
        """Show a person's edit until the bot ranks its jobs again."""
        if change['op'] == record.LEAD:
            turns = change['turns']
            self.ranked = tuple(sorted(self.ranked, key=lambda job: turns.index(job.turn) if job.turn in turns else len(turns)))
            return
        turn = change['turn']
        self.ranked = tuple(sorted(self.ranked, key=lambda job: job.turn == turn))
        if self.now.job is not None and self.now.job.turn == turn:
            self.leaving = turn
