# Nightly postgame soak

Status: proposal, 2026-11-29. No behaviour change. Every fact below was checked on main at cb08dcb0, and every `file:line` is on that commit. The numbers in section 2 were measured on the test machine the same day.

Live workers spend about 99% of their time in the postgame, thousands of game hours deep. The PR gate plays each rung for one or two game hours from a few saves, and nothing plays the deep saves for longer. So the fifth counter, `quiet_unclimbed`, cannot count in the gate at all: its first count needs one run longer than the quiet limit plus one rung interval. This note proposes a soak that plays the six deep postgame fixtures every night after the nightly suite, outside the PR path, and fails the night on any of the five invariant classes, a fatal error or a dead child. It yields the load gate to any heavy run that waits, a preflight first among them. A two-adventure trade soak comes later, with system 3.

## 1. The facts, checked

| # | Fact | Evidence |
|---|---|---|
| 1 | The 02:00 timer runs `nightly_tests.sh run`, which moves the nightly clone to main and runs `suite` from it. The service runs at `Nice=10` in `pokesim-tests.slice` with `TimeoutStartSec=4h`, and `OnFailure` runs `notify`, which hands the first line of `<date>.txt` to the notify command | `tools/nightly_tests.sh:77-91`, `:110`, `:124-135`, `:152` |
| 2 | The suite takes the heavy lock through `load_gate.sh heavy`, with 3 hours for the wait and the tests and 2 hours for the tests alone, at `-n 6`. So at least 1 hour of the service's 4 is left after the longest suite | `tools/nightly_tests.sh:184-185` |
| 3 | The verdict is the first line of `<date>.txt`. A red main adds ` \| RED MAIN <what>`, and a broken run still writes a verdict through `broke`. The newest 30 `.txt` and `.log` files are kept | `tools/nightly_tests.sh:51-58`, `:228-238` |
| 4 | `install` writes the three units and enables nothing. On the test machine today only the alerts timer and the owner's overnight timer are installed, so the soak runs from the first night the owner enables the nightly timer | `tools/nightly_tests.sh:111-118`, `systemctl --user list-timers` |
| 5 | A heavy run takes `heavy` and then `slot1` to `slot5` with blocking `flock`, so its wait shows in `/proc/locks` as a `->` line on the `heavy` file. A `pytest` run polls the slots with `flock -n` every 5 seconds and never shows as a waiter. Every gated command runs at nice 10 | `tools/load_gate.sh:10-16`, `:38-52` |
| 6 | Preflight takes the heavy lock twice, the gate through `stage_ladder.py` and then the replays through `load_gate.sh heavy` | `tools/preflight.py:155-170`, `tools/stage_ladder.py:632-633` |
| 7 | The overnight watch at 03:30 waits at most 1200 seconds for the heavy lock with `flock -w`, then fails. Today's suite does not yield, so a suite that holds the lock past 03:50 already fails the watch | `tools/overnight_watch.sh:37`, `:80-84` |
| 8 | `profile-simulation run` plays a private copy of a fixture through `SimulationRuntime` headless at speed 0, seed 12345, to an exact frame budget. It stops at 300 wall seconds and reports no invariants | `pokesim/replay/profile_simulation.py:71-221`, `:86`, `:189` |
| 9 | Each worker keeps its counters on `emu.invariants`, and `report()` gives each counter's worst value, the longest quiet stretch and climb, and the classes that tripped | `pokesim/emulator.py:130`, `pokesim/gen2/emulator.py:202`, `pokesim/invariants.py:393-408` |
| 10 | The runtime's `pause` command sets `paused`, and both frame loops then sleep with no frame and no decision, while keeping the watchdog's activity time fresh. `resume` clears it. The 600 second stuck guard counts frames, not wall seconds | `pokesim/runtime/emulator.py:505-524`, `pokesim/emulator.py:1029-1034`, `pokesim/gen2/emulator.py:1040-1044`, `pokesim/runtime/emulator.py:100`, `pokesim/runtime/settings.py:76` |
| 11 | A quiet stretch lives in memory and starts again in a new process. So a child must play more than `QUIET_LIMIT` plus `RUNG_INTERVAL`, 204 game minutes, in one process before `quiet_unclimbed` can count | `pokesim/invariants.py:36-37`, `:108-193` |
| 12 | The private data folder holds six deep fixtures in `speed-fixtures`, 937 MB in all: Red 17,136 game hours, Blue 13,199, Yellow 6,583, Gold 6,873, Silver 7,170 and Crystal 6,680 | `fixture.json` `start_frame` of each |
| 13 | The deep Gold fixture's own `game-data` folder fails Gen II verification on this tree, so a Gen II child needs the Gen II game data the suite uses | `pokesim/gen2/data.py:467-469`, a run on 2026-11-29 |
| 14 | The fixtures' databases already hold `stall_truth` rows at or past their start frame: Gold 49, Crystal 82, Red 3, Silver 2. So a child's new rows are the ones whose `id` is above the copy's highest `id` at its start, not the ones past a frame | `pokesim/state/schema.py:80-86`, read-only counts on 2026-11-29 |

