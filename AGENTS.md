# Project rules

## Project identity

All agents and automation acting on the owner's behalf must use only this
identity for this project:

- GitHub account and Git author/committer name: `afk-sapien`
- Git author/committer email: `327645577+afk-sapien@users.noreply.github.com`

Never use a work account, a work email, another saved login, or an agent's
suggested co-author identity for this work. This applies to commits, tags,
co-author and sign-off trailers, pull requests, merges, releases, issues,
comments, package publication, and other authenticated project operations.
Preserve legitimate third-party attribution in upstream code and history.

### Every checkout, clone, and worktree

These rules also apply to temporary clones, isolated checkouts, worktrees,
subprojects, and delegated work, regardless of their filesystem location.
A fresh clone does not inherit the source checkout's local Git configuration.
Before creating commits or tags in each checkout, set repository-local values:

```sh
git config --local user.name afk-sapien
git config --local user.email 327645577+afk-sapien@users.noreply.github.com
git config --local user.useConfigOnly true
```

Verify the effective identity with both `git var GIT_AUTHOR_IDENT` and
`git var GIT_COMMITTER_IDENT`. Both must have the exact name and email above.
Check for environment variables, command options, and worktree configuration
that override local settings. Recheck after changing checkouts or execution
environments. Do not change global Git identity or the global active login.
Other projects may intentionally use a different account.

### Authentication and publication

Git authorship and service authentication are separate checks. Before any
authenticated project operation, verify the actual account used by that CLI,
connector, browser, credential helper, or API client is `afk-sapien`. For GitHub
CLI, `gh api user --jq .login` must return `afk-sapien`. Ensure Git pushes use
that same verified account. A repository URL, a successful push, or a
`github.account` setting alone does not prove the effective identity.
Use credentials scoped to this repository or operation. Never print tokens.

If the required account is unavailable or either identity check fails, stop
the authenticated or history-writing operation and report the mismatch.
Never fall back to another saved account or bypass a project identity guard.

Before pushing, inspect every new commit's author, committer, and attribution
trailers. Before merging or publishing, inspect the final merge or squash
message and tag attribution too. Correct unintended identities before they
become public. Pass these rules explicitly to delegated agents and temporary
checkouts that might not load this file automatically.

## Project conventions

- Never use em dashes or semicolons in authored output.
- Comment only on a non-obvious reason or a hardware or game fact the code cannot show. No history, no restating the code, no justifying a workaround. If a rule can be a test or a check, make it one.
- `tools/code_checks.py` fails in CI on new copied code, a new or more complicated function and a new or longer comment block. `tools/code-limits.json` and the import list in `pyproject.toml` hold what was there before and only shrink. A split may add functions that together take no more than the listed ones gave up. After removing some, run it with `--write`. A fix or feature that touches a listed function leaves it simpler in the same PR when that is cheap.
- Pull requests do not edit `CHANGELOG.md`. Say in the description what a user sees. The release pull request writes the version's changelog section from the pull requests merged since the last tag, as [the release guide](docs/publishing.md#the-changelog) says.

## pokecore

