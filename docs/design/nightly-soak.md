# Nightly postgame soak

Status: accepted on 2026-11-29 with two changes, which sections 3 and 7 now hold: the soak has its own service and timer after the overnight watch, with a 2 hour wall and a budget that fills about 90 minutes of it, and its copies go on the RAM disk. Steps 1 and 2 of section 7 are built. Facts 1 to 14 were checked on main at cb08dcb0, and every `file:line` is on that commit. Section 2 and fact 15 were measured on the test machine the same day.

Live workers spend about 99% of their time in the postgame, thousands of game hours deep. The PR gate plays each rung for one or two game hours from a few saves, and nothing plays the deep saves for longer. So the fifth counter, `quiet_unclimbed`, cannot count in the gate at all: its first count needs one run longer than the quiet limit plus one rung interval. The soak plays the six deep postgame fixtures every night after the overnight watch, outside the PR path, and fails the night on any of the five invariant classes, a fatal error or a dead child. It yields the load gate to any heavy run that waits, a preflight first among them. A two-adventure trade soak comes later, with system 3.

## 1. The facts, checked

| # | Fact | Evidence |
|---|---|---|
| 1 | The 02:00 timer runs `nightly_tests.sh run`, which moves the nightly clone to main and runs `suite` from it. The service runs at `Nice=10` in `pokesim-tests.slice` with `TimeoutStartSec=4h`, and `OnFailure` runs `notify`, which hands the first line of `<date>.txt` to the notify command | `tools/nightly_tests.sh:77-91`, `:110`, `:124-135`, `:152` |
| 2 | The suite takes the heavy lock through `load_gate.sh heavy`, with 3 hours for the wait and the tests and 2 hours for the tests alone, at `-n 6`. So at least 1 hour of the service's 4 is left after the longest suite | `tools/nightly_tests.sh:184-185` |
| 3 | The verdict is the first line of `<date>.txt`. A red main adds ` \| RED MAIN <what>`, checks GitHub would not show before or after the tests add ` \| checks on main not read`, and a broken run still writes a verdict through `broke`. The newest 30 `.txt` and `.log` files are kept | `tools/nightly_tests.sh:51-58`, `:228-238` |
| 4 | `install` writes the three units and enables nothing. On the test machine today only the alerts timer and the owner's overnight timer are installed | `tools/nightly_tests.sh:111-118`, `systemctl --user list-timers` |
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
| 15 | The overnight watch ran 31 times from 2026-10-28 to 2026-11-29. It started between 03:30:00 and 03:30:49 and ended at 03:49:34 at the latest | its service journal on the test machine, read on 2026-11-29 |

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

