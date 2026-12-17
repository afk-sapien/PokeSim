#!/bin/sh
# Deploy the image a passing tools/image_trial.py run played, or build an older commit for a rollback,
# to the managed app on a Docker host over SSH.
# Usage: DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh <full commit sha>
#        DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh --rollback-to <full commit sha>
#        DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh --behind-main <full commit sha>
#   DEPLOY_DIR    app folder on the host with compose.yaml and .env, required
#   VERSION       image version, by default the version in pyproject.toml at that commit
#   MIN_FREE_GB   free space the host and this machine must keep, by default 10
#   CHECK_CORE    pokecore version the image must hold, optional
#   CHECK_FILE and CHECK_TEXT   a file in the pokesim package that must contain the text, optional
#   WAL_SAFE_FROM the oldest commit whose image copies a WAL store with its -wal, by default b555ea75
# The commit must contain the deployed commit, read from the running image's revision label, so a
# deploy never drops work the app already runs. Only --rollback-to deploys a commit outside that line.
# Its data schema, the PRAGMA user_version of app.sqlite, must not be older than the live data's,
# even for a rollback, because an older app refuses newer data. The image carries it as a label.
# When app.sqlite or any adventure store is in WAL mode, the commit must contain WAL_SAFE_FROM, even for
# a rollback, because an older image may copy a store without its -wal and lose its newest rows.
# It lists the main commits the commit lacks, and refuses when one of them is over a day old, so a fix
# on main cannot sit outside production. --behind-main deploys it anyway. A rollback skips this check.
# The commit must have green `ci gate` and `install gate` checks on GitHub, and a passing smoke from
# tools/live_soak.py in LIVE_SOAK_REPORTS/smoke, by default reports/smoke in the soak root, for it or for
# a commit with the same git tree. A deploy that is not a rollback also needs a passing image trial under
# a day old, from tools/image_trial.py run, for the image the tag names now, and ships that image without
# building it again. The host's compose.yaml must be the one the trial ran. A rollback builds its image
# here and needs no trial. The script stops the app, takes a cold backup of the folder, tests it with
# gzip -t, starts the new image with up --wait and runs the smoke check. If any step from the stop on
# fails, it puts .env back and starts the old image again, and the log says when that start failed too.
# When the new image has started by then, the folder comes back from the backup first, since the new
# image may have moved the data to a schema the old one refuses.
# Beside each backup, a json file names the image that wrote its data, the one running before the
# deploy, since only that image or a newer one can open it.
# It keeps the 5 newest .tar.gz archives of any kind in backups, the json files beside them and every
# rewind-undo copy, keeps the images that wrote the pre-* backups among them and the running one, and
# removes every other pokesim, pokesim-local and
# ghcr.io/afk-sapien/pokesim tag. Other images are never touched. A backup from before the json files
# keeps the image it is named after and the one the backup before it is named after.
# The host step holds a flock on DEPLOY_DIR, so a second deploy is refused while one runs. Under it, a
# deploy is refused when the host no longer runs the commit its schema and ancestry checks read, and
# the stores' journal modes are read for the WAL_SAFE_FROM check.
# While it runs, DEPLOY_DIR/deploy.lock names the commit, so the alert watch stays quiet. Each deploy
# appends one line to DEPLOY_DIR/deploy.log.
# After a healthy deploy, tools/image_trial.py clean removes the smoke and image trial work folders the
# commit's reports name on this machine, when the folder's commit file names that report's commit, and keeps
# the reports, the cold backup and the smoke's inputs. A rollback removes none.
set -eu
ROLLBACK=
BEHIND_MAIN=
while :; do
  case ${1:-} in
    --rollback-to) ROLLBACK=1; shift ;;
    --behind-main) BEHIND_MAIN=1; shift ;;
    *) break ;;
  esac
done
SHA=${1:?usage: DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh [--rollback-to] [--behind-main] <full commit sha>}
HOST=${DEPLOY_HOST:?set DEPLOY_HOST to the SSH alias of the Docker host}
DIR=${DEPLOY_DIR:?set DEPLOY_DIR to the app folder on the host}
MIN_FREE_GB=${MIN_FREE_GB:-10}
WAL_SAFE_FROM=${WAL_SAFE_FROM:-b555ea75c143c78f348f7948c0350101986d67bf}
REPO=afk-sapien/PokeSim
ROOT=$(git rev-parse --show-toplevel)

