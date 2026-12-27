# Validation guide

Start with [Contributing](../CONTRIBUTING.md) for dependency and reference-data setup.
Use focused scenarios while editing and the full suite before a release.
See the [retained validation evidence](validation/README.md) for the current
release checks and selected investigations, including their limits.

## Python and browser logic

```sh
uv run --locked --extra dev pytest --ignore=tests/test_rom.py -q
uv run --locked python tools/check_web.py
uv run --locked python tools/check_docs.py
uvx ruff==0.16.9 check pokesim tests tools
```

pytest runs the suite across every core with pytest-xdist. Add `-n 0` to run it in one
process, for example to use a debugger. Tests that must share one worker carry an
`xdist_group` mark.

Ruff runs the Pyflakes checks only: unused names, undefined names and names used before
they are assigned. It does not restyle the code.

The default suite skips the opt-in real-browser tests. The Node tests check isolated
browser logic. Lifecycle tests cover final-save failure, startup cleanup, process locks,
shutdown timeout, and the distinct behavior of restore, resume, restart, and trade holds.

## Gen 2 test data

Gen 2 regression tests read two optional folders and skip when they are unset.

| Variable | Contents | Needs a cartridge |
| --- | --- | --- |
| `GEN2_DATA_DIR` | Generated game data for Gold, Silver and Crystal | No |
| `GEN2_CARTRIDGE_DIR` | Your own `gold.gbc`, `silver.gbc` and `crystal.gbc` | Yes |

CI sets `GEN2_DATA_DIR` only. Create the same data locally with
`uv run --locked python tools/prepare_gen2_test_data.py .release-local/gen2-data`.
Cartridge tests need your own files and never run in CI.

## Real Chromium flows

Install the optional browser dependency and its browser binary:

```sh
uv sync --locked --extra dev --extra browser-test
uv run --locked --extra browser-test python -m playwright install chromium
POKESIM_BROWSER_TESTS=1 uv run --locked --extra dev --extra browser-test pytest tests/browser -q
```

