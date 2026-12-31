#!/usr/bin/env python3
"""Keep the 2 newest backups of a deployed app on its host and the 3 newest older ones on this machine.

``BACKUP_COPIES`` names the folder here that holds the copies, on a data drive. The folder must already hold
``collected.json``, the record of the files this tool collected. A folder without it is a drive that is not
mounted, so nothing is written there and nothing is deleted on the host. Start a new folder by making that file
empty by hand. The first copy writes the host and the app folder into the record, and the folder then takes the
backups of no other app.

``room`` exits 1 when that folder is not there or its drive lacks space for the host's backups it does not hold
yet, one more backup and MIN_FREE_GB (by default 10). tools/deploy_host.sh runs it before a deploy. With
``--before-fetch`` it also counts the copy tools/live_soak.py fetch makes next in LIVE_SOAK_ROOT and the same again
for what prepare unpacks from it, since both still lie there when the deploy checks the room again.

``keep`` runs after a deploy. It copies every backup the host has and this machine lacks, checks each copy's
sha256 against the host's, and records it. It then writes the copies out to the drive, reads their sha256 again
from there, and removes each host backup past the 2 newest whose copy here is equal, but only when the copy of
the newest one is equal too and passes gzip -t. The host reads its own file's sha256 again before it removes it,
under the deploy's lock, and refuses while a deploy runs or its untested copy of the folder is there. Last, it
removes the copies here that the host no longer has, past the 3 newest. It only removes files its record names,
with the sha256 the record gives, so a file placed by hand stays. A rewind-undo copy is no backup of the folder
and is left alone.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.live_soak import checksum, pull, soak_root  # noqa: E402

ON_HOST = 2
OLDER_HERE = 3
RECORD = 'collected.json'
# A line of HOST_STEP: the time and size of an archive, whether a json is beside it, and its name.
ROW = re.compile(r'(\d+) (\d+) ([01]) ([A-Za-z0-9][\w.-]*\.tar\.gz)', re.ASCII)
# Removes the archives named with their sha256, then lists what is left, the newest first. For room it only lists.
# The ls in look stands alone, so set -e ends the step when it fails and a folder that cannot be read never counts
# as one without backups.
HOST_STEP = r'''
set -eu
cd "$1"
mode=$2 keep=$3
shift 3
if [ "$mode" = keep ]; then
  exec 9<.
  flock -n 9 || { echo "host backups: a deploy is running on the host" >&2; exit 1; }
  for left in backups/*.copy; do
    if [ -e "$left" ]; then
      echo "host backups: $left is left by a deploy whose archive is not tested" >&2
      exit 1
    fi
  done
fi
look() { listed=$(ls -t backups/); }
archives() { echo "$listed" | grep '\.tar\.gz$' | grep -v '^rewind-undo-' || true; }
look
newest=$(archives | head -n "$keep")
while [ $# -gt 1 ]; do
  old=backups/$1
  if echo "$newest" | grep -qxF "$1" || [ "$(sha256sum "$old" | cut -d' ' -f1)" != "$2" ]; then
    echo "host backups: $old changed on the host, kept" >&2
  else
    rm -f "$old" "${old%.tar.gz}.json"
    echo "host backups: removed $old on the host, its copy here is equal" >&2
  fi
  shift 2
done
look
archives | while read -r name; do
  json=0
  if [ -f "backups/${name%.tar.gz}.json" ]; then json=1; fi
  echo "$(stat -c '%Y %s' "backups/$name") $json $name"
done
'''


@contextmanager
def copies_folder():
    """The folder of the copies, locked for one run. Holding it open also keeps its drive mounted."""
    folder = Path(os.environ.get('BACKUP_COPIES') or sys.exit('host backups: set BACKUP_COPIES to the folder of the copies'))
    try:
        held = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        sys.exit(f'host backups: {folder} cannot be opened ({error.strerror}), is its drive mounted?')
    try:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit(f'host backups: another run holds {folder}')
        if not (folder / RECORD).is_file():
            sys.exit(f'host backups: {folder} has no {RECORD}, is its drive mounted? '
                     f'For a new folder, make that file empty by hand')
        yield folder
    finally:
        os.close(held)


def read_record(folder, args):
    """Refuses the record of another app, since its copies would look gone from the host and be removed."""
    app = {'host': args.host, 'folder': args.folder}
    text = (folder / RECORD).read_text(encoding='utf-8')
    record = json.loads(text) if text.strip() else {**app, 'copies': {}}
    if {key: record.get(key) for key in app} != app:
        sys.exit(f'host backups: {folder} holds the copies of another host or app folder. '
                 f'Set BACKUP_COPIES to a folder of its own for this one')
    return record


def settle(path):
    """Write the file or folder out to the drive, and drop it from memory so that the next read comes from there."""
    held = os.open(path, os.O_RDONLY)
    try:
        os.fsync(held)
        os.posix_fadvise(held, 0, 0, os.POSIX_FADV_DONTNEED)
    finally:
        os.close(held)


def write_record(folder, record):
    partial = folder / f'.{RECORD}.partial'
    partial.write_text(json.dumps(record, indent=1) + '\n', encoding='utf-8')
    settle(partial)
    partial.replace(folder / RECORD)
    settle(folder)


def sidecar(path):
    return path.with_name(path.name.removesuffix('.tar.gz') + '.json')


def on_host(args, *doomed):
    """Remove the ``doomed`` (name, sha256) pairs on the host, then return its archives, the newest first."""
    words = [args.folder, args.command, str(ON_HOST), *(word for pair in doomed for word in pair)]
    done = subprocess.run(['ssh', '-o', 'BatchMode=yes', args.host, f'sh -s -- {shlex.join(words)}'], input=HOST_STEP,
                          stdout=subprocess.PIPE, text=True)
    if done.returncode:
        sys.exit("host backups: the host's backups could not be read, nothing more is removed")
    rows = []
    for line in done.stdout.splitlines():
        row = ROW.fullmatch(line)
        if not row:
            sys.exit(f'host backups: a backup on the host has a name this tool does not take: {line!r}')
        made, size, has_json, name = row.groups()
        rows.append({'name': name, 'made': int(made), 'size': int(size), 'json': has_json == '1'})
    return rows


def equal(folder, copies, name):
    """Whether this tool collected the copy and its bytes, read from the drive, still have the host's sha256."""
    path = folder / name
    if name not in copies or not path.is_file() or path.is_symlink():
        return False
    settle(path)
    return checksum(path) == copies[name]['sha256']


