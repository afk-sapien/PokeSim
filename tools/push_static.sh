#!/bin/sh
# Put a pushed commit's pages and assets on a running app in seconds, with no restart and no new image.
# Usage: DEPLOY_HOST=<ssh alias> DEPLOY_DIR=<app folder> sh tools/push_static.sh <full commit sha>
#        DEPLOY_HOST=<ssh alias> DEPLOY_DIR=<app folder> sh tools/push_static.sh --undo
# The app serves DEPLOY_DIR/pages/<the commit its image was built from>/static (docs/operations.md), which
# tools/deploy_host.sh fills from the image. The commit must be on a remote branch, and nothing but
# pokesim/web/static may differ between the container's commit and it, and no font (tools/web_only.py app).
# The changed stylesheets and scripts are linted first. Assets go before pages, each by a rename, and files
# the commit lacks go last. Then every changed file and every asset stamp on the first page must come back
# from the app with the new bytes, or the old pages go back. The copy before the push stays in previous/, and --undo swaps the two.
# No game stops, and no saved data is touched, so there is no backup. CI and the merge follow the push. When
# CI fails, undo or push a fix. A push takes the deploy's lock, so the two never run together.
set -eu
HOST=${DEPLOY_HOST:?set DEPLOY_HOST to the SSH alias of the Docker host}
DIR=${DEPLOY_DIR:?set DEPLOY_DIR to the app folder on the host}
SHA=${1:?usage: DEPLOY_HOST=<ssh alias> DEPLOY_DIR=<app folder> sh tools/push_static.sh <full commit sha> | --undo}
TOOLS=$(cd "$(dirname "$0")" && pwd)
ROOT=$(git rev-parse --show-toplevel)
quote() { for arg; do printf "'%s' " "$(printf '%s' "$arg" | sed "s/'/'\\\\''/g")"; done; }
refuse() { echo "push: $1, refusing" >&2; exit 1; }