case $SHA in
  *[!0-9a-f]* | '') echo "deploy: $SHA is not a full commit sha" >&2; exit 2 ;;
esac
[ ${#SHA} -eq 40 ] || { echo "deploy: $SHA is not a full commit sha" >&2; exit 2; }
SHORT=$(echo "$SHA" | cut -c1-7)
git -C "$ROOT" fetch -q origin
git -C "$ROOT" cat-file -e "$SHA^{commit}"
VERSION=${VERSION:-$(git -C "$ROOT" show "$SHA:pyproject.toml" | sed -n 's/^version = "\(.*\)"/\1/p' | head -1)}
TAG=pokesim:$VERSION-local-$SHORT
SCHEMA=$(git -C "$ROOT" show "$SHA:pokesim/app/registry.py" | sed -n 's/^SCHEMA = \([0-9]*\)$/\1/p' | head -1)
[ -n "$SCHEMA" ] || { echo "deploy: no SCHEMA in pokesim/app/registry.py at $SHORT" >&2; exit 1; }

# The image the host is set to run, the commit in its revision label, and the schema of the live data.
# compose run reads the data through the app's own mounts, so this works while the app is stopped too.
live=$(ssh -o BatchMode=yes "$HOST" sh -s -- "$DIR" <<'LIVE'
set -eu
cd "$1"
image=$(sed -n 's/^POKESIM_IMAGE=//p' .env)
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image"
docker compose run --rm -T --no-deps --entrypoint python pokesim -c "
import sqlite3
from pathlib import Path
path = Path('/data/app.sqlite')
db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) if path.exists() else None
print(db.execute('PRAGMA user_version').fetchone()[0] if db else 0)" </dev/null
LIVE
) || { echo "deploy: could not read the running image and data schema on $HOST, refusing" >&2; exit 1; }
DEPLOYED=$(echo "$live" | sed -n 1p)
LIVE_SCHEMA=$(echo "$live" | sed -n 2p)
case $LIVE_SCHEMA in
  '' | *[!0-9]*) echo "deploy: could not read the live data schema on $HOST ($LIVE_SCHEMA), refusing" >&2; exit 1 ;;
esac
if [ "$SCHEMA" -lt "$LIVE_SCHEMA" ]; then
  echo "deploy: $SHORT has data schema $SCHEMA, older than the live data's $LIVE_SCHEMA, refusing" >&2
  exit 1
fi
# The host step refuses a commit without WAL_SAFE_FROM while any store is in WAL, under its lock.
LACKS_WAL_SAFE=
if ! git -C "$ROOT" merge-base --is-ancestor "$WAL_SAFE_FROM" "$SHA" 2>/dev/null; then
  LACKS_WAL_SAFE=$(echo "$WAL_SAFE_FROM" | cut -c1-7)
fi
if [ -z "$ROLLBACK" ]; then
  if ! git -C "$ROOT" cat-file -e "$DEPLOYED^{commit}" 2>/dev/null; then
    echo "deploy: the running image names commit '$DEPLOYED', which this clone does not have, refusing" >&2
    echo "deploy: fetch it, or pass --rollback-to to deploy $SHORT anyway" >&2
    exit 1
  fi
  if ! git -C "$ROOT" merge-base --is-ancestor "$DEPLOYED" "$SHA"; then
    echo "deploy: $SHORT does not contain the deployed commit $(echo "$DEPLOYED" | cut -c1-7), refusing" >&2
    echo "deploy: pass --rollback-to to deploy it anyway" >&2
    exit 1
  fi

  # Main commits the candidate lacks. One merged over a day ago blocks the deploy.
  behind=$(git -C "$ROOT" log --no-merges --format='%ct %h %s' origin/main "^$SHA")
  if [ -n "$behind" ]; then
    echo "deploy: $SHORT lacks $(echo "$behind" | wc -l | tr -d ' ') commits from main:" >&2
    echo "$behind" | cut -d' ' -f2- | sed 's/^/deploy:   /' >&2
    oldest=$(echo "$behind" | cut -d' ' -f1 | sort -n | head -1)
    if [ $(( $(date +%s) - oldest )) -gt 86400 ] && [ -z "$BEHIND_MAIN" ]; then
      echo "deploy: one of them is over a day old, so merge main in first, refusing" >&2
      echo "deploy: pass --behind-main to deploy $SHORT anyway" >&2
      exit 1
    fi
  fi
