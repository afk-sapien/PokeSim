"""Finds a reader that changes a value ``Store.read`` shares."""
# By name, so a test that counts the store's own parses does not count these.
from json import loads


class SharedReads:
    """Wraps ``Store.read`` and names the keys whose shared value no longer matches its stored text."""

    def __init__(self, read):
        self.plain, self.stores, self.changed = read, [], []

    def read(self, store, key, *args, **kwargs):
        if not any(known is store for known in self.stores):
            self.stores.append(store)
        # The read may replace the value it kept, and with it the only sign of a change made before.
        self._check(store, key)
        return self.plain(store, key, *args, **kwargs)

    def _check(self, store, key):
        text, value = store._parsed.get(key, ('null', None))
        if value != loads(text):
            self.changed.append(key)

    def edited(self):
        for store in self.stores:
            for key in store._parsed:
                self._check(store, key)
        return sorted(set(self.changed))
