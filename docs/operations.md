# Operating PokeSim

These instructions cover the current Adventure Library. Older single-game instructions
are preserved in the [legacy operations archive](history/operations-legacy.md).
For installation, ports, permissions, and remote access, use [self-hosting](self-hosting.md).

## Start and stop

Desktop: run the launch command printed by the installer, or `pokesim-desktop` after
setting up PATH. Choose **Save and quit** to save all adventures and close the application.
Closing the browser tab leaves the application running.

Docker: run commands from the installation folder containing your Compose file:

```sh
docker compose up -d --wait
docker compose ps
docker compose logs --tail=100 pokesim
docker compose stop
```

Use the same Compose files and project name every time. One manager owns the complete
library and starts one child process for each running adventure. Never run two managers
against the same library or remove their lock files while they are running.

## Trainer and rival names

New adventures prefill trainer and rival names from the shared 30-name list.
Edit either field or use its **Randomize** button before creating the adventure.
Names accept 1 to 7 letters A to Z and are saved in uppercase. The simulation
enters the chosen names through the normal intro menus. The adventure’s library
label is separate. Existing adventures are not renamed, and older adventures
without these settings continue choosing intro names randomly.

## Custom nicknames

Open Library **Settings → Edit nickname pool**. Add prefixes, suffixes, or complete
names. Uncheck built-in entries you do not want, or paste exclusions under
**Excluded words and exact names**. Prefix and suffix exclusions affect generated
combinations. Full-name exclusions remove that exact name from every source,
including handwritten names and generated combinations.

Separate entries with commas or new lines. Prefix and suffix lists accept up to
100 entries of 1 to 7 letters each. Full-name lists accept up to 500 entries of
1 to 10 letters each. Entries use A to Z and are uppercased automatically.
Combinations longer than ten letters are skipped. The editor previews the number
of available names, and saving an empty pool is rejected.

The built-in vocabulary contains 100 prefixes, 70 suffixes and 100 handwritten
names, yielding 6,117 distinct valid nicknames. Every species draws from the same
pool, with no preference based on species, type, power or DVs. Written names have
the same selection weight as generated names.

Normal naming avoids names remembered by that adventure’s naming controller,
plus the current party, player and rival names, until its pool is exhausted.
League gifts use a separate deterministic draw without duplicate avoidance.
Different adventures and incoming trades can also introduce matching names.
The larger pool reduces collisions but does not guarantee library-wide uniqueness.

Saving applies to future names in running and stopped adventures. A name already
being entered finishes unchanged. League reward nicknames also use this pool.
Existing Pokémon, trainer names, and rival names are not renamed. **Reset editor to defaults** clears additions and exclusions in the editor.
Choose **Save nickname settings** to apply the reset. These settings are stored in the Library registry and
included in full Library backups. Reconnecting workers retry the saved settings.

## Extra store items

Gold, Silver and Crystal adventures have an **Extra store items** setting in the Library,
on by default for new adventures and changeable while the adventure is stopped. It lets the
Goldenrod Dept. Store sell evolution stones (2100 each) and the King’s Rock, Metal Coat, Dragon
Scale and Up-Grade, so a spent one-time item never blocks a Pokédex entry. Turn it off to keep
the store’s normal stock. After the Hall of Fame it also opens the TM shop (one-time TMs at
Goldenrod 5F) and the Champion shop (supplies at 4F); see
[Gen II exploration](gen2-exploration.md). `python -m pokesim.replay play-gen2 --extra-store-items` turns it on
for a scenario run.

## Fair wild DVs

Red, Blue and Yellow adventures have a **Fair wild DVs** setting in the Library, off by default
and changeable while the adventure is stopped. The cartridge draws wild DVs from two correlated
random bytes, so grass and cave encounters are never shiny or perfect. With the setting on, each
wild encounter gets fully random DVs. Trainer, cable and Transform battles and the old man's
tutorial keep their cartridge DVs. The same saved moment always gives the same DVs, so rewinds
and replays repeat. Gold, Silver and Crystal do not offer it.