# Runs on the host, with the new static tree as a tar on its input for a push. Arguments are the app folder,
# the commit or --undo, the container's commit that the checks here read, and the tar's checksum.
REMOTE=$(cat <<'REMOTE'
set -eu
DIR=$1 SHA=$2 APP=$3 SUM=$4
refuse() { echo "push: $1, refusing" >&2; exit 1; }
cd "$DIR"
exec 9<.
flock -n 9 || refuse "a deploy or another push is running"
runs=$(docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$(docker compose ps -q pokesim)")
[ -z "$APP" ] || [ "$runs" = "$APP" ] || refuse "the container runs $runs now, not the $APP the checks read"
APP=$runs
address=$(docker compose port pokesim 8000 | sed 's/^0\.0\.0\.0:/127.0.0.1:/')
site=$(sed -n 's/^PUBLIC_URL=//p' .env | sed 's|^[a-z]*://||; s|/.*||')
[ -d "pages/$APP/static" ] || refuse "the host has no pages folder for $APP, which tools/deploy_host.sh makes"
cd "pages/$APP"
get() { curl -fsS --max-time 10 ${site:+-H "Host: $site"} "http://$address$1"; }

# Copies what differs in $1 over the served files, assets before pages, and names each on its output.
# A page is read by its modified time, so each file gets a new one. Then the served files $1 lacks go, and
# are named too.
apply() {
  (cd "$1/static" && find . -type f | sed 's|^\./||' | LC_ALL=C sort) > files.tmp
  { grep -v '\.html$' files.tmp || true; grep '\.html$' files.tmp || true; } | while read -r file; do
    cmp -s "$1/static/$file" "static/$file" && continue
    mkdir -p "$(dirname "static/$file")" && cp "$1/static/$file" "static/$file.tmp" \
      && chmod 644 "static/$file.tmp" && mv -f "static/$file.tmp" "static/$file" || exit 1
    echo "$file"
  done && (cd static && find . -type f | sed 's|^\./||' | LC_ALL=C sort) > files.tmp && while read -r file; do
    [ -f "$1/static/$file" ] || { rm "static/$file" && echo "$file"; } || return 1
  done < files.tmp && rm files.tmp && cp "$1/commit" commit.tmp && mv -f commit.tmp commit
}
# Every changed file comes back with its new bytes, and so does every stamp on the page a visitor gets first.
# That is the Library, or with accounts the sign-in page, which the Library answers a redirect to. The
# redirect names the public address, so the page is read at its own. A font keeps the mark written in the
# page, which is no hash, and no push changes one.
served() {
  while read -r file; do
    [ -f "static/$file" ] || continue
    get "/static/$file" > served.tmp && cmp -s served.tmp "static/$file" \
      || { echo "push: /static/$file does not serve the new bytes" >&2; return 1; }
  done < changed.txt
  { get / > served.tmp && grep -q '/static/' served.tmp; } || { get /login > served.tmp && grep -q '/static/' served.tmp; } \
    || { echo "push: the first page did not load" >&2; return 1; }
  grep -o '/static/[A-Za-z0-9_./-]*?v=[0-9a-f]*' served.tmp | grep -v '\.woff2?' | sort -u > stamps.tmp
  while IFS='?' read -r path mark; do
    [ "v=$(sha256sum "static/${path#/static/}" | cut -c1-12)" = "$mark" ] \
      || { echo "push: the first page names old bytes of $path" >&2; return 1; }
  done < stamps.tmp
  rm served.tmp stamps.tmp
}

if [ "$SHA" = --undo ]; then
  [ -d previous/static ] || refuse "there is no earlier copy of the pages"
  FROM=previous
else
  rm -rf incoming
  mkdir -p incoming/static
  # A tar cut between two files unpacks with no error, so its checksum says whether all of it came.
  cat > incoming/static.tar
  [ "$(sha256sum < incoming/static.tar | cut -c1-64)" = "$SUM" ] || refuse "the pages did not arrive whole"
  tar -xmf incoming/static.tar -C incoming/static
  echo "$SHA" > incoming/commit
  FROM=incoming
fi
rm -rf before
mkdir before
cp -R static commit before/
# Whatever ends this step early, a lost connection too, puts the old pages back.
back() {
  trap - EXIT HUP INT TERM PIPE
  if apply before > /dev/null; then echo "push: failed, the pages from $(cat commit) are back" >&2
  else echo "push: failed, and the old pages could not be put back from pages/$APP/before" >&2; fi
  exit 1
}
trap back EXIT HUP INT TERM PIPE
apply "$FROM" > changed.txt
served
# A push of the same bytes, such as the merge of a branch already pushed, keeps the copy --undo goes back to.
if [ -s changed.txt ]; then rm -rf previous && mv before previous; else rm -rf before; fi
trap - EXIT HUP INT TERM PIPE
sed 's/^/push:   /' changed.txt
echo "push: $(wc -l < changed.txt | tr -d ' ') files changed and checked on the app"
echo "push: pages come from $(cat commit)"
echo "push: the container runs $APP"
rm -rf incoming changed.txt
REMOTE
)
# The connection's input stays free for the tar, so the script goes as an argument.
remote() { ssh -o BatchMode=yes "$HOST" "sh -c $(quote "$REMOTE" sh "$@")"; }

if [ "$SHA" = --undo ]; then
  remote "$DIR" --undo '' '' < /dev/null
  exit
fi
case $SHA in
  *[!0-9a-f]*) refuse "$SHA is not a full commit sha" ;;
esac
[ ${#SHA} -eq 40 ] || refuse "$SHA is not a full commit sha"
cd "$ROOT"
git fetch -q origin
git cat-file -e "$SHA^{commit}" 2>/dev/null || refuse "this clone does not have $SHA"
[ -n "$(git branch -r --contains "$SHA")" ] || refuse "$SHA is on no remote branch, push it first"
APP=$(ssh -o BatchMode=yes "$HOST" "cd $(quote "$DIR")&& docker inspect --format '{{index .Config.Labels \"org.opencontainers.image.revision\"}}' \$(docker compose ps -q pokesim)" < /dev/null) \
  || refuse "could not read the commit the container runs"
python3 "$TOOLS/web_only.py" app "$APP" "$SHA" || refuse "$SHA needs more than new pages, use tools/deploy_host.sh"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
git archive "$SHA" pokesim/web/static stylelint.config.mjs tools/stylelint | tar -x -C "$WORK"
git diff --name-only --no-renames --diff-filter=d "$APP" "$SHA" -- pokesim/web/static > "$WORK/changed"
if grep -q '\.css$' "$WORK/changed"; then
  modules=$ROOT/node_modules
  [ -d "$modules" ] || modules=$(git rev-parse --path-format=absolute --git-common-dir)/../node_modules
  [ -x "$modules/.bin/stylelint" ] || refuse "stylelint is missing, run npm ci"
  ln -s "$modules" "$WORK/node_modules"
fi
(
  cd "$WORK"
  while read -r file; do
    case $file in
      *.js) node --check "$file" ;;
      *.css) node_modules/.bin/stylelint "$file" ;;
    esac || exit 1
  done < changed
) || refuse "the changed files do not pass the lint"
tar -c -C "$WORK/pokesim/web/static" -f "$WORK/static.tar" .
remote "$DIR" "$SHA" "$APP" "$(sha256sum < "$WORK/static.tar" | cut -c1-64)" < "$WORK/static.tar"
