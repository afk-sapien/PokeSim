"""Bounded retries and plain-language messages for the pinned reference downloads."""
from http.client import IncompleteRead
import ssl
import time
from urllib.error import HTTPError, URLError

ATTEMPTS = 4
BACKOFF = (2, 5, 15)
NETWORK_ERRORS = (URLError, TimeoutError, ConnectionError, IncompleteRead)


class DataDownloadError(RuntimeError):
    transient = True


def retry(read, report=lambda message: None, sleep=None):
    """An HTTPError is a URLError too, but below 500 it is the server's answer. Of those only 429 passes with time."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return read()
        except NETWORK_ERRORS as error:
            if attempt == ATTEMPTS or isinstance(error, HTTPError) and error.code < 500 and error.code != 429:
                raise
        report(f'Could not reach the download server. Trying again (retry {attempt} of {ATTEMPTS - 1})')
        (sleep or time.sleep)(BACKOFF[min(attempt, len(BACKOFF)) - 1])


def check_whole(response):
    """read(size) returns a transfer cut short as if it ended there. Only read() with no size raises."""
    missing = getattr(response, 'length', None)
    if missing:
        raise IncompleteRead(b'', missing)


def retrying(read, label, report=lambda message: None, sleep=None):
    try:
        return retry(read, report, sleep)
    except NETWORK_ERRORS as error:
        if isinstance(error, HTTPError):
            reason = f'the download server answered {error.code}'
        else:
            reason = 'secure connection failed' if isinstance(getattr(error, 'reason', None), ssl.SSLError) else 'no network'
        raise DataDownloadError(f"Couldn't download the {label} game data ({reason}). Retry.") from None
