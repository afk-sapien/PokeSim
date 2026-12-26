"""Tells a child process that the app that started it is gone."""
import os
import sys
import threading
import time

# How long a worker may take to end by itself once its parent is gone. A native emulator can hang
# during startup or shutdown, and an orphan must still exit.
GRACE_SECONDS = 45
POLL_SECONDS = 0.25


def wait_until_closed(stream):
    """Return once the other end of the stdin pipe `stream` is closed.

    On Windows a read that waits on stdin holds the handle, and another thread that touches it waits
    too. The first import of numpy did, and never returned (#960). So there this looks at the pipe
    without reading, and reads only bytes that are already there. Bytes an earlier buffered read took
    from the pipe do not matter: only its closed end counts.
    """
    if sys.platform != 'win32':
        while stream.read(1):
            pass
        return
    import ctypes
    from ctypes import wintypes
    import msvcrt
    peek = ctypes.WinDLL('kernel32').PeekNamedPipe
    peek.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD, wintypes.LPDWORD,
                     wintypes.LPDWORD]
    peek.restype = wintypes.BOOL
    handle, waiting = msvcrt.get_osfhandle(stream.fileno()), wintypes.DWORD()
    while peek(handle, None, 0, None, ctypes.byref(waiting), None):
        if waiting.value:
            os.read(stream.fileno(), waiting.value)
        else:
            time.sleep(POLL_SECONDS)


def watch_parent(stream, gone, finished):
    """Set `gone` when the parent closes `stream`, and end the process if `finished` does not follow."""
    def watch():
        try:
            wait_until_closed(stream)
        finally:
            gone.set()
            if not finished.wait(GRACE_SECONDS):
                os._exit(2)
    threading.Thread(target=watch, name='parent-liveness', daemon=True).start()
