#!/usr/bin/env python3
"""Keep the 2 newest backups of a deployed app on its host and the 3 newest older ones on this machine.

``BACKUP_COPIES`` names the folder here that holds the copies, on a data drive. The folder must already hold
``collected.json``, the record of the files this tool collected. A folder without it is a drive that is not
mounted, so nothing is written there and nothing is deleted on the host. Start a new folder by making that file
empty by hand.

``room`` exits 1 when that folder is not there or its drive lacks space for the host's backups it does not hold
yet, one more backup and MIN_FREE_GB (by default 10). tools/deploy_host.sh runs it before a deploy.

``keep`` runs after a deploy whose new archive passed its test. It copies every backup the host has and this
machine lacks, checks each copy's sha256 against the host's, and records it. It then reads the sha256 of the
copies again and removes each host backup past the 2 newest whose copy here is equal, but only when the copy of
the newest one is equal too. The host reads its own file's sha256 again before it removes it, under the deploy's
lock, and refuses while a deploy runs or its untested copy of the folder is there. Last, it removes the copies
here that the host no longer has, past the 3 newest. It only removes files its record names, with the sha256 the
record gives, so a file placed by hand stays. A rewind-undo copy is no backup of the folder and is left alone.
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
from tools.live_soak import checksum, pull  # noqa: E402

ON_HOST = 2
OLDER_HERE = 3
RECORD = 'collected.json'
# A line of HOST_STEP: the time and size of an archive, whether a json is beside it, and its name.
ROW = re.compile(r'(\d+) (\d+) ([01]) ([A-Za-z0-9][\w.-]*\.tar\.gz)', re.ASCII)
# Removes the archives named with their sha256, then lists what is left, the newest first. For room it only lists,
# since the deploy itself says best why it cannot start.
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
archives() { ls -t backups/*.tar.gz 2>/dev/null | grep -v '^backups/rewind-undo-' || true; }
newest=$(archives | head -n "$keep")
while [ $# -gt 1 ]; do
  old=backups/$1
  if echo "$newest" | grep -qxF "$old" || [ "$(sha256sum "$old" | cut -d' ' -f1)" != "$2" ]; then
    echo "host backups: $old changed on the host, kept" >&2
  else
    rm -f "$old" "${old%.tar.gz}.json"
    echo "host backups: removed $old on the host, its copy here is equal" >&2
  fi
  shift 2
done
archives | while read -r path; do
  json=0
  if [ -f "${path%.tar.gz}.json" ]; then json=1; fi
  echo "$(stat -c '%Y %s' "$path") $json ${path#backups/}"
done
'''


@contextmanager
def copies_folder():
    """The folder of the copies, locked for one run. The open folder also keeps its drive mounted meanwhile."""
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


def read_record(folder):
    text = (folder / RECORD).read_text(encoding='utf-8')
    return json.loads(text) if text.strip() else {}


def write_record(folder, record):
    partial = folder / f'.{RECORD}.partial'
    partial.write_text(json.dumps(record, indent=1) + '\n', encoding='utf-8')
    partial.replace(folder / RECORD)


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


def equal(folder, record, name):
    """Whether this tool collected the copy and its bytes, read now, still have the sha256 the host's had."""
    path = folder / name
    return name in record and path.is_file() and not path.is_symlink() and checksum(path) == record[name]['sha256']


def room(args):
    floor = int(os.environ.get('MIN_FREE_GB') or 10) * 2**30
    with copies_folder() as folder:
        record, rows = read_record(folder), on_host(args)
        missing = sum(row['size'] for row in rows if row['name'] not in record or not (folder / row['name']).is_file())
        need = floor + missing + (rows[0]['size'] if rows else 0)
        free = shutil.disk_usage(folder).free
        if free < need:
            sys.exit(f"host backups: the drive of the copies has {free // 2**30} GB free, {need // 2**30} GB needed")
    return 0


def collect(args, folder, record, row):
    """Copy one host backup here, checked against the host's sha256. The record names it before it gets its name,
    so a run cut off between the two leaves no file here that the record does not know."""
    copy = folder / row['name']
    if row['name'] not in record and (copy.exists() or sidecar(copy).exists()):
        print(f'host backups: {copy} was placed by hand, so the host keeps its own', file=sys.stderr)
        return
    if copy.exists():
        return
    names = [row['name'], *([sidecar(copy).name] if row['json'] else [])]
    sha256, partials = pull(args.host, f'{args.folder}/backups', names, folder)
    record[row['name']] = {'sha256': sha256, 'made': row['made']}
    write_record(folder, record)
    # The archive gets its name last, since a copy with that name counts as whole.
    for name in reversed(names):
        partials[name].replace(folder / name)
    print(f'host backups: copied {row["name"]}')


def keep(args):
    with copies_folder() as folder:
        record, rows = read_record(folder), on_host(args)
        for row in rows:
            collect(args, folder, record, row)
        if not rows or not equal(folder, record, rows[0]['name']):
            sys.exit("host backups: the newest backup has no equal copy here, so nothing is removed")
        doomed = []
        for row in rows[ON_HOST:]:
            if equal(folder, record, row['name']):
                doomed.append((row['name'], record[row['name']]['sha256']))
            else:
                print(f'host backups: {row["name"]} has no equal copy here, the host keeps it', file=sys.stderr)
        there = {row['name'] for row in on_host(args, *doomed)}
        older = sorted((name for name in record if name not in there), key=lambda name: record[name]['made'], reverse=True)
        whole = 0
        for name in older:
            if equal(folder, record, name):
                whole += 1
                if whole <= OLDER_HERE:
                    continue
                (folder / name).unlink()
                sidecar(folder / name).unlink(missing_ok=True)
                print(f'host backups: removed the copy {name}')
            elif (folder / name).exists():
                print(f'host backups: {folder / name} is not the file collected, kept', file=sys.stderr)
            del record[name]
            write_record(folder, record)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    for action, text in ((room, 'exit 0 when the folder of the copies is there with space for the next backup'),
                         (keep, "copy the host's backups here, then remove the older ones on both sides")):
        command = commands.add_parser(action.__name__, help=text)
        command.add_argument('host')
        command.add_argument('folder', help="the app's folder on the host")
        command.set_defaults(action=action)
    args = parser.parse_args(argv)
    try:
        return args.action(args)
    except subprocess.CalledProcessError as error:
        sys.exit(f'host backups: {error.cmd[0]} failed with exit {error.returncode}, nothing more is removed')


if __name__ == '__main__':
    raise SystemExit(main())
