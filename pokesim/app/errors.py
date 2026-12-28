"""The errors a request can cause.

NotFound answers 404, Conflict 409 and Refused 409. Code that catches KeyError, ValueError or
RuntimeError catches them too. A plain builtin that reaches the manager's handlers is a bug and
answers 500. Checks from outside the app that refuse a request's values are wrapped in validation.py.
"""


class NotFound(KeyError):
    """The adventure, account, offer or other record a request names does not exist."""

    def __str__(self):
        # A KeyError quotes its message.
        return str(self.args[0]) if self.args else ''


class Conflict(ValueError):
    """The request is not valid, or the record's current state does not allow it."""


class Damaged(Conflict):
    """An uploaded file is not what it should be, or is broken. Answers 400."""


class Refused(RuntimeError):
    """PokeSim cannot do this now, for example while it shuts down or while a worker is stopped."""


class CapReached(Exception):
    """A start would put more adventures running than a cap allows."""


class NotReady(Refused):
    """A worker did not report ready before its start timed out. A slow host can cause this alone."""
