import time

MAX_CONSECUTIVE_ERRORS = 10


def loop_failed(emulator, log):
    """Log the current exception and return whether the run must stop.

    fatal_error means a committed reward or purchase could not be recovered, so only a restart is safe.
    """
    log.exception('emulator loop error')
    if getattr(emulator, 'fatal_error', None):
        return True
    emulator.consecutive_errors += 1
    if emulator.consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
        emulator.fatal_error = f'Emulator stopped after {MAX_CONSECUTIVE_ERRORS} consecutive errors. See server logs.'
        return True
    time.sleep(1)
    return False