1. **Where.** A `soak` mode of `nightly_tests.sh`, run by its own service and timer, apart from the suite's. The timer starts it at 04:00: the overnight watch starts at 03:30 and ended at 03:49:34 at the latest (fact 15), so it has ten minutes to spare. The mode runs `nightly_soak.py` in the tools folder from the nightly clone at main with the clone's own environment, as the suite does, and its service keeps the suite's slice, `Nice=10` and `OnFailure` notify. The suite holds the nightly lock until it has written its verdict, so the mode waits up to 60 minutes for that lock before it moves the clone, and a suite that still runs then breaks the night. The service's `TimeoutStartSec=4h30min` covers that wait, the soak's own 60 minutes for its first take, the 2 hour wall and the reports, and its `TimeoutStopSec=5min` covers the children's 120 seconds. It cannot reuse `profile-simulation run`, which stops at 300 seconds (fact 8).
2. **Inputs.** Every folder with a `fixture.json` under `POKESIM_NIGHTLY_SOAK`, by default `speed-fixtures` in the private data folder. A Gen II child takes the Gen II game data from the suite's `GEN2_DATA_DIR` (fact 13). No fixture breaks the night, as a missing ROM folder does today, so a soak that cannot run never reads as a clean one.
3. **A fresh copy each night.** Each child copies its fixture's adventure and plays from the fixture's start at seed 12345, as `profile-simulation run` does. A Gen II child also copies the fixture's game data and puts the suite's Gen II data in that copy. The copies go to the RAM disk, `/dev/shm`, when it is writable, and to the temporary folder otherwise, since the test machine's root disk is nearly full. Every night starts from the same place, so two nights differ only by the code, and a failing night replays the next day with the same command. Red, Blue and Yellow replay frame exact on an unchanged commit. Gold, Silver and Crystal do not, since their save holds the cartridge clock.
4. **Children and their budget.** One process per fixture, all at once, each with its own `SimulationRuntime`, under nice 10 and the tests slice. Each plays the whole game hours that its game's measured rate fills in 90 minutes. A game with no measured rate takes the slowest, Gold's. With no yield the night plays for about 90 minutes.

   A game's rate is its slowest fixture's, from whole soak nights with all ten fixtures playing at once: the slower of 2026-12-18 and 2026-12-19, game hours over wall seconds less paused seconds. A 400 second sample on 2026-12-17 read 97.5 for Gold, but the Gold deep fixture plays slower later in its run, and on 2026-12-19 it reached 143.25 of 146 game hours by the wall limit.

   | Game | Slowest fixture | Game hours per real hour | Budget, game hours | Frames | Minutes at that rate |
   |---|---|---|---|---|---|
   | Red | hosted Red | 90.7 | 136 | 29,376,000 | 90.0 |
   | Blue | deep Blue | 95.0 | 142 | 30,672,000 | 89.7 |
   | Yellow | deep Yellow | 92.7 | 139 | 30,024,000 | 90.0 |
   | Gold | deep Gold | 70.1 | 105 | 22,680,000 | 89.9 |
   | Silver | deep Silver | 73.1 | 109 | 23,544,000 | 89.5 |
   | Crystal | deep Crystal | 75.0 | 112 | 24,192,000 | 89.6 |

   That is 1,205 game hours a night over the ten fixtures. A child reports its frames, its game hours, its wall and paused seconds, its peak memory, `emu.invariants.report()`, the `stall_truth` rows it added by kind (fact 14), any fatal error and the signals it got.
5. **The lock and the yield.** The soak takes `heavy` and the five slots itself, in the load gate's order, since it has to let go in the middle of a run and `load_gate.sh` cannot. It never blocks on a lock, so it never shows as a waiter. Every 2 seconds it reads `/proc/locks`. When any run waits on `heavy` (a preflight, the overnight watch or an agent's replay batch), it sends each child `SIGUSR1`, which queues the runtime's `pause`, and lets go of the six locks. It takes them back once `heavy` has had no holder and no waiter for 60 seconds, so a preflight's second take finds it free. It keeps the locks it has while a slot is still busy, and lets go of all of them again if a heavy run comes before it holds the six. Once it holds them it sends `SIGUSR2`, which queues `resume`. A paused child holds its memory, 1,073 MB for all six as measured, and plays no frame, so no counter moves while it waits (fact 10). The soak waits at most 60 minutes for its first take.
6. **Floors.** Every 2 seconds it reads the available memory, and when it falls under 2 GB it kills every child, as `memguard.sh` stops agent runs. It does not start with less than 4 GB available, the floor plus the 2,010 MB a night took (section 2), or with less than 5,734 MB free on the copies' disk, twice the measured peak of the copies. The 48 game hour run of section 2 peaked at 1,049 MB, and the first full night of 878 game hours at 2,867 MB, so the floor is twice the full night.
7. **The wall limit.** 2 hours from the first take of the lock, paused time included, so a night that takes the lock at 04:00 ends by about 06:00, with 30 minutes for yields. A child that has not played its budget by then gets `SIGTERM`, which stops its runtime, and 120 seconds to write its report before it is killed. Such a night is short.
8. **A stop from outside.** `SIGTERM` or `SIGINT` to the soak, as a service stop sends, stops every child the same way and breaks the night.

## 4. The verdict

The soak fails the night, and its service exits nonzero, on any of these.

1. Any class of `invariants.py` tripped in a child: `pc_churn`, `goal_flap`, `task_repeat` (with its held time and the trade phases), `back_outs` (with the classes of its window), `quiet_unclimbed`, `pick_repeat`, `egg_behind`, and `idle_finished`, a finished adventure with nothing to do for more than 10 game minutes in one stretch. The limits are `LIMITS` in `invariants.py` as they stand, the same the gate and the replays use, so the soak moves no limit and has none of its own. `quiet_unclimbed` is 0, so a stall that climbed no rung within one interval fails the night.
2. A fatal error in a child, or a child that exits before its budget, exits nonzero or is killed.
3. A broken soak: no fixture, a fixture that does not load, a floor hit, the first take timing out, a stop from outside, or the soak itself failing.

