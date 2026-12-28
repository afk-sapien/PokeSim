#!/bin/sh
# Deploy the image a passing tools/image_trial.py run played, or build an older commit for a rollback,
# to the managed app on a Docker host over SSH.
# Usage: DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh <full commit sha>
#        DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh --rollback-to <full commit sha>
#        DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh --behind-main <full commit sha>
#        DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh --before-release <full commit sha>
#        DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh --check-space
#   --check-space only says whether the host and this machine have room for a deploy and its backup, with the
#   calculation the deploy itself runs before it stops the app, plus the backup tools/live_soak.py fetch copies
#   to LIVE_SOAK_ROOT here. Run it before that fetch, the smoke and the image trial.
#   DEPLOY_DIR    app folder on the host with compose.yaml and .env, required
#   BACKUP_COPIES folder here for the host's backups, on a mounted data drive (tools/host_backups.py), one for
#                 each app. A deploy is refused without it or without room there. A rollback goes on.
#   VERSION       image tag version, by default the version in pyproject.toml at that commit; the release
#                 checks always read that commit's own version
#   MIN_FREE_GB   free space the host and this machine must keep, by default 10
#   CHECK_CORE    pokecore version the image must hold, optional
#   CHECK_FILE and CHECK_TEXT   a file in the pokesim package that must contain the text, optional
#   WAL_SAFE_FROM the oldest commit whose image copies a WAL store with its -wal, by default b555ea75
# A deploy is refused unless the commit
# - contains the deployed commit, so no work the app already runs is dropped (--rollback-to skips this)
# - has a data schema (PRAGMA user_version of app.sqlite) no older than the live data's, which an older app refuses
# - contains WAL_SAFE_FROM when any store is in WAL mode, or its image may lose a store's newest rows
# - lacks no main commit over a day old (--behind-main and a rollback skip this)
# - passes `tools/release.py check-gates` and has a passing smoke from tools/live_soak.py
# - has a passing image trial under a day old, on the compose.yaml the host has (a rollback needs none)
# --before-release drops only the check that a release version's GitHub release is published.
# Each deploy appends one line to DEPLOY_DIR/deploy.log. After a failed step the old image starts again.
# docs/operations.md has the rest.
set -eu
ROLLBACK=
BEHIND_MAIN=
BEFORE_RELEASE=
CHECK_SPACE=
while :; do
  case ${1:-} in
    --check-space) CHECK_SPACE=1; shift ;;
    --rollback-to) ROLLBACK=1; shift ;;
    --behind-main) BEHIND_MAIN=1; shift ;;
    --before-release) BEFORE_RELEASE=1; shift ;;
    *) break ;;
  esac
done
HOST=${DEPLOY_HOST:?set DEPLOY_HOST to the SSH alias of the Docker host}
DIR=${DEPLOY_DIR:?set DEPLOY_DIR to the app folder on the host}
[ -n "$ROLLBACK" ] || : "${BACKUP_COPIES:?set BACKUP_COPIES to the folder here that keeps the older backups}"
export BACKUP_COPIES="${BACKUP_COPIES:-}"
export MIN_FREE_GB="${MIN_FREE_GB:-10}"
WAL_SAFE_FROM=${WAL_SAFE_FROM:-b555ea75c143c78f348f7948c0350101986d67bf}
REPO=afk-sapien/PokeSim
ROOT=$(git rev-parse --show-toplevel)
# ssh hands the host's shell its arguments joined by spaces, so an empty one would vanish and the ones after
# it would move. Every value a host step takes goes to it single-quoted.
quote() { for arg; do printf "'%s' " "$(printf '%s' "$arg" | sed "s/'/'\\\\''/g")"; done; }