fi

# Only a commit whose own gate checks passed is deployed.
for gate in 'ci gate' 'install gate'; do
  result=$(gh api "repos/$REPO/commits/$SHA/check-runs?check_name=$(echo "$gate" | sed 's/ /%20/g')" \
    --jq '[.check_runs[] | select(.status == "completed") | .conclusion] | if index("success") then "success" else (first // "missing") end')
  if [ "$result" != success ]; then
    echo "deploy: $SHORT has no green '$gate' check ($result), refusing" >&2
    exit 1
  fi
done

# Only a commit that booted, played, saved and reloaded a copy of every live adventure is deployed,
# a rollback too. tools/live_soak.py smoke writes the report, here or in LIVE_SOAK_REPORTS. The check
# also prints the advisory behaviour comparison from tools/live_soak.py run, which never blocks.
if ! python3 "$(dirname "$0")/live_soak.py" check "$SHA"; then
  echo "deploy: $SHORT has no passing live soak smoke, run tools/live_soak.py smoke --candidate $SHA, refusing" >&2
  exit 1
fi

# Only the image a trial ran for 30 minutes as a container on a copy of the live data is deployed. The
# check prints the sha256 of the compose.yaml the trial ran, which the host must still have.
COMPOSE_SHA=
if [ -z "$ROLLBACK" ]; then
  if ! COMPOSE_SHA=$(python3 "$(dirname "$0")/image_trial.py" check "$SHA" "$TAG"); then
    echo "deploy: $SHORT has no passing image trial of $TAG, run tools/image_trial.py run --candidate $SHA, refusing" >&2
    exit 1
  fi
fi

free_gb() { df -Pk "$1" | awk 'NR == 2 { print int($4 / 1048576) }'; }
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
if [ "$(free_gb "$WORK")" -lt "$MIN_FREE_GB" ]; then
  echo "deploy: this machine has under $MIN_FREE_GB GB free, refusing" >&2
  exit 1
fi

if [ -n "$ROLLBACK" ]; then
  git -C "$ROOT" archive "$SHA" | tar x -C "$WORK"
  docker build -q --build-arg VERSION="$VERSION" --build-arg REVISION="$SHA" --build-arg SCHEMA="$SCHEMA" -t "$TAG" "$WORK"
fi
docker run --rm --entrypoint python -e CHECK_CORE="${CHECK_CORE:-}" -e CHECK_FILE="${CHECK_FILE:-}" \
  -e CHECK_TEXT="${CHECK_TEXT:-}" -e REVISION="$SHA" "$TAG" -c "
import importlib.metadata as m, importlib.util as u, os
from pathlib import Path
if os.environ['CHECK_CORE']:
    assert m.version('pokecore') == os.environ['CHECK_CORE'], m.version('pokecore')
if os.environ['CHECK_FILE']:
    package = Path(u.find_spec('pokesim').submodule_search_locations[0])
    assert os.environ['CHECK_TEXT'] in (package.parent / os.environ['CHECK_FILE']).read_text(encoding='utf-8'), 'change missing from image'
print('image ok, pokesim', m.version('pokesim'), 'pokecore', m.version('pokecore'))"

# The host step holds the lock from the first check to the last prune.
docker save "$TAG" | nice -n 10 gzip -1 | ssh -o BatchMode=yes "$HOST" 'gunzip | docker load' >/dev/null
ssh -o BatchMode=yes "$HOST" sh -s -- "$DIR" "$SHA" "$TAG" "$MIN_FREE_GB" "$DEPLOYED" "$COMPOSE_SHA" \
  "$LACKS_WAL_SAFE" <<'REMOTE'