On Linux CI, the installation command adds `--with-deps` for browser system libraries.
See [Playwright installation](https://playwright.dev/python/docs/library#installation).
For PowerShell, set `$env:POKESIM_BROWSER_TESTS = "1"` before running pytest.

The tests launch real Chromium against temporary localhost servers. Actual application
HTML, scripts, routes, and SQLite preference writes are exercised. Synthetic cartridge
state replaces the emulator boundary, so CI needs no Pokémon ROM. Coverage includes:

- Desktop file validation, starter selection, setup failure, retry, and quit.
- PC locks persisted across refresh at desktop and mobile widths.
- Disconnected trading, the trade builder, and view-only controls.
- A trade hold beginning after an event page loads, rejected rewind feedback, and retry.
- A layout audit of every page and dialog at ten screen sizes, from a 320px phone to 1920px.
  It fails on sideways page scroll, spilled or cut-off text, overlapping siblings, uneven card
  rows and phone tap targets under 40px. Deliberate cases are listed with reasons in
  `tests/browser/test_layout_audit.py`.

Set `LAYOUT_AUDIT_REPORT` to a folder to collect every layout problem at once instead of
stopping at the first page. The folder gets `summary.md`, `report.json` and a screenshot of
each page at each size:

```sh
POKESIM_BROWSER_TESTS=1 LAYOUT_AUDIT_REPORT=scratchpad/layout-audit uv run --locked --extra dev --extra browser-test pytest tests/browser/test_layout_audit.py -q
```

Every browser test fails at teardown on a console error, an uncaught page error, a response
of 400 or above, or a failed request. A test that causes one on purpose declares it with
`@pytest.mark.expected_errors(...)` or the `expected_errors` fixture, and each pattern must match.

The layout audit also runs the axe-core scan from `tests/browser/test_accessibility.py` on each
page and dialog at 390, 1024 and 1440px, in light and dark, against WCAG 2.1 A and AA plus best
practice. Serious and critical findings fail. Set `AXE_REPORT` to a folder to collect moderate,
minor and undecided findings in `summary.md` and `report.json` without failing.

CI splits the browser tests into four parallel jobs and the other tests into two. Set
`POKESIM_TEST_SHARD=2/4` to run one shard locally. Whole test modules are assigned to shards, and the shards together cover every
test exactly once. The same variable splits the native test suite across parallel jobs on the
slower operating systems in the Python install workflow.

Browser traces are written into each test's temporary directory. CI retains them on
failure. These scenarios do not establish native packaging or actual cartridge playback.

## ROM integration

Using your own supported ROM:

```sh
uv run --locked --extra dev pytest tests/test_rom.py -q
```

This checks boot, repeatable opening behavior, and all three starter choices. Do not
upload ROMs, save files, or private traces as CI artifacts.

## Compare longer copied-save runs

`python -m pokesim.replay check-endurance` runs the existing checkpoint validator in child processes.
It defaults to two hours of game time per run, with a 30-minute wall-clock timeout.
It records progress, policy recoveries, project gains, and event gaps. Ten-game-minute
samples separate preparation from active training. Inputs are hashed before and after.

Prepare an isolated baseline from a reviewed commit, then compare the same copied
checkpoint under the baseline and current source:

```sh
mkdir -p /tmp/pokesim-baseline
git archive BASELINE_COMMIT | tar -x -C /tmp/pokesim-baseline
uv run --locked python -m pokesim.replay check-endurance \
  --rom roms/pokered.gb \
  --checkpoint data/private-reproduction/checkpoint.state \
  --baseline /tmp/pokesim-baseline \
  --frames 432000 \
  --require-equivalent \
  --output data/operations/refactor-comparison
```

Replace the commit and private checkpoint paths. The matching JSON manifest is required.
The output directory must be new. The tool never needs the running deployment's data
directory. Keep full reports private and commit only reviewed, sanitized summaries.

`--require-equivalent` fails on changed inventory, achievements, project outcomes,
recovery counts, or other compared behavior. Omit it for intentional gameplay changes
and inspect `changed_fields`. Fingerprints and wall time can differ without failing an
otherwise identical refactor comparison. An event gap can contain productive XP gains,
so inspect training samples before classifying it as a stall.

Game-time replays are regression checks. They do not prove 24-hour or week-long process
reliability. Use the existing isolated container checks in `python -m pokesim.replay soak-release` and
[monitoring runbook](operations-monitor.md) for wall-clock endurance, resource growth,
viewer load, and process continuity.

## Stuck scenarios

A stuck scenario is a saved moment the player once could not get out of, replayed as a
regression test. It passes when the player achieves something again within its budget.
Scenarios hold private game data, so they live under `data/scenarios` or a folder named by
`POKESIM_SCENARIOS`, never in the repository.

Every stall keeps a capture, in one layout. A running adventure in any of the six games keeps the
last `KEEP_STALL_BUNDLES` (default 5) in its `stalls/` folder. One is kept when no achievement
comes for `STALL_ALERT_GAME_MINUTES` of game time, when the player gives up on an objective, and
when a retry loop trips. A bundle holds `noticed.state` from the moment the stall was noticed,
`before.state`, the first autosave after the last achievement outside a battle, the trace segments
from that save on under `trace/`, a screenshot and `report.json`, whose `kind` says what noticed
it. `python -m pokesim.replay find-stalls` plays an isolated adventure at full speed and writes the same bundles,
and so do the stage ladder and its gate.

`python -m pokesim.replay capture` keeps a bundle as a scenario. The save goes to the private
scenarios folder and a row goes to the tracked `scenarios/index.toml` with the cartridge, the save's
hash, the frames from the save to the notice, `--expect` (`stuck` by default) and `--issue`. The
preflight counts a row that expects `stuck` as a known failure. The pull request that fixes the
stall flips the row to `passes`, so the stall becomes a test.

```sh
uv run --locked python -m pokesim.replay find-stalls --rom roms/pokered.gb --output data/operations/stall-hunt/run-1 --until-champion
uv run --locked python -m pokesim.replay capture data/operations/stall-hunt/run-1/stall-01 --name seafoam-boulders
uv run --locked python -m pokesim.replay stuck-scenarios run
POKESIM_SCENARIO_TESTS=1 uv run --locked --extra dev pytest tests/test_scenarios.py -q
```

The replays play in one fixture setup before any of them reports. Each one that ends counts as progress for the
run's 15 minute stall limit.

Every save manifest, `report.json` and `fixture.json` names the clean cartridge (`rom_sha1`) and the
bytes the emulator booted (`rom_sha256`), which differ on an adventure that plays a patched
cartridge. A load on other bytes is refused with both hashes. To replay such an adventure's save, give
`find-stalls`, `validate-progress` or `stuck-scenarios` its settings with `--adventure` and the
adventure's `adventure.json` or a fixture's `fixture.json`. A save from before `rom_sha256` loads as
before and logs one line saying its cartridge bytes are unverified.

`capture` also edits the copied save into a situation that is hard to reach by playing:

```sh
uv run --locked python -m pokesim.replay capture league-entry.state --name league-everyone-frozen \
  --party all:status=frozen --item FULL_RESTORE=0 --item REVIVE=0 \
  --fallback league-entry.state --until champion --budget 300
```

`--party` takes a slot or `all` with `status`, `hp` (a number, or a share such as `0.25`) and
`pp`. In a Red, Blue or Yellow `scenario.json`, a party edit can also set `moves`, up to four move
numbers with full PP, and `species`, an internal species number whose types and Pokédex entry follow. `--item NAME=0` removes an item and `--money` sets the wallet. Edits are applied each time
the scenario loads, so the copied save stays as it was. When a battle runs past its timeout, or
the player reports that it cannot end, the runner reloads the scenario as the application
reloads an autosave. The second reload goes to the unedited `--fallback` save, as the
application restarts a League attempt from its entry save. The same reload is not repeated, as in
the application: when a reload brings the same battle back with no progress since, and the next
reload would go to the same save, the replay ends there, and a scenario whose `until`, or whose
`then` after its `until`, is `repeat` passes at that point. `show` prints the party, bag and
place a scenario starts from.

A scenario's `idle_frames` (default 0) idles that many frames once the save loads, before the first
decision. The game's own random numbers follow the frame and the divider timer, so an idle plays the
same save on another stream of in-game luck. When an emulator or bot change lands a scenario's plain
replay on a later stall its capture was not about, the scenario idles to a trajectory that still tests
its capture, and the later stall is captured as a scenario of its own.

## Stage ladder

A stage ladder is a set of scenarios, one for each stage of a game, so a change can be replayed at
every stage rather than only where a player once got stuck. `tools/stage_ladder.py snapshot` plays
a fresh game headless and keeps a save the first time it reaches each rung. A stall on the way keeps
a bundle under the ladder's `stalls/` folder, in the layout `capture` accepts, and the run goes back to
the save from before it. `adopt` keeps an existing save as a rung, and `show` lists what each ladder
holds. With `--adventure`, a rung also keeps that adventure's walked steps, returns and Champion
counter offers, and for Red, Blue or Yellow its Pokédex goals, which the rung's run starts with. A
headless save carries its run's rows the same way, so a stall bundle replays with them.

```sh
uv run --locked python tools/stage_ladder.py snapshot roms/pokered.gb data/ladder/red
uv run --locked python tools/stage_ladder.py snapshot roms/pokered.gb data/ladder/red-randomized --randomizer PSR1-RED-WS-1
uv run --locked python tools/stage_ladder.py adopt data/ladder/blue post_game hall-of-fame.state
uv run --locked python -m pokesim.replay stuck-scenarios --root data/ladder/red run
```

A randomized ladder's rungs replay on the cartridge its `ladder.json` names only with `RANDOMIZER`
and `ROM_PATH` set to that share code and cartridge.

`stage_ladder.py gate` writes a `gate-report.json` that records its attempt, the number of gate
runs for that commit so far, so a pass on the fifth try reads as one.

The gate plays every rung on goal seeds 7, 8 and 9, each in its own process, and judges the rung on
the three runs: how many stalled, and the mean errors, story milestones and wasted share. One seed
alone can move a rung's wasted share by several points on a change that does not touch the rung.
The baseline names the seeds it was taken on, and a gate on other seeds stops until `--write-baseline`
rewrites it.

The report also keeps three shares for each rung that nothing judges: the frames under restock, heal
and PC goals over all frames. A restock that buys one ball counts as progress, so a long walk to a
far shop never shows as waste and only the restock share sees it. Each gate line shows that share and
its move from the baseline, for the reviewer to read. None of the three is judged, since each moves
more from seed to seed than the one-point paired limit.

A rung whose only problems are a wasted share more than two points up, fewer story milestones than
its baseline, or both goes to a paired stage. A stall, an error, a failed run or a tripped invariant
counter never does. The gate checks out the merge base with origin/main in a temporary worktree with
its own environment, plays the rung there on seeds 7 to 29, and on the head on seeds 10 to 29. The
rung passes when the head wastes at most one point more on the mean of the 23 pairs and its mean
milestone difference is not below zero by more than its standard error, and its baseline stays.
Each paired rung prints its milestone difference, error and the seeds that gained and lost, and a
pass with a negative mean reads "passed inside the error". A paired waste failure prints the pairs
and the frames under each goal on both trees. With more than five such rungs, or
on main, where the merge base is the head, the three-seed verdict stands. The pairs take about two
minutes a rung. `docs/design/gate-paired-seeds.md` has the measurements behind the limit.

The gate compares with the tracked `tools/ladder/gate-baseline.json`, so a branch compares with the
baseline of the main it was branched from or last merged. `--write-baseline` rewrites that file, and
the pull request that carries it names the behaviour change it accepts. Each merged bundle rewrites it
as its last commit, and the commit text names every rung worse by more than 1
point with its cause, so small steps cannot add up unseen across rewrites. The gate stops on a baseline
more than 10 commits touching `pokesim/` or `packages/` behind main, counted from the commit that last
wrote the file to the head's merge base with origin/main, so a branch's own commits never count.

The gate also plays one game hour of the deep Red, Gold and Crystal fixtures, from `speed-fixtures` in the
data folder, and counts twelve pieces of work: memory decodes, snapshot parts built, observations stored, goal drafts, species
groups the PC rating rated, the times that rating was asked, partner ratings, stand-down tables, walk lists, save descriptions, parses of a stored value and database
commits. For each it also counts how many repeated the one before. It fails when a count is above `tools/ladder/work-limits.json`
and names each limit the counts are now below. It also fails when the work done falls below half its limit:
either the counter no longer sees the work, or the same pull request lowers the limit. Counts do not depend
on how busy the machine is: the count spaces the writes of steps, statistics and goal time by the frames
played, where the app spaces them by seconds. Partner ratings and walk lists are counted on Red only, so
their 0 on Gold and Crystal says nothing. `pokesim/replay/work_count.py` says what counts as the same.

## Bisecting a rung

`python -m pokesim.replay` finds the pull request that made a rung worse. It plays the rung as the
gate does, with each commit's own code and lock, and keeps an action trace of every run.

```sh
uv run --locked python -m pokesim.replay record --rung silver/badges_6 --at main --roms roms --twice
uv run --locked python -m pokesim.replay diverge 171176e main --rung silver/badges_6 --roms roms
uv run --locked python -m pokesim.replay bisect --rung silver/badges_6 --good 171176e --bad main --suspects 344,346 --roms roms
```

`record --twice` checks that the rung plays the same way twice. Two traces whose records differ
only in the time their clock inputs read still pass, since Gen II code from before the frame clock
reads the wall clock. `diverge` names the first record,
the first action and the first goal change where two runs part, each with the goal and position
before it. `bisect` records each end twice, then tests the suspects in merge order, four at a time,
and the parent of the first bad one. When that parent is bad too, it searches the commits between.
`--predicate` is `waste`, `stall` or `both`, and `--stall-key` makes a stall bad only when its
reason names that key.

pyboy-rs stays at this checkout's version for every commit. `--pyboy own` uses each commit's own.
Checkouts and environments are kept in `data/replay-cache`, and runs and reports in
`data/ladder/replay`, since ladders hold private game data. Run a bisect under the heavy load gate.

## Preflight for behaviour changes

CI has no cartridges or private saves, so a pull request that changes bot, planner, policy,
battle, overworld or game loop code runs the ladder gate and every stuck scenario locally before
it merges. Run it once, on the final head after review, from that head's clean checkout:

```sh
uv run --locked --extra dev python tools/preflight.py roms/
```

It plays the gate, then the replays and the tests marked `slow` under the heavy load gate, in
about 20 minutes, and posts the `preflight` commit status on HEAD with the signed-in `gh` account.
CI never runs the slow set. A replay named in `known-failures.txt` in the scenarios folder is a
known failure on `main` and does not fail it. A gate failure, any other replay that fails, raises
or is skipped, or a slow set with a failure or no test passed, does. The run also writes
`data/preflight/<commit>.json`. Pass `--no-post` to try it without a status. A storage, UI,
tooling or docs change passes `--slow-only`, which plays only the slow set.

A refactor of that code runs the same with `--same-play`, which adds two checks against the commit of `main`
the branch starts from:

- 9 rungs of both generations play at both commits. It fails on the first thing the bot saw, decided or pressed
  that differs, and prints where. The gate and the replays wait for this.
- Every number of the ladder gate's 65 rungs on each of the three seeds equals that commit's, better or worse, and
  no work count is higher. The gate reads the newest whole report whose commit has the same play code, and plays
  that commit first when there is none, which takes about 10 minutes more.

An unexplained difference blocks the refactor, and a wanted change of play goes in its own pull request.

Every pull request merges through the same tool once CI passes:

```sh
uv run --locked --extra dev python tools/preflight.py merge <pull request>
```

It squash-merges the pull request's head, pinned so a later push is refused, with its title and
number as the subject and its description as the body. It refuses a head without a passing report
and a passing slow set, except for a change of only pages, which needs no preflight. It also runs `tools/release.py check-gates --event pull_request --rerun` on
the head's own CI runs, the gate that tag, publish and deploy also run. Only the newest run of each
workflow counts, so a draft run that skipped jobs never does once a later run exists. A job that got no runner is
rerun once, and a job that ran and failed refuses the merge at once with its first FAILED line.

## Live soak before a deploy

`tools/live_soak.py` plays copies of the live adventures with the real Manager and workers. `prepare`
turns a cold backup of the app data into inputs: the running adventures, plus one post-game rung for
each game with a full PC and 30 League gifts waiting. Notifications, trades and stopped adventures are
dropped from the copy, and the inputs are hashed before and after each run, so a run never changes them.

```sh
uv run --locked python tools/live_soak.py fetch HOST APP_FOLDER
uv run --locked python tools/live_soak.py prepare backup.tar.gz --roms roms --ladders data/ladder
uv run --locked python tools/live_soak.py smoke --candidate HEAD --roms roms
uv run --locked python tools/live_soak.py run --candidate HEAD --deployed DEPLOYED_SHA --roms roms
uv run --locked python tools/live_soak.py check HEAD
```

The inputs, runs and reports live in the soak root, `LIVE_SOAK_ROOT`, by default
`~/.local/share/pokesim-live-soak`, never in the checkout. They grow to about 100 GB, so on a machine
with a small system disk set `LIVE_SOAK_ROOT` to a folder on a data drive, or make the default folder a
link to one. `tools/image_trial.py` reads the same root.

`fetch` copies the host's newest backup and its json into `backups` in the soak root under a partial name,
checks the copy's sha256 against the host's, renames it and prints the copy's path. A copy already there under
that name is left as it is: with the host's sha256 fetch prints its path, with another it refuses.

`prepare`, `smoke`, `run` and `fetch` each write an `owner.json` marker in the folder they make (beside the
copy for `fetch`), hold it locked while they run, and then remove older folders of their own kind: they keep the 2 newest smokes, always with the newest
passing one, the 2 newest runs, the 2 newest inputs and the newest backup copy, ordered by the time
inside the marker. A folder stays when it has no marker, another command holds its marker or a file in
it, or a kept run names the inputs or a kept input names the backup. A prune that fails prints one line
and the command goes on.

`smoke` and `run` build each commit from its own archive, refuse a commit whose data schema is older
than the copied data, and take the heavy load lock.

`smoke` is the deploy gate. Every adventure and rung loads its newest save on the candidate, plays 5
game minutes, saves when it is stopped, and loads that save again. Then all of them run at once for one
automatic trade pass, as the app's trade scheduler runs every ten seconds. Every offer is rated for
every other adventure of its owner and no trade starts. It fails on a failed worker or stop, a save
older than the frame the adventure stopped at, a reload older than that save, a trade pass or rating
that raises, an adventure that stops playing after the pass, or an `ERROR` line, a traceback or a
refused save in a worker log. Pass or fail does not depend on the deployed
commit. The report goes to `reports/smoke/<commit>.json` in the soak root, and `tools/deploy_host.sh`
refuses a commit, a rollback included, without a passing one for it or for a commit with the same git
tree.

`run` compares the candidate with the deployed commit for two game hours each, and it is advisory.
`check` prints its result beside the smoke's and never blocks on it. Each adventure is held to the
deployed commit on the same copy, per game hour:

- releases and obtains at most twice the deployed rate, or the deployed rate plus 5
- at least half the deployed rate of real progress, such as badges, Pokédex entries and goals
- reloads at most the deployed count plus 2, and no save reloaded 3 times
- journal and settings growth at most twice the deployed growth
- no species received and released 3 times, and no run of titles repeated 5 times, without progress
- no goal with 10 catches in a row that keep no better copy, by DV rank, and no new Pokédex entry
- release counts, such as a rarer copy pushed out by a newer one, at most the deployed count on the
  same copy, and none when the deployed run failed

Its report goes to `reports/<commit>.json` in the soak root. `rejudge` scores a finished run again.

## Build identity and packages

`/api/state` includes `build.version`, `build.revision`, and `build.dirty`. Source checkouts report their Git revision and whether the tree is dirty.
Wheels, source distributions, and desktop bundles retain a build-time identity.
A missing revision or unknown dirty state is represented as `null`.

```sh
uv build
uv run --locked python tools/check_install.py package
```

For source container builds, supply the reviewed revision explicitly:

```sh
POKESIM_REVISION=$(git rev-parse HEAD) docker compose -f compose.yaml -f compose.build.yaml build
```

The release workflow supplies the revision automatically. Containers report an unknown
dirty state because a revision argument alone cannot prove a clean build context.
The package check verifies embedded version metadata and required runtime resources.

## Distribution installation checks

On Linux, build both packages and install the wheel in a fresh temporary environment:

```sh
uv build
uv run --locked python tools/check_install.py package
uv run --locked python tools/check_install.py installed-wheel
```

The wheel check runs outside the repository and resolves the wheel's declared
dependencies. It tests the installed launcher, setup assets, duplicate launch, and
protected shutdown. It needs uv and access to the package index.

Native runtime checks use the demonstration ROM bundled with PyBoy RS and verified reference data. They do not
validate Pokémon cartridge playback on that platform.

For an isolated server installation test:

```sh
docker build -t pokesim:check .
uv run --locked python tools/check_container.py compose pokesim:check
```

The test creates a uniquely named Compose project, disposable named volume, and
random localhost port. It uses only the bundled demo ROM, downloads verified reference
data, checks HTTP health, stops cleanly, verifies saved checkpoint hashes, and
restarts from a checkpoint. It removes only its test project and volume afterward.
It does not touch an existing adventure or establish autonomous campaign progress.

## Publishing a complete release

Follow the [publishing guide](publishing.md) for the current draft-release workflow,
required installation matrix, artifact verification, and recovery after a failed
run. Python packages, the Linux amd64 and arm64 image, and versioned configuration downloads
are the supported release artifacts. Standalone desktop bundles are excluded.

Publication does not upgrade any deployment. Verify downloads anonymously and
review the exact source revision before announcing a completed release.