- `pokecore` lives in `packages/pokecore` as a uv workspace member. A checkout, the dev instance and the container build all run that source, so a change there is live on the next sync.
- pip users and other projects get pokecore only from a pokecore release. `tools/release.py check-pins` fails when the URL pin in `pyproject.toml` names another version than `packages/pokecore`, so bump the member version and cut its release with the PokeSim release that ships the change. `pokecore-release.yml` publishes it as `pokecore-v<version>` and `tools/release.py pin-pokecore` moves the pin, as [the release guide](docs/publishing.md#pokecore-releases) says.
- Run its suite from `packages/pokecore` with `uv run pytest -q`. It keeps its own ruff settings, at the root's ruff version.

## Local runs

- All local PokeSim work shares `pokesim.slice`, capped at 12 cores and 22G. Install the slices once per machine with `sh tools/local_sims.sh install`.
- Run one heavy job at a time under `tools/load_gate.sh`, at most `pytest -n 5`. A worker of the full suite takes about 1.3G on average, the largest 1.8G, so the 12 that `pyproject.toml` sets for CI run out of the slice's memory here. The gate runs every command at nice 10 or lower priority, in `pokesim-tests.slice` (8G and 1G of swap), whose CPU weight beats the sims. The nightly suite, the soak and the overnight watch run in the same slice. Start a whole suite through `tools/test_workers.sh`, which picks the workers from the free memory and runs nothing when two do not fit. Each command gets a systemd scope of its own, which the gate stops when the command ends, so nothing the command started outlives it. To end a gated run from outside, such as on low memory, set `POKESIM_LOAD_GATE_SCOPE` to a prefix of your own and run `systemctl --user stop 'PREFIX-*.scope'`. A signal to a process group misses a command under `timeout`. A job started under a `MemoryMax` of its own waits in the gate until that much memory is available, and fails with exit 69 after 30 minutes. `POKESIM_LOAD_GATE_MEMORY` sets the figure in MB, or no wait when empty.
- Every analysis or search script you start, such as a report over run output or a search through a log, runs under a memory cap of its own: `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 <command>`. Over the cap the kernel ends that script alone, where an uncapped one can bring a global out-of-memory kill that takes other work with it. Such a script reads its input as a stream, one line or one run file at a time, and never holds a whole run set or a large log in memory. A Python string takes up to 4 bytes a character, so a 4 GB file read whole can need 16 GB.
- Run locally only lint and the test files you touched, never the full suite or all browser tests. CI runs those, and for a change of only pages just lint, the web checks, the browser tests and the container build. A red run on main is fixed before the next release.
- Never test a commit that is about to change. A PR gets one preflight, on its final head, after review. A change of only pages needs none.
- The lead's own read and pictures review a web-only change. Outside review is for data, accounts, saves, deploy tooling and bot behaviour.
- A web-only change goes live with `tools/push_static.sh`. Any other deploy needs a 10 minute image trial, a public release 30.
- A test run ends by itself and prints what it was running when no test or private replay finishes for 15 minutes or when it runs 60 (`--stall-minutes`, `--wall-minutes`, 0 for no limit). One test has no limit of its own. A crashed worker is not replaced, so a segfault ends the run with its crash text.
- Tests marked `slow` skip unless `POKESIM_SLOW_TESTS=1`, and CI never sets it. The local nightly sets it and runs the whole suite with the private replays on a fresh origin/main. Preflight runs the slow set, about a minute, and `tools/preflight.py merge <n>` refuses a head without a passing one, unless it changes only pages.
- Tests of a host tool that runs only on Linux carry the `linux_host` marker and skip on macOS and Windows. These tools are `deploy_host.sh`, `push_static.sh`, `nightly_tests.sh`, `load_gate.sh`, `local_sims.sh`, `install_watch.sh`, the alert and overnight watches, `image_trial.py`, `preflight.py`, `fresh_pass.py`, `live_soak.py`, `host_backups.py` and `nightly_soak.py`. On Linux such a test may carry no skip of its own, so a missing command fails it there.
- Install the local nightly once per machine with `bash tools/nightly_tests.sh install`, then `systemctl --user daemon-reload && systemctl --user enable --now pokesim-nightly.timer`. It runs at 02:00 in `pokesim-tests.slice` and waits for the heavy lock when another heavy job holds it. It and the overnight watch also wait while a deploy holds the lock file `deploy` beside it (`tools/load_gate.sh after-deploy`), so a deploy script takes that lock first. The first line of `~/.local/state/pokesim-nightly/<date>.txt` says whether anything beyond the known replay failures failed.
- The same install writes `pokesim-soak.timer`, which plays the deep postgame fixtures at 04:00, after the overnight watch, and adds ` | SOAK <what it found>` to that line (`docs/design/nightly-soak.md`). Enable it with `systemctl --user enable --now pokesim-soak.timer`.
- A new failure, a red main, a soak trip, a broken run or a timeout hands that line to `POKESIM_NIGHTLY_NOTIFY_COMMAND` from the nightly settings file. A night with only the known failures sends nothing. Turn the nightly off with `systemctl --user disable --now pokesim-nightly.timer`, and the soak with `systemctl --user disable --now pokesim-soak.timer`.
- Once CI passes, merge with `uv run --locked --extra dev python tools/preflight.py merge <n>`. It squash-merges the pull request's head, pinned, with its description as the body, and only when that head passed the preflight it needs and its CI runs pass `tools/release.py check-gates`, which reruns a job that got no runner once. Start the next PR while CI runs, on top of the first one when it depends on it.
- After a test module's run time changes a lot, rewrite `tests/durations.json` with `python tools/record_durations.py` from the JUnit reports a CI run uploads, so the browser and Windows shards stay balanced.
- A behaviour PR, one that changes bot, planner, policy, strategy, battle, overworld or game loop code, runs `uv run --locked --extra dev python tools/preflight.py <cartridge folder>` once per bundle, never per push. It plays the ladder gate, every private replay and the slow set in about 20 minutes, and posts the `preflight` commit status. A refactor of that code needs nothing more: its games may play a little differently, and simpler code is worth that. Any other change that is not only pages passes `--slow-only`, which plays only the slow set.
- A replay that also fails on main goes into `known-failures.txt` in the scenarios folder once, and the work goes on. Do not rerun it to prove it.
- Every release runs `tools/stage_ladder.py gate` before the release soak, and a release with a gate failure does not ship. The gate takes the load gate's heavy lock on its own, so never wrap it in a `flock` of those lock files or a script that takes them. A gate inside its own lock waits forever.
- A push to `main` runs no Apple Silicon job (`macos-15`). Every public release needs them green on its exact commit, so start `python-install.yml` from a temporary branch at the release commit right after the release merge, as [the release guide](docs/publishing.md) shows. `tools/release.py check-gates` stops without that run, or a nightly one, on the commit.
- Every public release also runs `uv run --locked --extra acceleration python tools/fresh_pass.py <cartridge folder> <new folder outside the checkout>` once on the release commit. It plays 44 whole games in about 31 minutes, prints the stalls per goal and fails when a game gives up. It takes the heavy lock on its own too.
- Run every long local job in the background under `timeout`, and look at it when it runs past twice its usual time. A full gate plays every rung on 3 seeds and takes about 10 minutes, so run it under `timeout 30m`. A job at 0% CPU for that long is stuck, so report it.
- For a behavior change, the gate replaces long full-sim batches. Run full-sim batches only when the change targets late-game play the 30 game minutes from each rung cannot reach.
- The gate baseline is the tracked `tools/ladder/gate-baseline.json`. It moves only in a pull request that names the behaviour change that justifies it. Each merged bundle rewrites it with `--write-baseline` as its last commit, and that commit's text names every rung worse by more than 1 point with its cause. The gate stops on a baseline more than 10 commits touching `pokesim/` or `packages/` behind main, and preflight says it is due from the 8th on.
- The same gate counts the work a game hour does and repeats on the deep Red, Gold and Crystal fixtures, and fails more than 3% above `tools/ladder/work-limits.json` or when the work done falls below half of it. A smaller rise is only reported and never moves the limit. A pull request that saves work lowers its limits in the same pull request. Raising one needs a named reason and a reviewer's yes there.
- A deploy needs a passing `tools/live_soak.py smoke --candidate <commit>`. It boots every soak save, plays 5 game minutes, saves, reloads and fails on any error log line, in about 3 minutes under the heavy lock. The two game hour `run` comparison only reports and never blocks a deploy.
- Stage a deploy's trial apps, smoke runs, inputs and backup copies in one deploy staging folder outside the checkout, and empty it before the next deploy starts. Never make a new dated or lettered folder for each deploy. `tools/deploy_host.sh` keeps the 2 newest backups on the host and the 3 newest older ones in `BACKUP_COPIES`, a folder on this machine's data drive. Run it with `--check-space` before the backup, smoke and trial. Files a container wrote belong to its user, so empty the folder with `docker run --rm -v <staging folder>:/w alpine sh -c 'rm -rf /w/* /w/.[!.]*'`.
- The hosted app is for viewing and playing. Tests, soaks and temporary sims, such as fresh games for a stall hunt, run locally, never on the hosted app.
- A temporary sim runs as one long-lived local app with its own data root, outside the checkout and the live soak root, in `pokesim-sims.slice` (12G), started with `sh tools/local_sims.sh start <unit> <env> <code> <data> <port> <revision>`. That runs it at nice 19 with `AUTH=none` on 127.0.0.1. Turn auto trading off for each adventure and add no notification integration. Soaks and pytest stay the one heavy job and win the CPU.
- Test scratch, such as copied saves, end-to-end runs and extra worktrees, goes in one folder per task outside the checkout, named for its branch or question. Large run data never lives in the checkout: the live soak root, `LIVE_SOAK_ROOT` (by default `~/.local/share/pokesim-live-soak`, see [testing](docs/testing.md#live-soak-before-a-deploy)), image trial copies, copied saves and long run logs. Create new worktrees and test scratch on the drive that holds the live soak root (`readlink -f` shows it), never on a small system disk. `/dev/shm` is RAM, so keep only what a running job reads there. The agent that made a folder removes it when its pull request merges or its question is answered. Copy any result that exists nowhere else, such as a measure file, into the pull request text or a results folder first. The load gate prints `/dev/shm` use when memory is low.

## Gen 1 vs Gen 2 parity

- A new field in the live state, statistics or activity ledger payload must be filled for Red, Blue and Yellow and for Gold, Silver and Crystal.
- If one generation leaves it out on purpose, add its key path to `ALLOWED` in `tests/test_generation_parity.py` with a one-line reason.
- That test fails when one generation fills a field that the other sends as missing, None or empty.
