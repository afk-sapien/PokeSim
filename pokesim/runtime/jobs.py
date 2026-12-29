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

    def tick(self, policy, snapshot):
        """Called after every decision."""
        if snapshot.in_battle or not snapshot.valid:
            return
        now, pick = policy.bot_job(snapshot), policy.bot_pick()
        picked = pick is not self.pick or now.job not in (None, self.now.job)
        self.now, self.pick = now, pick
        ranked = policy.bot_jobs(snapshot) if picked else None
        if ranked is not None:
            self.ranked = ranked

    def new_game(self):
        """The restart emptied the store's copy."""
        self.ranked, self.saved, self.now, self.pick = (), (), record.Now(), None

    def flush(self):
        if self.ranked != self.saved:
            self.store.set(record.KEY, [job.to_dict() for job in self.ranked])
            self.saved = self.ranked

    def view(self, policy, snapshot):
        """The story and the jobs in order, as the page shows them."""
        story = policy.bot_story(snapshot)
        if story is not None:
            return {'story': story, 'jobs': []}
        now, left = self.now, [job for job in self.ranked if not policy.bot_job_met(snapshot, job)]
        running = now.job
        if running is None and now.note:
            # The money goes to the next catch, whose balls or prize it pays for.
            running = next((job for job in left if job.kind in record.CATCHES), None)
        rows = [] if running is None else [{'id': running.id, 'kind': running.kind, 'title': running.title,
                                            'note': now.note, 'state': 'running'}]
        following = [job for job in left if running is None or job.subject != running.subject]
        rows += [{'id': job.id, 'kind': job.kind, 'title': job.title, 'note': None, 'state': 'next'}
                 for job in following[:record.SHOWN]]
        return {'story': None, 'jobs': rows}