A short night, stopped by the wall limit after a long yield, does not fail. It is reported with the game hours the children played, and the counters it played still count.

The soak's one line on stdout is what the verdict line gains: ` | SOAK <class> <fixture>` for each class a child tripped, ` | SOAK fatal_error <fixture>` and ` | SOAK died <fixture>` for the second kind, ` | SOAK BROKE <why>` for a broken soak, ` | SOAK no network, not played (<why>)` for a soak whose clone could not fetch or sync for lack of network, and ` | SOAK SHORT <played> of <budget> game hours` for a short one. After those comes ` | SOAK report finished <fixture> <picks> <method>` for a child whose pick_repeat count passed its limit while the planner found the adventure finished (`Invariants.reported`, docs/design/finished-adventures.md section 2.e), which fails nothing and sets no exit code. A pick_repeat count past its limit otherwise trips like any class. A clean soak adds nothing. The soak mode appends it to the first line of `<date>.txt`, after ` | RED MAIN` when both apply, or writes that line as `nightly <date> <sha7>: no suite verdict` when the suite wrote none. It adds a line `soak: <date>-soak.json at <sha7>, log <date>-soak/soak.log`, and a second soak on the same day replaces the first one's part. A soak that exits with no verdict, or with a code other than 0 or 1, is a broken soak. `<date>-soak.json` holds the commit, the start, the first take and the end, the paused seconds and each yield, the lowest available memory, the peak load, the copies' peak, the budgets, every child's report and the verdict. For each class a child tripped, the newest autosave played at or before the trip and its metadata are kept in `<date>-soak/<fixture>/`, so the trip replays from there. The newest 30 nights of both are kept, as the `.txt` and `.log` files are.

## 5. What the soak does not do

1. It is not in the PR path, it takes no baseline, and it adds no seed and no longer run to the gate.
2. It plays no Manager, no web app and no trade. The two-adventure trade soak waits for system 3.
3. It does not decide anything for a live worker. A live worker counts the same classes and asks for help named by the class, as it does today.

## 6. Risks

1. The soak holds the five test slots for up to 2 hours from 04:00, and a `pytest` slot run cannot be seen waiting (fact 5), so an agent's small test run in that window waits for the soak.
2. The longest run measured is 8 game hours per fixture. 107 to 172 game hours from these saves have not been played, so the finding run of section 7 measures them before the timer is enabled. It may trip `quiet_unclimbed` or another class on today's code. Such a trip is the finding, and its limit is not loosened.
3. The fixtures were captured on 2026-11-17. A soak from an old save plays today's code from an old state, which the runtime migrates in its copy. New fixtures are a capture away and replace the old ones by folder.
4. The Gen II children are not frame exact (section 3, item 3), so a Gen II failure may not repeat on the next night's replay. The kept autosave is what makes it replayable.
5. The copies on the RAM disk count against available memory, about 1 GB of the 2,010 MB a night took. A night that starts just over the 4 GB start floor and meets other load can still end at the 2 GB floor, as a broken night.

## 7. Steps

1. `nightly_soak.py` with its tests: the children, the lock and the yield, the floors, the wall limit, the verdict and the report. Built.
2. The `soak` mode in `nightly_tests.sh`, with its own service and a timer at 04:00 that `install` writes and enables nothing, the verdict suffix on `<date>.txt` and the retention of the newest 30 `<date>-soak.json` files and `<date>-soak` folders, with the `test_nightly_tests.py` cases. Built.
3. The finding run: the full budget played once by hand under the heavy lock before the timer is enabled. A class that trips is reported with its fixture and frame.

## 8. What this PR changes

It adds the `soak` mode to `nightly_tests.sh`, with `pokesim-soak.service` and `pokesim-soak.timer` that `install` writes and enables nothing, and the `test_nightly_tests.py` cases. It updates this note and the nightly lines in `AGENTS.md`. No worker, gate or replay code changes, and no timer is enabled.