## 2. Measured on the test machine

All six deep fixtures at once, each in its own `profile-simulation run` process, under `load_gate.sh heavy` at nice 10, with the copies on a RAM disk. A scratch wrapper read `emu.invariants.report()` and the peak resident memory before the runtime closed, took the Gen II game data from the suite's folder (fact 13), and for the long run stretched the 300 second deadline. The tree was #808's head, the same tree as cb08dcb0. The machine has 8 cores and 16 threads.

| Fixture | Wall seconds, 8 game hours | Game hours per real hour | Peak memory | Worst quiet stretch | Worst climb to progress | Trips |
|---|---|---|---|---|---|---|
| Red | 250.3 | 115.1 | 179 MB | 13.8 game minutes | none | none |
| Blue | 258.3 | 111.5 | 178 MB | 24.1 | none | none |
| Yellow | 259.6 | 110.9 | 203 MB | 16.1 | 4.8 | none |
| Gold | 402.7 | 71.5 | 171 MB | 17.6 | 3.2 | none |
| Silver | 349.4 | 82.4 | 167 MB | 15.6 | none | none |
| Crystal | 300.9 | 95.7 | 175 MB | 15.3 | none | none |

1. **Throughput.** The 48 game hours took 403.8 seconds of wall time, 428 game hours per real hour for the batch. Gold bounds the batch, and while all six ran they played 587 game hours per real hour together. Each child's thread CPU matched its wall within 0.2 seconds, so the six did not slow each other. The 1 game hour run before it agrees: Red 109 and Gold 70.2 game hours per real hour, 52.2 seconds for the batch.
2. **Load and memory.** The peak 1 minute load was 7.42. Available memory went from 22,386 MB to a low of 20,376 MB, so the run took about 2,010 MB, the copies' 1,049 MB on the RAM disk included. The six children's peak memory adds up to 1,073 MB. Each started in under 1 second.
3. **Copies.** The six copies peaked at 1,049 MB, against 937 MB of fixtures.
4. **Counters.** No class tripped, no child had a fatal error, and no child added a `stall_truth` row. `quiet_unclimbed` stayed at 0, and no quiet stretch went past 24.1 game minutes, so these saves count nothing on today's code until a real stall.

## 3. The soak