set -eu
DIR=$1 SHA=$2 TAG=$3 MIN_FREE_GB=$4 DEPLOYED=${5:-} COMPOSE_SHA=${6:-} LACKS_WAL_SAFE=${7:-}
SHORT=$(echo "$SHA" | cut -c1-7)
cd "$DIR"
TS=$(date -u +%Y%m%dT%H%M%SZ)
log() { echo "$TS $SHA $TAG $1" >> deploy.log; echo "deploy: $1"; }
# A flock on the folder lets in one deploy at a time and lasts until it exits, however long it runs.
# deploy.lock names its commit for the alert watch.
exec 9<.
if ! flock -n 9; then
  echo "deploy: another deploy is running in $DIR: $(cat deploy.lock)" >&2
  exit 1
fi
echo "$SHA $TS" > deploy.lock
trap 'rm -f "$DIR/deploy.lock"' EXIT
# The schema and ancestry checks ran before the lock against the commit the host ran then. Another
# deploy may have changed that commit and the data schema with it since, so the host must still run it.
OLD=$(sed -n 's/^POKESIM_IMAGE=//p' .env)
WRITER=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$OLD" || true)
if [ "$WRITER" != "$DEPLOYED" ]; then
  log "refused: the host runs $WRITER now, not the $DEPLOYED the checks read, so deploy again"
  exit 1
fi
if [ -n "$COMPOSE_SHA" ] && [ "$(sha256sum compose.yaml | cut -d' ' -f1)" != "$COMPOSE_SHA" ]; then
  log "refused: compose.yaml is not the file the image trial ran"
  exit 1