## Where your data lives

The [desktop guide](desktop.md#your-files-and-backups) lists platform-specific application folders.
Docker stores the entire library under `/data` inside the container:

- The new quick-start file uses a persistent named volume, normally `pokesim_pokesim-data` when your installation folder is named `pokesim`.
- The original Compose file uses the host folder `./pokesim-app` by default.
- An explicit `DATA_PATH` in `.env` overrides either default.

Keep the registry, installed ROMs, shared assets, all adventures, and interaction records
together. Do not copy one trading participant's saves in isolation. Renaming the Compose
project can select a different volume and make an existing library appear empty.
`docker compose down` keeps the volume. `docker compose down --volumes` deletes it.

## Back up and restore

Open **Settings → Backups** in the Library, create a backup, then download the ZIP to
another location. The application coordinates saving and captures a consistent library.
A backup left only inside the application's data storage does not protect against losing
that storage. Backups contain your private ROMs, saves, and notification settings. Keep
them private and do not attach them to issue reports.

The list shows five backups per page and the total space used. Choose **Delete**
to permanently remove an individual backup after confirmation. Current adventures
and copies already downloaded are unaffected. Backups are not automatically pruned.

To recover one adventure, choose **Load** next to a saved backup, or **Load backup
file** to upload a downloaded ZIP (up to 16 GiB, the largest backup PokeSim
writes). A reverse proxy in front of PokeSim may set its own, lower upload limit.
Pick the adventure and name its
restored copy. PokeSim checks the library database, that adventure and the ROMs
against their checksums before loading it; `pokesim restore` checks every file. The copy
starts stopped with automatic startup and automatic trading disabled. Current
adventures and global settings are preserved. This is useful for inspecting old
progress without replacing your current library. Adventures with no saved data
are not offered for loading.

For a cold copy of a host folder, stop the whole application first, then copy the entire
folder. Pausing an adventure is not equivalent to stopping the manager. For a named volume,
use the Library's downloadable backup instead of looking for a host `./data` folder.

Restore a downloaded ZIP into a new, empty application directory with the application
stopped:

```sh
pokesim restore "/path/to/backup.zip" --data-dir "/path/to/restored-library"
pokesim-desktop --data-dir "/path/to/restored-library"
```

The restore command checks the archive and refuses a nonempty destination. It also
refuses when the restored files would leave less than 1 GiB free on that disk. Keep the
original library and backup until the restored adventures, journal, and progress have
been verified. Use the matching application version for the first recovery boot.
If a restore stops partway, empty the destination folder and run it again. It writes
nothing outside that folder.

For Docker, stop the app and run the same command in a temporary container, with the
backup's folder mounted read-only and an empty volume or folder as `/data`:

```sh
docker run --rm -v VOLUME_OR_FOLDER:/data -v "/path/to/backups":/in:ro IMAGE \
  python -m pokesim restore /in/backup.zip --data-dir /data
```

The container runs as user 10001, so a bind-mounted folder must belong to that user first
(`sudo chown 10001:10001 /path/to/folder`). A new named volume needs nothing. See the
[recovery guidance](self-hosting.md#migration-and-recovery).

## Continue in another emulator

Choose **Download Save** on the adventure's Library card. Start the adventure
first if it is stopped. Standalone instances keep **Download .sav** on the Live
page. Export outside battles, dialogue, and trades. If a screen is changing,
wait a moment and retry.
The download contains the current party, PC collection, and cartridge progress.
Load it with the same English ROM in another emulator, using that
emulator's import-save option or matching the save's filename to the ROM.
Gold, Silver and Crystal downloads are a ZIP holding the `.sav` and its `.rtc`
clock file. Put both next to the ROM.

PokeSim opens the native Save menu on a private copy of the current checkpoint,
then boots the resulting 32 KiB cartridge save and verifies Continue restores
the collection and progress. The live adventure keeps playing. The ROM is not
included in the download.

A cartridge save does not contain PokeSim's journal, statistics, marathon records,
trade receipts, or extended play clock. Use a full Library backup to preserve those.
Exported saves are for continuing elsewhere, not for replacing one participant
in a running PokeSim trading library.

## Performance

Each running adventure has its own emulator process. At Max pace, it deliberately
uses available CPU to advance as quickly as possible. Optimizations increase
progress per CPU second, so total CPU utilization can remain high at Max.

PokeSim renders only when a viewer needs a frame or an observation needs a fresh
journal picture. It also encodes live frames only while a viewer is watching.
These savings do not change the configured simulation speed or policy cadence.

## Library resource readings

Each adventure card shows its hours played, from the same play clock as the Stats
page. A `+` means the true time is at least that much. A stopped adventure keeps the
last hours its worker sent. Beside them a running card shows its measured speed and its
worker's CPU usage and resident memory, updated in place. CPU and memory each have a
meter. A stopped card shows dashes and unlit meters. CPU is measured over the interval
between samples. 100% means one fully used logical core, and a process using several
cores can exceed 100%. The CPU meter is full at one core and stays full above it. The
memory meter is full at 1 GiB on every card, so cards can be compared. Neither is a
limit. Memory excludes the shared library process and is shown in MiB, or in GiB from
1,000 MiB up. These are current readings, not cumulative totals or the whole
container's usage.

Speed is `observed_speed` in the resources API. It measures simulated seconds per real
second over the latest worker health-check interval, normally about three seconds. For
example, 2.3× means 2.3 seconds of game time per real second, even if the selected limit
is 4×. From 10× up the card rounds it to a whole number. Max has no fixed target, so speed
has no meter. The card shows a dash while a game is paused, held for a trade or under
manual control, when the API settles to 0.0. Cable Club work runs separately and is not
included in this worker reading. Loading a checkpoint does not count restored frames as
new work. A speed reading older than 15 seconds is reported as unavailable, and a
restarted worker needs two fresh samples.

CPU is a dash until a second sample is available, and any reading is a dash when the
process cannot be measured. Samples are reused for at least two seconds across browser
requests.

Every card that is not archived has the same four keys in the same places: Stop, Start
or Retry, then Download save, Archive and Settings. They are disabled while the
adventure starts or stops. Download save also works on a stopped adventure. It reads the
newest save the cartridge can save from, which is one made while the trainer was
walking, so it can be a little older than the last moment played.

Every managed simulation page links back to the Library through the PokeSim logo.
The adventure selector switches between games without returning to the Library.

## Watchdog

The Library checks every adventure once a minute and tells you about problems an adventure
cannot fix by itself. It sends through your existing notification destinations under
Stuck or needs attention, and lists current problems above the adventure cards.

| Problem | Default limit |
| --- | --- |
| An adventure that should be running is not, and you did not stop it | 2 minutes |
| An adventure is stuck in one place | 15 minutes |
| An adventure keeps playing but nothing new happens, such as a loop between two spots | 60 minutes of play, not counting play a hunt spends from its budget while it meets its targets |
| A trade waits in preparing or connecting | 10 minutes |
| Trades fail for the same reason | 3 times in 2 hours |
| PokeSim or a worker logs an unexpected error | Once per error per hour |
| The data folder has under 10 GB free | At once |

The adventure reports how long it has played since its last progress and when that should
alert, and the watchdog compares the two. New Pokédex entries, badges, League wins, maps
never visited before and experience gained count as progress. Walking around does not. In
every game, a hunt that keeps meeting wild Pokémon on its map at a quarter or more of the pace its method
expects alerts only once its budget has ended and an hour has passed. A help request sends
nothing and stays off the Library, since the bot often gets free by itself.

Each problem sends one alert when it starts and one short note when it clears. The same
problem stays quiet for an hour after its last alert. For five minutes after a restart,
problems are noted but not sent, so restarting does not repeat old alerts.

Turn the watchdog off with `POKESIM_WATCHDOG=0`, or with
`PATCH /api/v1/watchdog` and `{"enabled": false}`, which is saved and wins over the
environment. Change a limit with `POKESIM_WATCHDOG_<NAME>` in minutes, using the names
`DOWN`, `STUCK`, `TRADE_WAITING`, `FAILURE_WINDOW`, `ERROR_QUIET`,
`COOLDOWN`, `GRACE` and `INTERVAL`. `POKESIM_WATCHDOG_FAILURE_REPEATS` is a count, and
`POKESIM_WATCHDOG_DISK_FREE_GB` is in gigabytes, with 0 turning the disk check off.

### Watching a hosted app from another machine

The watchdog writes its current problems to `watchdog-problems.json` in the data
folder. `tools/alert_watch.sh` reads that file over SSH every 5 minutes and runs
`POKESIM_WATCH_ALERT_COMMAND` once per new problem. A host it cannot reach, a stopped
container or a file it cannot read becomes one "app down" alert. `tools/overnight_watch.sh`
runs nightly. It runs the real-cartridge tests and the Gen II quality hunt check on a dev
instance on the watch's own machine, and only the health and smoke checks on the hosted
app. The dev instance is the systemd user unit named by `POKESIM_WATCH_DEV_UNIT`
(`pokesim-local-sims` by default). The watch reads its commit from `POKESIM_REVISION` and
its data folder from `--data-dir`, and tests origin/main when it is not running. With no
such unit on the machine there is no dev instance, and the quality hunt check is left out
without failing the night. The log keeps every line of the test run except the progress
dots, so each failure shows its short traceback. Each test that fails on a night after a
night it did not fail goes to `POKESIM_WATCH_ALERT_COMMAND` once, with its name and that
first night. A test that keeps failing stays quiet after that. When the command is not set
or fails, the test stays new for the next night and the night fails, so the failed-watch
hook sends it to `POKESIM_WATCH_NTFY`. Each test step syncs its clone's environment once
and runs its tests offline after. A step whose fetch or sync fails for lack of network runs
no tests, and the log ends with `== no network, tests not run: <steps>`, which fails the
night without naming a test failure. PokeSim's suite starts with the workers that fit in the
free memory. When two do not fit within 10 minutes the log ends with
`== too little memory, tests not run: pokesim`, which fails the night the same way. The watch
runs in `pokesim-tests.slice`, which `sh tools/local_sims.sh install` puts in place first.
Install both as systemd user units with `sh tools/install_watch.sh`, after writing `~/.config/pokesim-watch.env` with
`POKESIM_WATCH_HOST`, `POKESIM_WATCH_APP_DIR` (the app folder on that host),
`POKESIM_WATCH_ALERT_COMMAND` and `POKESIM_WATCH_NTFY`, an ntfy topic URL that hears about a failed watch. The units run
from the watch's own clone, never a working checkout. Add `--enable` to start the timers.

### Changing only the pages of a hosted app

A commit that changes nothing in the app but `pokesim/web/static`, and no font there, needs no deploy, no
restart and no backup. Push it to a branch, then run

```sh
DEPLOY_HOST=<ssh alias> DEPLOY_DIR=<app folder> sh tools/push_static.sh <full commit sha>
```

It refuses a commit that needs a new image, lints the changed files, copies them to the host and checks
that the app serves the new bytes. `--undo` in place of the commit puts the copy before the push back.
CI and the merge follow the push. When CI fails, undo or push a fix.

It needs a one time setup. Make a `pages` folder beside the host's `compose.yaml`, owned by the user that
deploys, and add this to the `pokesim` service there, which needs one deploy to take effect:

```yaml
    environment:
      POKESIM_PAGES_DIR: /pages
    volumes:
      - ./pages:/pages:ro
```

The app then serves `pages/<the commit its image was built from>/static`, and its own packaged pages when
that folder is missing. Every deploy and rollback fills the folder from its image, so old pages never sit on
a new app. `GET /api/v1/settings` tells an admin both commits: `app_revision` for the container and
`pages_revision` for the pages.

### Deploying a commit to a hosted app

A deploy has five steps, in this order:

1. Run `tools/deploy_host.sh --check-space` with the settings of step 5 and the `LIVE_SOAK_ROOT` of step 2. It
   says at once whether the host, the folder of the older backups and the copy of step 2 have room, and changes
   nothing in the app folder.
2. Copy the host's newest backup here with `tools/live_soak.py fetch`. It lands in `LIVE_SOAK_ROOT` on this
   machine, takes no space on the host and leaves the app running.
3. Run `tools/live_soak.py smoke` on the commit with inputs prepared from that backup (see
   [testing](testing.md#live-soak-before-a-deploy)).
4. Run the image trial on the commit and that backup, described below.
5. Run `tools/deploy_host.sh`, then check the session endpoint at once, before the post-deploy watch.

`python3 tools/image_trial.py run --candidate <full commit sha> --backup <cold backup .tar.gz> --work <folder>`
takes an empty folder, or one a failed trial left (it holds the trial's `commit` file), which it empties
through the image once no trial container is left. It refuses any other folder that is not empty. It
builds the image the deploy will ship and runs it for 10 minutes as a container, or for 30 with
`--minutes 30`, which the deploy of a public release needs. It uses the host's `compose.yaml` from the
backup, or the file `--compose` names when the deploy goes with a changed one, on a copy of the backup's `app` folder. The copy keeps every adventure
the backup runs and never takes the backup's `.env`, `auth.sqlite` or tokens. An override puts the
container on an internal network with no route out, so it reaches no trade partner, notification
service or public name, and caps it at 12 CPUs and 12 GB as the local sims are capped. It holds the
heavy load lock. It passes when every adventure runs at every probe after a 5 minute boot, the container
never restarts and stays healthy, the log has no line matching `traceback`, `error`, `exception` or
`critical`, no trade scheduler pass fails, and at least 3 passes rate offers for Red, Blue or Yellow and
3 for Gold, Silver or Crystal. The report goes to `reports/image-trial/<commit>.json` in the live soak
root ([testing](testing.md#live-soak-before-a-deploy)).

The trial's known gaps against production: the trusted-proxy value is a placeholder, there is no
reverse proxy, and it boots in setup mode with no auth.sqlite. So the session check right after the
switch, which must show the same accounts mode and sign-in methods as before, carries accounts mode.

`DEPLOY_HOST=<ssh alias> DEPLOY_DIR=<app folder> BACKUP_COPIES=<folder here> sh tools/deploy_host.sh <full commit sha>` ships the
image a passing trial under a day old ran, without building it again. It copies `app/` (without
`app/backups` and the databases), `compose.yaml` and `.env` into `backups/` while the games play, stops
the app, copies what changed and every database, and starts the new image. Once the smoke check passes, it archives
the copy beside the games at a low CPU weight, tests the archive with `gzip -t` and removes the
copy. Nothing else in the app folder goes into the backup or is changed. It refuses a commit without that trial, or when the host's `compose.yaml` is not the file the
trial ran. It refuses a commit that fails `tools/release.py check-gates`, the gate merge, tag and
publish run: its push runs on `main` must pass, and a release version also needs a passing nightly or
manual run of `python-install.yml`, which has the Apple Silicon jobs, and its published GitHub release. `--before-release` drops only that last check, so the owner can look at a release version on
the host before it is public. Every other check still holds, and it prints `UNRELEASED` and writes it in
its `deploy.log` line. `main` keeps the released version until the next release, so the script reads the
tag `v<version>` from GitHub to tell a release from a later commit:

| Tag on GitHub | Deploy | GitHub release | Trial | `--before-release` |
| --- | --- | --- | --- | --- |
| names this commit | public release | must be published | 30 minutes | refused |
| names another commit | ordinary | not checked | 10 minutes | refused |
| does not exist | release version that waits | must be published | 30 minutes, 10 with `--before-release` | allowed |
| dev version, not looked up | ordinary | not checked | 10 minutes | refused |
| cannot be read | refused | | | |

An ordinary deploy ships only the Linux image, so a macOS or Windows job that never got a runner does not
refuse it, and one still queued or running does not hold it up. The log names the job. Every Linux job must
still pass, and a job that ran and failed on any system still refuses. Once the app runs, the script waits up
to an hour for the jobs that were still going and warns when one of them failed. The deploy still counts as
done then. The other deploys need every job, the Apple Silicon ones included, which a push to `main` does
not run. [Publishing](publishing.md) has the command that starts them.

It refuses a commit without a passing `tools/live_soak.py smoke` (see
[testing](testing.md#live-soak-before-a-deploy)), or a host short of space. It also refuses a commit that does
not contain the one the host runs, read from the running image's revision label, so a
deploy never drops work. Use `--rollback-to <full commit sha>` to deploy an older commit
on purpose. A rollback builds its image and needs no trial. It always refuses a commit whose data schema is older than the live
`app.sqlite`, because that app would not start on the data. It lists the `main` commits
the candidate lacks and refuses when one of them is over a day old, so merge `main` in
first, or pass `--behind-main` to deploy it anyway. Merge a PR that syncs `main` into a
feature branch with a merge commit, never a squash, since a squash drops the ancestry this
check reads and every `main` commit then looks missing. If any step from the stop to the smoke check
fails, such as the copy at the stop, the new image's health or the smoke check, it restores `.env`
and starts the old image again, and `deploy.log` says when that start failed too. When the new image
had started, it first puts `app/` back from the copy, which also removes the database journals the
new image left, since the new image may have moved the data to a schema the old image refuses. It
never touches `app/backups`, which holds users' own backups.

A failure before the new image starts removes the copy. Otherwise a deploy that does not finish leaves
it, `backups/pre-local-<commit>-<time>.copy`, and the next deploy refuses until it is gone. Read that
deploy's line in `deploy.log`:

1. "the folder could not be put back": the app is down. Put `app/` back with
   `docker run --rm -v <app folder>:/w -w /w pokesim-deploy-rsync:1 rsync -a --delete --ignore-times --exclude=/backups backups/<copy>/app/ app/`,
   start the old image, then remove the copy.
2. "was not written or does not pass gzip -t": the new image runs. Archive the copy under the name
   the line gives, which the json beside it names:
   `docker run --rm -v <app folder>:/w -w /w pokesim-deploy-rsync:1 sh -c 'tar czf backups/<name>.tar.gz -C backups/<name>.copy ./app ./compose.yaml ./.env && gzip -t backups/<name>.tar.gz'`,
   then remove the copy.
3. No line: the deploy was cut off. Check which image `.env` names and whether the app plays before
   you remove anything, then follow 1 or 2.
4. Anything else: the copy is not needed. Remove it with
   `docker run --rm -v <app folder>:/w pokesim-deploy-rsync:1 rm -rf /w/backups/<copy>`.

Each backup has a
json file beside it that names the image that wrote its data, the one running before the
deploy. Restore a backup with that image or a newer one.

The host keeps the 2 newest backups and the images that wrote them. `BACKUP_COPIES`, a folder on a data drive
of the machine that deploys, keeps a copy of those and the 3 newest older ones. After a deploy whose archive
passed its test, `tools/host_backups.py keep` copies what is missing and checks each copy's sha256. It then
writes the copies out to the drive, reads them again from there and removes an older backup on the host only
when its copy is equal and the newest backup's copy is equal too and passes `gzip -t`. An image goes at the
first deploy after its backup left the host. A failure here leaves the backups on the host and prints a
warning. Fix what it names, then run
`BACKUP_COPIES=<folder here> python3 tools/host_backups.py keep <ssh alias> <app folder>`.

The folder holds `collected.json`, the record of the files the tool copied. It never removes any other file, so
a backup placed there by hand stays. Start a new folder with an empty `collected.json`, made by hand. Without
that file the drive counts as not mounted: a deploy is refused, a rollback goes on, nothing is written there
and nothing is removed on the host. The record names the host and app folder of the first copy, and the tool
refuses any other, so give each app a folder of its own. A rollback also goes on without `BACKUP_COPIES`.

One deploy at a time holds a lock on the app folder, so a second one
is refused while it runs. `keep` holds that lock while it removes older backups on the host, and a deploy or
rollback waits up to 10 minutes for it. A deploy that reaches the host after another one changed the running
commit is refused too, since its checks read the old commit. Run that one again. While it runs,
`deploy.lock` in the app folder keeps the alert watch quiet for up to 15 minutes. Each deploy adds
a line to `deploy.log`. Once the new image is healthy, it removes the smoke and image trial work
folders the commit's reports name, each a copy of every adventure, and keeps the reports, the cold
backup and the smoke's inputs. A failed deploy keeps them.

## Update and roll back

Create and download a backup, then stop the app. For a native installation, follow
[desktop updates](desktop.md#update-or-remove). For Docker, follow
[container updates](self-hosting.md#back-up-update-and-remove). Preserve your selected data
mount, project name, and `.env` settings. Release image tags and wheel URLs pin versions,
so pulling or upgrading the same URL does not automatically select the newest release.

A rollback may require both the previous application version and its matching backup.
Do not run an older version against a library modified by a newer version unless that
release explicitly supports it. Restore into a separate location to preserve current progress.

The first start of a version with accounts changes the Library database, and 0.6.x cannot open
it after that. That start keeps a copy of the older database next to it, named
`app.sqlite.pre-schema-2-<time>`, and logs its path. To go back to 0.6.x, stop PokeSim, remove
`app.sqlite-wal` and `app.sqlite-shm` if they are there, and restore that copy as `app.sqlite`,
or restore a backup made before the upgrade. Anything done
after the upgrade is not in either one.

Gold, Silver and Crystal adventures need 0.5.0 or later. Starting one on 0.4.x fails with
"Worker exited before becoming ready" and "Unknown settings: celebi_event", because 0.4.x does not know
Generation II. Older releases cannot be taught a clearer message from this side, so stop those adventures
before rolling back and use 0.5.0 or later to open them. Generation I adventures roll back normally once
**Fair wild DVs** is turned off.

## Health, storage, and recovery

The manager's `/health/ready` endpoint reports readiness. Docker checks it automatically.
It answers 503 and lists the problem in `problems` when a background loop has stopped (the
adventure supervisor, trade scheduler, watchdog, trade offer sweep or control lease sweep) or
when the adventure supervisor has made no progress for 3 minutes. A failure inside a loop is
logged with its traceback, and the same failure again at most once a minute.
A request that fails in a way PokeSim does not expect gets a 500 answer and is logged as an
error with the request's method, path and traceback. The watchdog's unexpected error alert
covers it too.
Each change of an adventure's state is logged with its reason, for example
`Adventure <id> went from running to failed: its worker exited`. A change the library does not
expect is logged as an error. An adventure that reads as running while no worker runs for it
is marked failed on the supervisor's next check.
A worker that exits, stops answering for a minute, or whose game stops moving for a minute while
it is not paused, in manual play or in a trade is restarted. The first restart waits 10 seconds
and each one after it waits twice as long, up to 30 minutes. Ten healthy minutes in a row put the
wait back to 10 seconds. A worker that exits during an unfinished trade is not restarted, so
the trade's recovery decides what happens to it.
Inspect individual adventure failures in the Library and startup failures in the container
logs. Docker marks failed health checks as unhealthy, but that alone does not restart a
still-running container.

Check free disk space when saving or setup fails. Keep the complete application and
interaction records together after an interrupted trade, then restart to let the manager
finish its recorded decision. Never bypass a committed trade by restoring only one game.

A database can have `-wal` and `-shm` files beside it, holding its newest changes. Copy a data
folder only with PokeSim stopped or through a backup, keep those files with their database, and
when you put a database back, remove the ones beside the old file first. A library on read-only
media must be copied somewhere writable before PokeSim opens it.

Container logs rotate at three files of 10 MB each. Backups and adventure history can
still consume disk space, so keep an eye on storage and move downloaded backups to your
normal backup destination. Phone notifications are configured in the Library and are
included in full backups. Disable them when running a test copy to avoid duplicate alerts.
