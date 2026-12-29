"""The bot's own jobs of a live game, which the Queue page lists after the requests."""
from __future__ import annotations

from ..planning import jobs as record

# A ranking asks the whole plan, so two are at least ten game minutes apart.
APART = 10 * 3600


class Jobs:
    """Keeps the last ranking of the bot's jobs with the game. The plan cannot be ranked inside the League, the
    Battle Tower or a battle, so the last one stands until it can."""

    def __init__(self, store):
        self.store = store
        saved = store.get(record.KEY)
        self.ranked = tuple(map(record.Job.from_dict, saved or ()))
        self.now = record.Now()
        # Whether a ranking is due, and the clock of the last try.
        self.due, self.tried = True, None

    def tick(self, policy, snapshot, clock):
        """Called after every decision."""
        if snapshot.in_battle or not snapshot.valid:
            return
        now = policy.bot_job(snapshot)
        if now.job is not None and (self.now.job is None or now.job.subject != self.now.job.subject):
            self.due = True
        self.now = now
        if self.due and (self.tried is None or not 0 <= clock - self.tried < APART):
            self.tried = clock
            ranked = policy.bot_jobs(snapshot)
            if ranked is not None:
                self.due = False
                self._take(ranked)

    def new_game(self):
        """The restart emptied the store's copy."""
        self.ranked, self.now, self.due, self.tried = (), record.Now(), True, None

    def _take(self, ranked):
        if ranked != self.ranked:
            self.ranked = ranked
            self.store.set(record.KEY, [job.to_dict() for job in ranked])

    def view(self, policy, snapshot):
        """The story, the jobs in order and why none of them runs, as the page shows them."""
        story = policy.bot_story(snapshot)
        if story is not None:
            return {'story': story, 'jobs': [], 'why': None}
        now = self.now
        running = now.job
        rows = [] if running is None else [{'id': running.id, 'kind': running.kind, 'title': running.title,
                                            'note': now.note, 'state': 'running'}]
        following = [job for job in self.ranked if (running is None or job.subject != running.subject)
                     and not policy.bot_job_met(snapshot, job)]
        rows += [{'id': job.id, 'kind': job.kind, 'title': job.title, 'note': None, 'state': 'next'}
                 for job in following[:record.SHOWN]]
        return {'story': None, 'jobs': rows, 'why': now.why if following and running is None else None}
