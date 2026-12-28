"""File durability and process locks on desktop and server platforms."""
import errno
import os
import time

# On Windows uvicorn would pick the proactor loop, which raises while it closes a connection the browser
# dropped and then never tells the server that it closed.
SERVER_LOOP = 'asyncio:SelectorEventLoop'


def replace_file(source, destination, attempts=10, delay=0.02):
    for attempt in range(attempts):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            # Windows refuses to replace a file a reader still has open. Readers close within milliseconds.
            if os.name != 'nt' or attempt == attempts - 1:
                raise
            time.sleep(delay * (attempt + 1))


def sync_directory(path):
    # Python has no directory fsync on Windows, so a rename there can be lost in a crash.
    if os.name == 'nt':
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def lock_file(stream):
    """Take a nonblocking exclusive lock, held until the stream is closed."""
    if os.name == 'nt':
        import msvcrt
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b'\0')
            stream.flush()
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise BlockingIOError('This adventure is already open') from error
            raise
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