1. **Where.** A `soak` step at the end of `suite` in `nightly_tests.sh`, in the same service, so it rides the 02:00 timer and the `OnFailure` notify as they are. It runs a new `nightly_soak.py` in the tools folder from the nightly clone with the clone's own environment, as the suite does. It cannot reuse `profile-simulation run`, which stops at 300 seconds (fact 8).
2. **Inputs.** Every folder with a `fixture.json` under `POKESIM_NIGHTLY_SOAK`, by default `speed-fixtures` in the private data folder. A Gen II child loads the Gen II game data from the suite's `GEN2_DATA_DIR` (fact 13). No fixture breaks the night, as a missing ROM folder does today, so a soak that cannot run never reads as a clean one.
3. **A fresh copy each night.** Each child copies its fixture's adventure to a temporary folder and plays from the fixture's start at seed 12345, as `profile-simulation run` does. Every night starts from the same place, so two nights differ only by the code, and a failing night replays the next day with the same command. Red, Blue and Yellow replay frame exact on an unchanged commit. Gold, Silver and Crystal do not, since their save holds the cartridge clock.
4. **Children.** One process per fixture, all six at once, each with its own `SimulationRuntime`, under `nice 10` and the tests slice the service already runs in. Each plays 24 game hours (5,184,000 frames). At the measured rates Gold, the slowest, needs about 20 minutes for that, and the batch's wall is Gold's. A child reports its frames, its wall and paused seconds, its peak memory, `emu.invariants.report()`, the `stall_truth` rows it added by kind (fact 14), and any fatal error.
5. **The lock and the yield.** The soak takes `heavy` and the five slots itself, in the load gate's order, since it has to let go in the middle of a run and `load_gate.sh` cannot. Every 10 seconds it reads `/proc/locks`. When any run waits on `heavy` (a preflight, the overnight watch or an agent's replay batch), it sends each child `pause`, lets go of the six locks, and waits until `heavy` has been free with no waiter for 60 seconds, so a preflight's second take finds it free. Then it takes the locks again and sends `resume`. A paused child holds its memory, 1,073 MB for all six as measured, and plays no frame, so no counter moves while it waits (fact 10).
6. **Floors.** It stops every child when available memory falls under 2 GB, as `memguard.sh` does for agent runs, and it does not start with less than 2.1 GB free on the copies' disk, twice the measured peak of the copies.
7. **The wall limit.** 45 minutes from the first take of the lock, paused time included, which fits the hour that is left after the longest suite (fact 2). A child that has not played its budget by then is stopped and reported as short.

## 4. The verdict

The soak fails the night, and the service exits nonzero, on any of these.

1. Any of the five classes tripped in a child: `pc_churn`, `goal_flap`, `task_repeat` (with its held time and the trade phases), `unknown_screen`, `quiet_unclimbed`. The limits are `LIMITS` in `invariants.py` as they stand, the same the gate and the replays use, so the soak moves no limit and has none of its own. `quiet_unclimbed` is 0, so a stall that climbed no rung within one interval fails the night.
2. A fatal error in a child, or a child that exits before its budget or is killed.
3. A broken soak: no fixture, a fixture that does not load, a floor hit, or the soak itself failing.

A short night, stopped by the wall limit after a long yield, does not fail. It is reported with the game hours each child played, and the counters it played still count.

The first line of `<date>.txt` gains ` | SOAK <class> <fixture>` for each failure, after ` | RED MAIN` when both apply, ` | SOAK BROKE <why>` for a broken soak and ` | SOAK SHORT <played> of <budget> game hours` for a short one. A clean soak adds nothing. `<date>-soak.json` holds every child's report and is kept with the newest 30 nights, as the `.txt` and `.log` files are. For each child that tripped, the newest autosave before the trip and its metadata are kept in `<date>-soak/<fixture>/`, so the trip replays from there.

## 5. What the soak does not do

1. It is not in the PR path, it takes no baseline, and it adds no seed and no longer run to the gate.
2. It plays no Manager, no web app and no trade. The two-adventure trade soak waits for system 3.
3. It does not decide anything for a live worker. A live worker counts the same classes and asks for help named by the class, as it does today.

## 6. Risks

1. The soak holds the five test slots for its wall time, and a `pytest` slot run cannot be seen waiting (fact 5), so an agent's small test run started after the suite waits up to 45 minutes longer than today.
2. The longest run measured is 8 game hours per fixture. 24 game hours from these saves has not been played, so the first nights measure it, and they may fail on `quiet_unclimbed` or another class from today's code. Such a night is the finding, and its limit is not loosened.
3. The fixtures were captured on 2026-11-17. A soak from an old save plays today's code from an old state, which the runtime migrates in its copy. New fixtures are a capture away and replace the old ones by folder.
4. The Gen II children are not frame exact (section 3, item 3), so a Gen II failure may not repeat on the next night's replay. The kept autosave is what makes it replayable.
5. The copies go to the temporary folder's disk. On the test machine that is the root disk, which has about 6 GB free today, so the 2.1 GB floor is close to what is there.

## 7. Steps, for the lead to order

1. `nightly_soak.py` with its tests: the children, the lock and the yield, the floors, the verdict and the report. About 3 hours of agent time.
2. The `soak` step in `nightly_tests.sh`, its verdict suffix and its retention, with the `test_nightly_tests.py` cases. About 1 hour.

## 8. No behaviour change

This PR adds this note and nothing else.