fi
# Each store switches to WAL at its own open, so every one is read, here where no deploy can change them.
# Bytes 18 and 19 of the header are 2 in WAL mode. A store that is there but cannot be read refuses, because
# its header says nothing about WAL.
if [ -n "$LACKS_WAL_SAFE" ]; then
  if ! wal=$(docker run --rm -v "$DIR":/w:ro -w /w alpine sh -c '
      for f in app/app.sqlite app/adventures/*/pokesim.sqlite; do
        [ -e "$f" ] || continue
        header=$(od -An -tu1 -N20 "$f") || exit 1
        [ "$(echo $header | cut -d" " -f19-20)" = "2 2" ] && echo "$f"
      done; true'); then
    log "refused: could not read the stores' journal modes"
    exit 1
  fi
  if [ -n "$wal" ]; then
    log "refused: $SHORT does not contain $LACKS_WAL_SAFE, the oldest commit whose copies keep the -wal, and stores in WAL mode on the host: $(echo "$wal" | wc -l | tr -d ' ')"
    exit 1
  fi
fi

# A backup needs room for itself beside the newest archive of any kind, and the host keeps its floor after
# that. A rewind-undo copy holds one adventure, not the folder, so it says nothing about a backup's size.
newest=$(ls -t backups/*.tar.gz 2>/dev/null | grep -v '^backups/rewind-undo-' | head -1)
need_kb=$((MIN_FREE_GB * 1048576))
[ -n "$newest" ] && need_kb=$((need_kb + $(du -k "$newest" | cut -f1) * 2))
free_kb=$(df -Pk . | awk 'NR == 2 { print $4 }')
if [ "$free_kb" -lt "$need_kb" ]; then
  log "refused: $((free_kb / 1048576)) GB free, $((need_kb / 1048576)) GB needed"
  exit 1
fi

BACKUP=backups/pre-local-$SHORT-$TS.tar.gz
cp .env ".env.bak-$TS-pre-local-$SHORT"

# From the stop on, a failed step puts .env back and starts the old image again, so a failed deploy
# never leaves the app stopped without saying so. Once the new image has started, it may have moved the
# data to a schema the old image refuses, so a failure from then on names the backup as the second
# argument, and the folder comes back from it before the old image starts. A rollback journal or -wal
# the new image left would be played back into the restored database, so those and the -shm go first and
# the backup brings back its own.
restore() {
  cp ".env.bak-$TS-pre-local-$SHORT" .env
  if [ -n "${2:-}" ] && ! { docker compose stop -t 120 \
      && docker run --rm -v "$DIR":/w -w /w alpine find app \( -name '*.sqlite-journal' -o -name '*.sqlite-wal' \
        -o -name '*.sqlite-shm' \) -delete \
      && docker run --rm -v "$DIR":/w -w /w alpine tar xzf "$2"; }; then
    log "failed: $1, and the folder could not be put back from $2, so $OLD was not started"
    exit 1
  fi
  if docker compose up -d --wait; then
    log "failed: $1, $OLD runs again"
  else
    log "failed: $1, and $OLD did not come back up, the app is down"
  fi
  exit 1
}
docker compose stop -t 120 || restore "the app did not stop"
# The archive takes only what restore puts back. Failed deploys' folders, backups and releases stay out of it.
docker run --rm -v "$DIR":/w -w /w alpine tar czf "$BACKUP" --exclude=./app/backups ./app ./compose.yaml ./.env \
  || restore "backup $BACKUP was not written"
gzip -t "$BACKUP" || restore "backup $BACKUP does not pass gzip -t"
printf '{\n  "archive": "%s",\n  "writer_image": "%s",\n  "writer_revision": "%s",\n  "image": "%s",\n  "revision": "%s"\n}\n' \
  "${BACKUP#backups/}" "$OLD" "$WRITER" "$TAG" "$SHA" > "${BACKUP%.tar.gz}.json" \
  || restore "the json beside backup $BACKUP was not written"
sed -i "s|^POKESIM_IMAGE=.*|POKESIM_IMAGE=$TAG|" .env || restore "$TAG could not be set in .env"
docker compose up -d --wait || restore "the new image did not become healthy, backup $BACKUP" "$BACKUP"
docker exec "$(docker compose ps -q pokesim)" pokesim smoke --data-dir /data \
  || restore "the smoke check failed, backup $BACKUP" "$BACKUP"
log "deployed, backup $BACKUP"

# Keep the 5 newest archives of every kind, the json files beside them, every rewind-undo copy and the images
# that wrote the pre-* backups.
ls -t backups/*.tar.gz | grep -v '^backups/rewind-undo-' | tail -n +6 | while read -r old; do
  rm -f "$old" "${old%.tar.gz}.json"
done
# Under set -e, a loop whose last command fails would stop the script after a good deploy, so no loop
# here ends on an and-list.
writers=$(for backup in backups/pre-*.tar.gz; do
  if [ -f "${backup%.tar.gz}.json" ]; then
    sed -n 's/^ *"writer_image": "\(.*\)",$/\1/p' "${backup%.tar.gz}.json"
  fi
done)
# A backup with no json was written by the commit the backup before it brought in.
keep=$(previous=; ls -tr backups/pre-*.tar.gz | while read -r backup; do
  short=$(echo "$backup" | sed -n 's/.*pre-[a-z]*-\([0-9a-f]\{7\}\)-.*/\1/p')
  [ -f "${backup%.tar.gz}.json" ] || printf '%s\n%s\n' "$short" "$previous"
  previous=$short
done)
running=$(docker inspect --format '{{.Config.Image}}' "$(docker compose ps -q pokesim)")
docker images --format '{{.Repository}}:{{.Tag}}' | while read -r image; do
  case ${image%%:*} in
    pokesim | pokesim-local | ghcr.io/afk-sapien/pokesim) ;;
    *) continue ;;
  esac
  [ "$image" = "$running" ] && continue
  echo "$writers" | grep -qxF "$image" && continue
  short=$(echo "${image##*:}" | sed -n 's/.*-\([0-9a-f]\{7\}\)$/\1/p')
  [ -n "$short" ] && echo "$keep" | grep -qx "$short" && continue
  if docker rmi "$image" >/dev/null; then
    echo "deploy: removed $image"
  fi
done
df -h . | tail -1
REMOTE

# The new image is healthy on the host, so the smoke's and the image trial's copies of every adventure go. The
# cold backup, the smoke's inputs and the reports stay. A rollback removes none: it runs no smoke or trial of
# its own, and the older commit's reports can name a path a later run has reused.
if [ -z "$ROLLBACK" ]; then
  python3 "$(dirname "$0")/image_trial.py" clean "$SHA" "$TAG" \
    || echo "deploy: a smoke or image trial work folder stays, see above" >&2
fi