def drive(place):
    return os.stat(place).st_dev


def room(args):
    floor = int(os.environ.get('MIN_FREE_GB') or 10) * 2**30
    with copies_folder() as folder:
        copies, rows = read_record(folder, args)['copies'], on_host(args)
        missing = sum(row['size'] for row in rows if row['name'] not in copies or not (folder / row['name']).is_file())
        needs = [(folder, 'copies', missing + (rows[0]['size'] if rows else 0))]
        fetched = soak_root() / 'backups'
        if args.before_fetch and rows and not (fetched / rows[0]['name']).exists():
            place = next(path for path in (fetched, *fetched.absolute().parents) if path.exists())
            # The saves live_soak.py prepare unpacks from it take less than the archive.
            size = 2 * rows[0]['size']
            if drive(place) == drive(folder):
                needs = [(folder, 'copies', needs[0][2] + size)]
            else:
                needs.append((place, 'live soak', size))
        for place, what, size in needs:
            free, need = shutil.disk_usage(place).free, floor + size
            if free < need:
                sys.exit(f'host backups: the drive of the {what} has {free // 2**30} GB free, {need // 2**30} GB needed')
    return 0


def collect(args, folder, record, row):
    """Copy one host backup here. The record names it before the file gets its name, so a run cut off between the
    two leaves no file that the record does not know."""
    copy = folder / row['name']
    if row['name'] not in record['copies'] and (copy.exists() or sidecar(copy).exists()):
        print(f'host backups: {copy} was placed by hand, so the host keeps its own', file=sys.stderr)
        return
    if copy.exists():
        return
    names = [row['name'], *([sidecar(copy).name] if row['json'] else [])]
    sha256, partials = pull(args.host, f'{args.folder}/backups', names, folder)
    record['copies'][row['name']] = {'sha256': sha256, 'made': row['made']}
    write_record(folder, record)
    # The archive gets its name last, since a copy with that name counts as whole.
    for name in reversed(names):
        partials[name].replace(folder / name)
    print(f'host backups: copied {row["name"]}')


def keep(args):
    with copies_folder() as folder:
        record, rows = read_record(folder, args), on_host(args)
        copies = record['copies']
        for row in rows:
            collect(args, folder, record, row)
        if not rows or not equal(folder, copies, rows[0]['name']):
            sys.exit("host backups: the newest backup has no equal copy here, so nothing is removed")
        newest = folder / rows[0]['name']
        if subprocess.run(['gzip', '-t', str(newest)]).returncode:
            sys.exit(f'host backups: the newest backup, {newest.name}, does not pass gzip -t, so nothing is removed')
        doomed = []
        for row in rows[ON_HOST:]:
            if equal(folder, copies, row['name']):
                doomed.append((row['name'], copies[row['name']]['sha256']))
            else:
                print(f'host backups: {row["name"]} has no equal copy here, the host keeps it', file=sys.stderr)
        # equal() already wrote the archives out. Their sidecars, the record and the folder must reach the drive
        # too before the host removes anything.
        for name in (newest.name, *(name for name, _ in doomed)):
            if sidecar(folder / name).exists():
                settle(sidecar(folder / name))
        settle(folder / RECORD)
        settle(folder)
        there = {row['name'] for row in on_host(args, *doomed)}
        gone = {row['name'] for row in rows} - {name for name, _ in doomed} - there
        if gone:
            sys.exit(f'host backups: the host no longer lists {", ".join(sorted(gone))}, so no copy here is removed')
        older = sorted((name for name in copies if name not in there), key=lambda name: copies[name]['made'], reverse=True)
        whole = 0
        for name in older:
            if equal(folder, copies, name):
                whole += 1
                if whole <= OLDER_HERE:
                    continue
                (folder / name).unlink()
                sidecar(folder / name).unlink(missing_ok=True)
                print(f'host backups: removed the copy {name}')
            elif (folder / name).exists():
                print(f'host backups: {folder / name} is not the file collected, kept', file=sys.stderr)
            del copies[name]
            write_record(folder, record)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    for action, text in ((room, 'exit 0 when the folder of the copies is there with space for the next backup'),
                         (keep, "copy the host's backups here, then remove the older ones on both sides")):
        command = commands.add_parser(action.__name__, help=text)
        command.add_argument('host')
        command.add_argument('folder', type=lambda text: text.rstrip('/'), help="the app's folder on the host")
        command.set_defaults(action=action)
        if action is room:
            command.add_argument('--before-fetch', action='store_true',
                                 help='count the copy tools/live_soak.py fetch makes next too')
    args = parser.parse_args(argv)
    try:
        return args.action(args)
    except subprocess.CalledProcessError as error:
        sys.exit(f'host backups: {error.cmd[0]} failed with exit {error.returncode}, nothing more is removed')


if __name__ == '__main__':
    raise SystemExit(main())