# rsync copies as root in a container. The host may have no internet, so its image is built here and sent.
RSYNC=pokesim-deploy-rsync:1
build_helper() {
  docker image inspect "$RSYNC" >/dev/null 2>&1 || printf 'FROM alpine\nRUN apk add --no-cache rsync\n' \
    | docker build -q -t "$RSYNC" - >/dev/null || { echo "deploy: the $RSYNC image could not be built" >&2; exit 1; }
}
send_images() { docker save "$@" | nice -n 10 gzip -1 | ssh -o BatchMode=yes "$HOST" 'gunzip | docker load' >/dev/null; }
# Runs on the host in the app folder and prints why a deploy has no room there, or nothing. $1 is what the
# deploy still has to send, in GB.
space_code() { cat <<'SPACE'; }
space_refusal() {
  # A deploy that did not finish left its copy of the folder, which may be the only backup from before it.
  left=$(ls -d backups/*.copy 2>/dev/null | head -1)
  if [ -n "$left" ]; then
    echo "$left is left by a deploy that did not finish. Read that deploy's line in deploy.log and docs/operations.md, then remove it: docker run --rm -v \"$DIR\":/w $RSYNC rm -rf /w/$left"
    return
  fi
  # A backup needs room for itself beside the newest archive, plus the copy it is made from, which is the app
  # folder without app/backups. A rewind-undo copy holds one adventure, so it does not show a backup's size.
  newest=$(ls -t backups/*.tar.gz 2>/dev/null | grep -v '^backups/rewind-undo-' | head -1)
  need_kb=$(((MIN_FREE_GB + $1) * 1048576))
  if [ -n "$newest" ]; then need_kb=$((need_kb + $(du -k "$newest" | cut -f1) * 2)); fi
  copy_kb=$(docker run --rm -v "$DIR":/w:ro -w /w "$RSYNC" sh -c 'du -sk app; du -sk app/backups 2>/dev/null' \
    | awk '$2 == "app" { a = $1 } $2 == "app/backups" { b = $1 } END { if (a != "") print a - b }')
  if [ -z "$copy_kb" ]; then echo "the size of app/ could not be read"; return; fi
  need_kb=$((need_kb + copy_kb))
  free_kb=$(df -Pk . | awk 'NR == 2 { print $4 }')
  if [ "$free_kb" -lt "$need_kb" ]; then
    echo "$((free_kb / 1048576)) GB free, $((need_kb / 1048576)) GB needed"
  fi
}
SPACE

if [ -n "$CHECK_SPACE" ]; then
  python3 "$(dirname "$0")/host_backups.py" room --before-fetch "$HOST" "$DIR" || { echo "deploy: no room for the backups here, refusing" >&2; exit 1; }
  build_helper
  send_images "$RSYNC"
  { space_code; cat <<'CHECK'; } | ssh -o BatchMode=yes "$HOST" "sh -s -- $(quote "$DIR" "$MIN_FREE_GB" "$RSYNC")"
set -eu
DIR=$1 MIN_FREE_GB=$2 RSYNC=$3
cd "$DIR"
# The new image takes about 1 GB.
refusal=$(space_refusal 1)
if [ -n "$refusal" ]; then
  echo "deploy: refused: $refusal"
  exit 1
fi
echo "deploy: the host has room for a deploy"
CHECK
  exit
fi

SHA=${1:?usage: DEPLOY_HOST=<ssh alias> sh tools/deploy_host.sh [--rollback-to] [--behind-main] [--before-release] <full commit sha>}
case $SHA in
  *[!0-9a-f]* | '') echo "deploy: $SHA is not a full commit sha" >&2; exit 2 ;;
esac
[ ${#SHA} -eq 40 ] || { echo "deploy: $SHA is not a full commit sha" >&2; exit 2; }
SHORT=$(echo "$SHA" | cut -c1-7)
git -C "$ROOT" fetch -q origin
git -C "$ROOT" cat-file -e "$SHA^{commit}"
# The commit's own version decides the release gates. VERSION, when set, only names the image.
RELEASE=$(git -C "$ROOT" show "$SHA:pyproject.toml" | sed -n 's/^version = "\(.*\)"/\1/p' | head -1)
VERSION=${VERSION:-$RELEASE}
TAG=pokesim:$VERSION-local-$SHORT
# public: the version's tag on GitHub names this commit. waiting: that tag does not exist yet. ordinary:
# the tag names another commit, or a dev version. An annotated tag lists its commit last, under ^{}.
KIND=ordinary
case $RELEASE in
  *dev*) ;;
  *) released=$(git -C "$ROOT" ls-remote origin "refs/tags/v$RELEASE" "refs/tags/v$RELEASE^{}" 2>/dev/null) \
       || { echo "deploy: could not read the tag v$RELEASE from GitHub, refusing" >&2; exit 1; }
     case $(echo "$released" | tail -1 | cut -f1) in
       '') KIND=waiting ;;
       "$SHA") KIND=public ;;
     esac ;;
esac
# What deploy.log says after "deployed".
RELEASE_NOTE=
if [ -n "$BEFORE_RELEASE" ]; then
  case $RELEASE in
    *dev*) echo "deploy: --before-release is for a release version, and $RELEASE has no release to wait for" >&2
           exit 2 ;;
  esac
  [ "$KIND" = waiting ] || { echo "deploy: --before-release is refused, v$RELEASE is already public" >&2; exit 2; }
  RELEASE_NOTE=" UNRELEASED, before the v$RELEASE GitHub release (--before-release)"
fi
SCHEMA=$(git -C "$ROOT" show "$SHA:pokesim/app/registry.py" | sed -n 's/^SCHEMA = \([0-9]*\)$/\1/p' | head -1)
[ -n "$SCHEMA" ] || { echo "deploy: no SCHEMA in pokesim/app/registry.py at $SHORT" >&2; exit 1; }

# compose run reads the data through the app's own mounts, so this works while the app is stopped too.
live=$(ssh -o BatchMode=yes "$HOST" "sh -s -- $(quote "$DIR")" <<'LIVE'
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

# A public or waiting one also needs a run with the Apple Silicon jobs, which a push leaves out. An ordinary one
# ships only the Linux image, so a macOS or Windows job still going is awaited only at the end of this script.
ORDINARY=
[ "$KIND" != ordinary ] || ORDINARY=--ordinary-deploy
set --
if [ -z "$BEFORE_RELEASE" ]; then
  [ "$KIND" = ordinary ] || set -- --release "v$RELEASE"
else
  echo "deploy: UNRELEASED: $SHORT deploys $RELEASE before its GitHub release v$RELEASE (--before-release);" \
    "every other gate still holds" >&2
fi
if ! python3 "$(dirname "$0")/release.py" check-gates --repo "$REPO" --sha "$SHA" $ORDINARY "$@"; then
  echo "deploy: $SHORT did not pass the release gate, refusing" >&2
  exit 1
fi

# A rollback needs the smoke too: the commit booted, played, saved and reloaded a copy of every live adventure.
# The check also prints the behaviour comparison from tools/live_soak.py run, which never blocks.
if ! python3 "$(dirname "$0")/live_soak.py" check "$SHA"; then
  echo "deploy: $SHORT has no passing live soak smoke, run tools/live_soak.py smoke --candidate $SHA, refusing" >&2
  exit 1
fi

# $1 is set when the gate above got --release. The check prints the sha256 of the compose.yaml the trial ran.
COMPOSE_SHA=
if [ -z "$ROLLBACK" ]; then
  if ! COMPOSE_SHA=$(python3 "$(dirname "$0")/image_trial.py" check ${1:+--public} "$SHA" "$TAG"); then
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
# A rollback goes on without the copies' drive. Then nothing is removed on the host after it.
if ! python3 "$(dirname "$0")/host_backups.py" room "$HOST" "$DIR"; then
  [ -n "$ROLLBACK" ] || { echo "deploy: no room for the backups here, refusing" >&2; exit 1; }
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

build_helper
send_images "$TAG" "$RSYNC"
ARGS=$(quote "$DIR" "$SHA" "$TAG" "$MIN_FREE_GB" "$DEPLOYED" "$COMPOSE_SHA" "$LACKS_WAL_SAFE" "$RSYNC" "$RELEASE_NOTE")
{ space_code; cat <<'REMOTE'; } | ssh -o BatchMode=yes "$HOST" "sh -s -- $ARGS"
set -eu
DIR=$1 SHA=$2 TAG=$3 MIN_FREE_GB=$4 DEPLOYED=$5 COMPOSE_SHA=$6 LACKS_WAL_SAFE=$7 RSYNC=$8 RELEASE_NOTE=$9
SHORT=$(echo "$SHA" | cut -c1-7)
cd "$DIR"
TS=$(date -u +%Y%m%dT%H%M%SZ)
log() { echo "$TS $SHA $TAG $1" >> deploy.log; echo "deploy: $1"; }
# The flock lets in one deploy at a time. deploy.lock names its commit for the alert watch.
# tools/host_backups.py keep takes the same flock without that file while it removes older backups.
exec 9<.
if ! flock -n 9; then
  if [ -e deploy.lock ]; then
    echo "deploy: another deploy is running in $DIR: $(cat deploy.lock)" >&2
    exit 1
  fi
  echo "deploy: older backups are being removed in $DIR, waiting up to 10 minutes" >&2
  flock -w 600 9 || { echo "deploy: still removing older backups after 10 minutes, refusing" >&2; exit 1; }
fi
echo "$SHA $TS" > deploy.lock
trap 'rm -f "$DIR/deploy.lock"' EXIT
# The schema and ancestry checks ran before the lock, and another deploy may have changed the commit since.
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
# Each store switches to WAL at its own open, so every one is read. Bytes 18 and 19 of the header are 2 in
# WAL mode. A store that cannot be read refuses.
if [ -n "$LACKS_WAL_SAFE" ]; then
  if ! wal=$(docker run --rm -v "$DIR":/w:ro -w /w "$RSYNC" sh -c '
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

# The image is already here.
refusal=$(space_refusal 0)
if [ -n "$refusal" ]; then
  log "refused: $refusal"
  exit 1
fi

# With a pages folder the app serves pages/<its commit>, which tools/push_static.sh changes. The new image's
# own pages move in after the stop. On a redeploy of the same commit its old folder, with the copy --undo
# needs, waits in pages/<commit>.old, and a failed deploy puts it back.
if [ -d pages ]; then
  rm -rf "pages/$SHA.new"
  if ! { mkdir -p "pages/$SHA.new/static" \
      && docker run --rm --entrypoint tar "$TAG" -C /usr/share/pokesim/source/pokesim/web/static -cf - . \
        > "pages/$SHA.new/static.tar" \
      && tar -xmf "pages/$SHA.new/static.tar" -C "pages/$SHA.new/static" && rm "pages/$SHA.new/static.tar" \
      && [ -f "pages/$SHA.new/static/library.html" ] && echo "$SHA" > "pages/$SHA.new/commit" \
      && chmod -R u+rwX,go+rX "pages/$SHA.new"; }; then
    rm -rf "pages/$SHA.new"
    log "refused: the pages of $TAG could not be read, so the app was not stopped"
    exit 1
  fi
fi

BACKUP=backups/pre-local-$SHORT-$TS.tar.gz
COPY=backups/pre-local-$SHORT-$TS.copy
cp .env ".env.bak-$TS-pre-local-$SHORT"
drop_copy() { docker run --rm -v "$DIR":/w -w /w "$RSYNC" rm -rf "$COPY"; }
# Puts .env back and starts the old image again after a failed step. Before the new image starts, the copy
# is worth nothing and the disk may be full, so it is removed first. Once the new image has started, it may
# have moved the data to a schema the old one refuses, so $2 names the copy and app/ comes back from it.
# --delete takes the journals, -wal and -shm files the new image left, which SQLite would play back into the
# restored databases. The copy has no app/backups, users' own backups, so the restore must exclude it.
restore() {
  cp ".env.bak-$TS-pre-local-$SHORT" .env
  [ -n "${2:-}" ] || drop_copy || kept=", and $COPY could not be removed"
  [ ! -d "pages/$SHA.old" ] || { rm -rf "pages/$SHA" && mv "pages/$SHA.old" "pages/$SHA"; } \
    || kept="${kept:-}, and pages/$SHA.old could not be put back"
  if [ -n "${2:-}" ] && ! { docker compose stop -t 120 \
      && docker run --rm -v "$DIR":/w -w /w "$RSYNC" sh -c 'rsync -a --delete --modify-window=-1 --exclude=/backups \
        "$1/app/" app/ && rsync -a --ignore-times --include="*/" --include="*.sqlite" --include="*.sqlite-*" \
        --exclude="*" "$1/app/" app/' sh "$2"; }; then
    log "failed: $1, and the folder could not be put back from $2, so $OLD was not started"
    exit 1
  fi
  if docker compose up -d --wait; then
    log "failed: $1, $OLD runs again${kept:-}"
  else
    log "failed: $1, and $OLD did not come back up, the app is down${kept:-}"
  fi
  exit 1
}
# All but the databases is copied while the games play. nice inside a container ranks it only against its own
# processes, so the CPU weight is set on the container. rsync exits 24 when a file goes while it is read, which
# the stopped pass settles.
rc=0
docker run --rm --cpu-shares 128 -v "$DIR":/w -w /w "$RSYNC" ionice -c 3 rsync -a --modify-window=-1 \
  --exclude=/app/backups --exclude="*.sqlite" --exclude="*.sqlite-*" app compose.yaml .env "$COPY/" || rc=$?
if [ "$rc" -ne 0 ] && [ "$rc" -ne 24 ]; then
  drop_copy || kept=", and $COPY could not be removed"
  log "refused: the copy before the stop failed (rsync exit $rc), so the app was not stopped${kept:-}"
  exit 1
fi
docker compose stop -t 120 || restore "the app did not stop"
# The stop's last write can keep a database's size and mtime, so the copy above left every one out and this
# pass copies each whole.
docker run --rm -v "$DIR":/w -w /w "$RSYNC" rsync -a --delete --modify-window=-1 --exclude=/app/backups \
  app compose.yaml .env "$COPY/" || restore "the copy at the stop failed"
printf '{\n  "archive": "%s",\n  "writer_image": "%s",\n  "writer_revision": "%s",\n  "image": "%s",\n  "revision": "%s"\n}\n' \
  "${BACKUP#backups/}" "$OLD" "$WRITER" "$TAG" "$SHA" > "${BACKUP%.tar.gz}.json" \
  || restore "the json beside backup $BACKUP was not written"
sed -i "s|^POKESIM_IMAGE=.*|POKESIM_IMAGE=$TAG|" .env || restore "$TAG could not be set in .env"
if [ -d pages ]; then
  { rm -rf "pages/$SHA.old" && { [ ! -d "pages/$SHA" ] || mv "pages/$SHA" "pages/$SHA.old"; } \
    && mv "pages/$SHA.new" "pages/$SHA"; } || restore "the pages of $TAG could not be put in place"
fi
docker compose up -d --wait || restore "the new image did not become healthy, copy $COPY" "$COPY"
docker exec "$(docker compose ps -q pokesim)" pokesim smoke --data-dir /data \
  || restore "the smoke check failed, copy $COPY" "$COPY"
# Until the archive passes gzip -t, the copy is the only backup from before the deploy, so it stays and the next
# deploy refuses.
docker run --rm --cpu-shares 128 -v "$DIR":/w -w /w "$RSYNC" ionice -c 3 sh -c \
  'tar czf "$1" -C "$2" ./app ./compose.yaml ./.env && gzip -t "$1"' sh "$BACKUP" "$COPY" \
  || { log "deployed$RELEASE_NOTE, but backup $BACKUP was not written or does not pass gzip -t, so $COPY stays"; exit 1; }
drop_copy || { log "deployed$RELEASE_NOTE, backup $BACKUP, but $COPY could not be removed"; exit 1; }
log "deployed$RELEASE_NOTE, backup $BACKUP"
for folder in pages/*; do
  if [ -d "$folder" ] && [ "$folder" != "pages/$SHA" ]; then rm -rf "$folder"; fi
done

# Keep the images that wrote the pre-* backups, since only that image or a newer one can open the data.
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

# A rollback removes no work folder, since the older commit's reports can name a path a later run has reused.
if [ -z "$ROLLBACK" ]; then
  python3 "$(dirname "$0")/image_trial.py" clean "$SHA" "$TAG" \
    || echo "deploy: a smoke or image trial work folder stays, see above" >&2
fi

# The app already runs, so a failure here only leaves more backups on the host.
python3 "$(dirname "$0")/host_backups.py" keep "$HOST" "$DIR" \
  || echo "deploy: WARNING: older backups may still be on the host, see above" >&2

# The macOS and Windows jobs the gate did not wait for. A late failure is only told.
if [ -n "$ORDINARY" ]; then
  echo "deploy: $SHORT runs and is healthy, waiting for any macOS or Windows job still going"
  python3 "$(dirname "$0")/release.py" check-gates --repo "$REPO" --sha "$SHA" $ORDINARY --wait-all --timeout 3600 \
    || echo "deploy: WARNING: a check of $SHORT on main failed or did not finish after the deploy, see above" >&2
fi
