# Progress and recovery

Status: proposal, 2026-11-29, revised the same day after the step 3 replay. No behaviour change. Sections 1 to 3, and the parts the revision left alone, were checked on main at 40a7f490. Every `file:line` the revision added is on main at 8ed6d90b. Section 10 lists what the revision changed, and each change says whether it was measured.

Today a run that stops making progress meets 25 guards and clock resets across the workers, the app and the offline runs, with eleven definitions of progress between them. Each guard keeps its own clock and its own idea of what moving means. This note proposes one progress ledger on the PlayClock with two tiers, one recovery ladder that every guard climbs, and a fifth invariant counter that fails a run whose quiet stretch climbs nothing. It says how the ledger is proven in shadow before it may act.

It builds on goal-system.md: section 4 (typed progress events and the stall rule), section 6 (one ladder, liveness, the rewind event) and section 12 (the two-week replay, whose first run held the switch to `net` rows). It keeps the rulings in replayable-bugs.md, so every limit counts PlayClock frames and the one wall-clock check stays liveness.

## 1. The facts, checked

| # | Claim | Verdict | Evidence |
|---|---|---|---|
| 1 | `_check_stall` only alerts and reloads in place once, it never enters `_unstick` | True | `runtime/emulator.py:426-451`. `StallWatch.check` raises the HIGH `stall` event and repeats it every 6 real hours. `capture_due` (`:435`) is true once per quiet stretch, and then it keeps a `quiet` bundle and calls `_reload_in_place` (`:453-468`). Nothing calls `_unstick` |
| 2 | `before-stall.state` is saved by `runtime/capture.py` and never loaded anywhere | Half true | `capture.keep_before` (`runtime/capture.py:27-40`) hard-links the first autosave after progress, from `_write_autosave` (`runtime/emulator.py:320`). Each bundle copies it in as `before.state`. `replay/capture.py:89` and `replay/find_stalls.py:136` load the bundle copy, and the owner can load it by hand through `/api/states` and the `load_state` action (`web/app.py:688`, `:806-813`). No automatic recovery loads it, since `autosaves()` globs only `auto-*.state` (`checkpoints.py:192-199`) |
| 3 | `Supervisor.progressed` counts one experience point as progress, so a circling party under level 100 is never quiet | True | `runtime/supervision.py:329-370`. A new high in the score (badges, event flag bits, owned, areas, party experience total, League wins) counts, and so does any Pokémon's experience above its own best, an egg's cycles below the fewest seen, and a hatch. Red, Blue and Yellow also count a held rise (`held_rose`, `GEN1_HELD_RISE`, `stalls.py:18-22`) |
| 4 | Gen II `policy.idle` and `policy.waiting` set `stall.frame = None` | True | `gen2/emulator.py:896-908`. Idle resets the stuck, screen and progress frames and sets `waiting`. Waiting resets the progress frame. Both set `stall.frame = None`, which starts a new quiet stretch at the next `StallWatch.quiet()`. The ladder gate does the same for Gen II (`run.waiting(snap)`, `replay/rung.py:525`, `tools/stage_ladder.py:246`) |
| 5 | Gen I has no no-progress guard at all | Wrong as written | Red, Blue and Yellow run `_check_stall` (`emulator.py:779`) with the same `StallWatch`. What they lack is Gen II's three activity guards: no new `progress_key` in three stuck limits, the failing menu task streak, and the unchanged screen. Their stuck clock moves on any change of position (`emulator.py:533-536`), so a party walking in a circle is never stuck either |

Four more facts the steps below depend on.

1. A reload in place is tried once per quiet stretch. When `_autosave()` returns nothing it logs "cannot be saved now" (`runtime/emulator.py:460`) and the stretch never tries again, since `capture_due` already fired.
2. `_unstick` picks its save by the guard's own start frame (`_reload_saves`, `runtime/emulator.py:351`, with `LOOKBACK_FRAMES` 1800 in `runtime/reload.py`). That is a save from before the guard's trouble, which can be well inside a long quiet stretch, never the save from before the stretch.
3. A worker is restarted only when its frame count stands still (`app/supervisor.py:852-862`, `unhealthy` at `:893`, `STALE_SECONDS` 60) or when it exits. A quiet stretch never restarts one.
4. A new high in `Supervisor.progressed` also resets the reload count, so the ladder starts again from its first rung (`emulator.py:468-475`, `gen2/emulator.py:678-686`).

## 2. Every guard today

"Fate" says what happens to the guard under the ledger. The lead's keep list holds: the stall detectors, `GEN1_HELD_RISE`, the progress model in shadow, dex-first and the 600 s stuck guard stay as they are until the shadow run in section 5 has passed and the lead rules on the switch step.

### Live workers

| Guard | Gen | Signal and limit | Action today | Where | Fate |
|---|---|---|---|---|---|
| StallWatch | both | no `progressed` high for 120 game minutes and 15 real minutes, repeat every 6 real hours, held during a boss attempt. In Red, Blue and Yellow a frame a healthy hunt spends from its budget is no quiet (section 4.3.1) | HIGH alert, one `quiet` bundle, one reload in place | `stalls.py:25-100`, `config.py:44-49`, `runtime/emulator.py:426-468` | kept. Its reset input becomes the ledger's durable tier at the switch step. Its reload becomes rung 2 |
| Stuck guard | I | no change of position for `STUCK_RELOAD_SECONDS` 600, out of battle | park through `recover_stall` when the supervisor may park, then `_unstick` if the player has still not moved | `emulator.py:756-772`, `policies/strategic.py:2060`, `RELOAD_AFTER_PARK` False at `emulator.py:60` | kept as the frozen signal. Its park is rung 1 and its `_unstick` is rung 2 |
| Stuck guard | II | no change of position for 600, battle frames count as moving | `_unstick` through the ladder, park first | `gen2/emulator.py:614-615`, `:923`, `RELOAD_AFTER_PARK` True at `:105` | kept as the frozen signal, same rungs |
| No progress key | II | no new `progress_key` (tiles, maps, flags, badges, owned, items, species, level, experience, egg, friendship, steps while breeding) in 3 × 600 | `_unstick` | `gen2/emulator.py:132-148`, `:925` | becomes an activity reading. Frozen against circling, never a trigger of its own |
| Failing menu task | II | `failure_streak` at 3 | `_unstick` | `gen2/emulator.py:916` | kept, a frozen signal |
| Unchanged screen | II | the same screen for `SCREEN_FRAMES` 1800 | `back_out(self.policy)` | `gen2/emulator.py:927-930`, `gen2/adapter.py:10` | kept, an activity reading and a rung 1 action |
| Invalid state | both | an unsaveable state past its grace, longer in a Center | `_unstick`, "game state glitched" | `emulator.py:745-755`, `gen2/emulator.py:914-915` | kept, a frozen signal |
| Battle timeout | both | one battle over `BATTLE_TIMEOUT_SECONDS` 900 | `_unstick`, "battle never ended" | `emulator.py:773-775`, `gen2/emulator.py:918` | kept, enters the ladder |
| Hopeless battle | both | neither side can finish | `_unstick`, "battle cannot end" | `emulator.py:776-778`, `gen2/emulator.py:920` | kept, enters the ladder |
| Reload quiet | both | no guard within 3600 frames of a reload | none | `emulator.py:743`, `gen2/emulator.py:894` | kept |
| Idle and waiting | II | the policy is idle or waits on a clock or a condition | idle resets the stuck, screen and progress clocks, waiting resets the progress clock, and both start a new quiet stretch | `gen2/emulator.py:896-908` | goes at the switch step. A waiting goal declares its expected quiet instead (section 4.3). In shadow the ledger ignores the reset, so section 5 counts what the reset hides |
| LoopGuard | both | the same Pokémon received and released `LOOP_LIMIT` 6 times in 400 events | `loop` bundle, HOLD in the ladder, a help request | `stalls.py:250`, `REAL_PROGRESS` at `:228` | kept, a trigger that climbs to rung 5 at once, as HOLD does today |
| LossLoop | both | 6 losses to one boss within 120 game minutes | the watchdog's `losing` alert, never a reload. Offline runs list it under `loops` | `stalls.py` `LossLoop`, `app/watchdog.py` `_adventure` | kept, an alert |
| Supervisor ladder | both | each guard trip | PARK, RELOAD (League restart after 2 reloads in the League), report at 3, HOLD past 12 or on a loop, GIVE_UP past 12 when there is something to stand down | `runtime/supervision.py:195-293`, `STALL_RELOADS` `:47`, `MAX_RELOADS` `:55` | replaced by the ladder in section 4.4 |
| Planning monitor | both | a goal spends its budget, or 3 times its expected frames, with no progress event | `stand_down`, backoff 50,000 frames doubling, `LEGENDARY_RETRY` 36,000 linear to 180,000 | `planning/monitor.py:60-113` | kept. A stand-down during a quiet stretch counts as rung 1 |
| Invariant counters | both | `pc_churn`, `goal_flap`, `task_repeat`, `back_outs` past their limits (#805, #806) | a help request named by the class, once a run. `task_repeat`'s four counters each trip on their own, and again once their 60-game-minute help window has passed, one help row a trip | `invariants.py` | kept. Section 6 adds the fifth |

### The app

| Guard | Signal and limit | Action today | Where | Fate |
|---|---|---|---|---|
| Frozen frame count | the worker's frame count stands still while not paused or trading, for `STALE_SECONDS` 60 | stop the worker, its exit schedules a restart | `app/supervisor.py:852-862`, `:893` | kept. It is liveness, not progress |
| Watchdog `stuck` | `stuck_seconds` at 900 | `stuck` problem | `app/watchdog.py:432-437` | kept, a frozen reading |
| Watchdog `no_progress` | since bundle L, the worker's StallWatch quiet time, which its status sends, reaching 60 game minutes. The `_quiet` fingerprint is gone (section 4.3.1) | `no_progress` problem | `app/watchdog.py` `_adventure`, `runtime/supervision.py` `progress` | replaced by the ledger's rung in status (section 4.5) |
| Watchdog `not_live` | PlayClock stands still for 900 real seconds | liveness alert, "Restart it" | `app/watchdog.py:56`, `:464` | kept, the one wall-clock check |
| Progress sweep | story: twice the slowest gap for the stage, at least 3 hours. Postgame: a day with no League win, Pokédex change or level up. Two stalls at one place within 3600 s. Full boxes quiet for 24 hours | `stalled` problem | `app/progress_sweep.py:28-48`, `app/watchdog.py:511-554` | reads the ledger's durable tier. Its stage gaps become the default expected quiet per stage |

### Offline runs

| Guard | Limit | Where | Fate |
|---|---|---|---|
| Scenario play | goal churn over its limit in 60 game minutes, a goal held too long, the invariant counters, `max_quiet` 90 game minutes, the battle timeout | `scenarios.py:914-964` | kept. Counts `quiet_unclimbed` (section 6) |
| Ladder gate | `GATE_QUIET` 20 game minutes with no progress, Gen II waiting counts as progress | `replay/rung.py:41`, `:509-549` | kept. Counts `quiet_unclimbed` |

The scenario, the ladder gate and the stage ladder count their quiet on the worker's clock (`scenarios.run_watch`, `stalls.quiet_sources`): the frames since the last progress less those a healthy hunt spent from its budget, up to the settled frame. Each keeps its own limit.
| Stage ladder | `--quiet 120`, `--battle-minutes 30` | `tools/stage_ladder.py:752-785` | kept |
| Stall finder | `--stall-minutes 90`, `--give-up-minutes 360`, progress is `progressed` or a held rise, a battle reloads a calm save or `before.state`, League restart at 2 escapes | `replay/find_stalls.py:34-35`, `:93-141` | kept. It is the one place today that already rewinds to `before.state` |

## 3. Every definition of progress today

| # | Definition | Where | Counts | Tier under the ledger |
|---|---|---|---|---|
| 1 | `Supervisor.progressed` | `runtime/supervision.py:329-370` | a new high in badges, flag bits, owned, areas, party experience, wins, any Pokémon's experience, egg cycles, a hatch | split. Badges, flags, owned, areas, wins and hatches are durable. Experience is activity |
| 2 | Held rise | `stalls.py:18-22`, `held_rose` | Red, Blue and Yellow hold more Pokémon | durable while `GEN1_HELD_RISE` lives (keep list). Section 5 reports its effect as a separate column |
| 3 | `PROGRESS_EVENTS` | `stalls.py:17` | badge, catch, evolve, obtain, champion, item, trainer, level, map journal kinds | goes into the shared whitelist (section 4.2) |
| 4 | `REAL_PROGRESS` | `stalls.py:228`, a copy at `tools/live_soak.py:83` | badge, catch, event_return, evolve, hatch, champion, trainer, level, map. LoopGuard reads it | goes into the shared whitelist. The copy goes |
| 5 | Gen II `NOT_PROGRESS` | `gen2/journal.py:23`, read at `gen2/emulator.py:501` | every journal type except seen, faint, blackout, money, playtime and name sets `last_achievement` | goes into the shared whitelist, as an allow list |
| 6 | Gen II `progress_key` | `gen2/emulator.py:132-148`, `_watch_progress` `:688-701` | tiles, maps, flags, badges, owned, items, species, level, experience, egg, friendship, breeding steps | activity |
| 7 | Position | `emulator.py:533-536`, `gen2/emulator.py:614-615` | any change of position, any battle frame | activity |
| 8 | `progress_events` net rows | `progress_events.py:30` | dex, improve, badge, league, event, area, checkpoint are net 1. Catch, receive, release, room, level, goal, plan, loss are net 0 | durable, and the ledger's own source of rows. Already in shadow |
| 9 | Watchdog fingerprint | `app/watchdog.py:470-509` | last achievement id, owned, badges, Hall of Fame, wins, areas, improve time, a new map, any experience above the window best | goes, the watchdog reads the ledger |
| 10 | Progress sweep | `app/progress_sweep.py:1-27` | story: badge, new area, new owned entry, League win. Postgame: League win, any Pokédex change, a level up | durable, the same list as the ledger |
| 11 | Planning monitor | `planning/monitor.py:71-113` | a `ProgressEvent` for the active goal | stays per goal. A goal's own progress feeds its budget, not the quiet clock |

The replay's `NewChecks` reads its own journal list (`replay/progress.py:611-635`), built from definitions 4 and 5. It moves to the shared whitelist with the rest.

## 4. The ledger

### 4.1 Where

One `ProgressLedger` in `pokesim/runtime/ledger.py`, owned by the shared `Supervisor`, on the PlayClock. Both workers feed it the snapshot and the journal rows they already read. It keeps its state in the store beside `MONITOR_KEY` (`runtime/supervision.py:43`), so a reload and a worker restart keep the stretch and its rung.

### 4.2 Two tiers

Durable progress is the only thing that ends a quiet stretch. It has one definition, which the ledger and `invariants.Quiet` both call.

1. Badges, event flags, Pokédex owned, a new species, a shiny, a hatch, a first-ever area.
2. A level-up, counted only when a Pokémon passes its own best level. A reload that replays the same level-up counts once, since the best survives the reload.
3. The journal whitelist, one list for both generations, made from definitions 3, 4 and 5 and the net kinds of definition 8.
4. A League win only under the rule of section 4.2.2, which is still open.
5. The watchdog and the sweep read the same tier, so the hosted app and the worker agree on when a stretch began.

#### 4.2.1 One definition

Read from the code, not measured. Today the ledger (`runtime/ledger.py:137`, `:205`) and `invariants.Quiet` (`invariants.py:188`) each judge durable progress, and they disagree.

| Reading | Ledger | `invariants.Quiet` |
|---|---|---|
| Badges, event flags, Pokédex owned | the new bests of `Supervisor.progressed` (`runtime/supervision.py:333`) | its own score (`invariants.py:190-194`) |
| League | a League win: `championships` in Red, Blue and Yellow (`emulator.py:476`), `history['league']` in Gold, Silver and Crystal (`gen2/emulator.py:685`) | the Hall of Fame count (`invariants.py:192`), which stops at 255 in Red, Blue and Yellow (defect c, section 5.5) |
| Areas | a new high in maps seen, kept in the store | a map first seen since the counter began, kept in memory |
| Best level | keyed by trainer ID and DVs (`runtime/ledger.py:76`) | the same key (`invariants.py:204`), so both carry defect b |
| Rows | the net checkpoint rows, and the net improve rows without a level (`state/journal.py:72`) | none |
| What only the worker judges | `durable('collected')` and `durable('improved')` (`gen2/emulator.py:697`) | `note_progress` (`invariants.py:289`), from the same call |
| Where its bests live | the store, so a worker restart keeps the stretch | memory, so a new counter starts a new stretch |

The proposal, not measured: one function in one module judges a snapshot and the new rows against one set of bests kept in the store. The ledger, `Quiet` and the replay's `LedgerChecks` all call it. A difference between them then means a bug in one caller, not a second rule. The function is written at step 4, with a failing test for each row of the table where the two disagree today.

#### 4.2.2 A League win

A League win is not durable progress by itself. That is the lead's ruling. The exact rule is open until measurement 1 is in (section 8).

Measured on the store copies, last 500 game hours of red d8571b: 1,541 League wins, one per 19.5 game minutes, with the rematch running 93.8% of the time, and 40 other durable events, one per 12.5 game hours. Counting each win, the ledger never sees that run go quiet.

Not measured: the seam for busy laps that gain nothing is the planner, not the ladder. `Rematch.finished` (`policies/kinds.py:397`) ends a rematch on a new Hall of Fame entry or on the Hall of Fame map, and that decides how long a lap holds the bot. The ladder frees a run that cannot move. A run that moves and wins but gains nothing is a planning choice, so the fix belongs where the rematch is chosen and finished. In Red, Blue and Yellow at the cap of 255, only the map half of `Rematch.finished` still works (defect c).

#### 4.2.3 Activity and level-ups

Activity never ends a stretch. It tells a frozen run from a circling one.

1. Experience, position, the screen, tiles explored, the Gen II `progress_key`.
2. A stretch with activity is circling. A stretch with none is frozen.
3. A frozen stretch climbs at the stuck limits, as the frozen guards do today. A circling stretch climbs at the expected quiet of its goal.

Level-ups are the open tension. Section 12 of goal-system.md kept the net kinds without levels, because "counting every level-up would count churn as progress again". The first replay also found that most of its false alarms were training with no `improve` rows. Counting a Pokémon's new best level, and nothing below it, answers both readings, since training to level 100 ends 99 times per Pokémon and replaying a level ends nothing. The replay in section 5 measures it both ways before anything acts.

### 4.3 The limit comes from the goal's kind

A stretch's limit, in PlayClock frames, comes from the kind of the goal running in it. None of this is measured yet, since the samples it needs are not recorded.

1. **From measured time to the goal's own progress.** A kind's limit is read from samples of how long goals of that kind take to reach their own progress, the event that clears their spent count in the planning monitor. The rule picks a high quantile of a kind's samples, once it has enough of them. Until then the default is the StallWatch limit, 120 game minutes.
2. **A hard ceiling.** One fixed ceiling caps every limit, a hunt's and a declared wait's too, so a stall inside a wait cannot hide. It is a constant, never learned, so the samples of a kind that hides stalls cannot raise it. Inside any wait a frozen stretch still climbs at the stuck limits (section 4.2.3), and a circling one climbs at the ceiling at the latest.
3. **Waits and hunts.** A hunt reads its limit from its expected encounters, and is healthy while its map gives battles at its pace (4.3.1). A goal that waits on a clock or a condition declares the wait, up to the ceiling. That replaces the Gen II idle and waiting resets.
4. **The story.** The sweep's stage gaps stay the default per stage until a kind has its own samples.

"Twice the worst healthy value" is dropped as the rule. One long healthy stretch would set the limit for every goal. Measured in step 3, before the scorer fix of #816: the longest healthy climbed stretch in the store copies ran 1,235.8 game minutes from its start to durable progress, and the 115 healthy climbed stretches ran medians of 131 to 199 game minutes per adventure.

**What has to be recorded.** One duration sample where `planning/monitor.py` clears a goal's spent count (`spent.pop(key, None)` in `Monitor.observe`, `planning/monitor.py:105`): the goal's key, its kind and the PlayClock frames since that key's last clear or its start. Red, Blue and Yellow count spent in frames, and Gold, Silver and Crystal count decisions (`planning/monitor.py:7-9`, `gen2/standdown.py:8`). The Gen II callers also pass no frame (`exhausted`, `gen2/standdown.py:43`). So the sample takes its frames from the PlayClock (`progress_events.frame`), never from the spent count.

**What `progress_events` already gives**, read from the code.

1. A `goal` row when each goal ends (`GoalWatch.observe`, `progress_events.py:250`), with its key, tier and frame, so the length of each goal run.
2. The running goal's key on every row, so the time from a goal's start to its first net row.
3. `encounter_counts`, one row per goal per game hour, so a hunt's rate for item 3.
4. Not the goal's own progress. Some of the events that clear the monitor, such as a catch or a map the goal was for, write a net 0 row or no row at all. The kv `goal-time-v1` is lifetime per goal key, not per run.

#### 4.3.1 Built early: a healthy hunt's budget is no quiet

Bundle L builds item 3 for hunts, and the worker half of steps 4 and 5, ahead of them. The case: a hosted Seafoam hunt met its targets at the rate its place prices, inside its 553,217-frame budget, and still raised the watchdog's `no_progress` at 60 game minutes and a StallWatch reload at 120.

The rule: a frame that a healthy hunt spends from its budget does not count as quiet. Every other frame counts. The lines are always 60 and 120 game minutes of quiet.

1. **What a healthy hunt spends.** Each read says the frames it charged to the running hunt's budget (`Collection.charged`). A read that made progress charges none, and so do a support trip such as a heal, the walk back from it and a visit that sets the hunt aside, such as a release. At each decision `invariants.spare` takes that charge and adds it to the PlayClock's exempt count when the hunt is healthy on that decision. Healthy is a gap test (`GoalWatch.healthy`): the hunt's map gave a wild battle of any species, or the hunt started, within `SHARE` (4) paces of the decision. The pace is the frames the hunt expects from one wild battle on its map to the next, its target or not: `Collection.encounter_frames` in Red, Blue and Yellow, from the map's steps or the rod's bite, and `gen2.collection.pace` in Gold, Silver and Crystal, its method's figure in `planning.cost.GEN2_PACE`, which keeps each figure's count and source: 3,100 frames for a rod, 7,500 for a headbutt hunt that may shake ten bad trees for each battle, and 1,500 for grass, Surf and Rock Smash, which were not measured. A hunt's pick line names its method, and a hunt that ends logs one line with its method, its frames, its wild battles on its map, the frames from the first of them to the last and what it looked for, a catch, a better copy or a shiny (`progress_events.END_LINE`), so the hosted log gives each figure a count of its own. The target is left out, since a rare one is met in one battle in a hundred or fewer and a hunt fleeing every other foe on its map is at work all the same. Health is judged on spending decisions only. A charge carries the key of the hunt it was charged to and that hunt's pace at the read, so a goal the decision starts after the read judges nothing, and a charge to a hunt the goal watch does not hold, such as one a busy database kept out of the watch, spares nothing.
2. **One count.** Quiet is the frames played since the last progress less the exempt frames since then. StallWatch, `Quiet` (`quiet_unclimbed`) and the progress ledger each note the exempt count where their stretch began and read the one count, with no copy of the exemption of their own. Each reads its lines at the settled frame (`progress_events.settled`): the frame of the last decision that ran `spare`, or 120 frames back where that is later, since no read charges more and a trade preparation's decisions run no `spare`. So a guard between decisions never counts a frame the next decision spares, and the alert, capture, reload or rung it starts cannot rest on one. The count is kept with the PlayClock, and the autosave writes the clock and the stretch in the same store transaction, so a worker restart keeps both or neither. A restarted worker keeps the hunt's last battle until its first goal reads it, and a save from before the gap test, which holds none, counts its hunt from the restart. A rewind keeps the live count and never takes a save's: on the same game a save's is never above it, and a save from before an owner restart holds the old game's, which would hide that much quiet in the new one.
3. **What follows.** A side trip counts as quiet by itself. A short heal from a healthy hunt costs its few minutes, and a stuck one alerts 60 game minutes after it began, less the quiet the stretch already had, and stalls at 120. A heal and then a release with no hunt frame between them are one stretch. A stand-down needs no restart, since the hunt's spent frames never counted, and nothing projects a budget end, so nothing can cross one. A hunt that turns unhealthy counts every frame from that decision on.
4. **What still counts in a hunt.** Every frame of a read that comes more than `SHARE` paces after the map's last battle, so a map that gives no battle counts from `SHARE` paces after the hunt's start, and a hunt whose battles come further apart than that counts the frames past each gap. A battle off the hunt's map keeps nothing healthy. The read that spends the last of the budget ends the hunt, but its charge carries the hunt's key and pace, so it is judged like any other read.
5. **The stated cost and the bound.** Exempt frames were spent by a hunt whose map was giving battles at the time, so they were no frozen or lost run, and an alert comes at most 60 counted game minutes after the run stops doing that. A hunt that meets battles and never its target is bounded by its budget, three times its price: `Kind.budget` in frames in Red, Blue and Yellow, and `standdown.spend` in decisions in Gold, Silver and Crystal, three times the price at 20 frames a decision. `HUNT_CAP`, 280,000 frames, is the lifetime ceiling on what one hunt spares. A hunt that stands down at its budget or at the cap takes other work next and is not drawn again on the next decision. The cost is a later alert when healthy spending sits between the stretch start and the trouble. A stretch starts at a catch. Hunt A, with a budget of 30 game minutes, meets battles, spends 25 and stands down idle. Hunt B, also 30, meets battles and spends 25 while healthy. At game minute 50 a decision finds B's last battle more than `SHARE` paces back. Lines held only to a healthy hunt's budget end would alert at 60 and stall at 120. This rule alerts at 110 and stalls at 170. The alert's delay is the exempt frames since the stretch began, up to 60 game minutes less the quiet already counted. The stall's is the same up to 120 less it.
6. **Status.** The worker sends its quiet time (`Supervisor.progress`). The watchdog alerts when it reaches 60 game minutes and keeps no clock or fingerprint of its own. A worker that stops sending status still raises `not_live` or `down`.
7. **Gen II.** Gold, Silver and Crystal run `invariants.spare` on each search decision (`gen2/emulator.py`), with the charge of `observe_search` and the same gap test. Their watchdog alert reads their own StallWatch, so a change of map that is no progress to the worker no longer starts the watchdog's hour again. In the Lance loop replay (`tests/test_progress_events.py`) the alert moved from 93.6 to 56.6 game minutes into the run.
8. **What stays held.** The hard ceiling of item 2, the rung 5 reading of section 4.5, the guards climbing through the ledger (step 4), the Gen II waits and the switch to net rows.

9. **The walk between expeditions.** With no project left to start, Red, Blue and Yellow walk until the next gift, exchange or legendary returns (`step_events.next_return`). That walk has no budget and no wild battle to judge it by, so its finished steps judge it: a frame of it is no quiet while the last step is at most `SHARE` full reads (480 frames) old. A walker that stands still counts every frame past that. It is no hunt, so `HUNT_CAP` does not bound it. The steps left to its return do: each finished step spares at most those 480 frames, and a reload never takes the step total back. A reload, a restart or a new goal finishes no step, so none of them gives a stuck walker more.

**The old fingerprint, row by row.** The watchdog's old `_quiet` (`app/watchdog.py:471-510` before bundle L) started its hour again on any change in nine readings. The worker's one definition is `Achievements.observe` (`runtime/achievement.py:182-247`): any reason it returns restarts StallWatch (`emulator.py:485-494`, `gen2/emulator.py:684-697`).

| Old reading | Does the worker's clock restart on it | Line | Alerts |
|---|---|---|---|
| A new achievement, the journal's last entry | No, a deliberate drop. A reload writes a replayed entry again, so a run that reloads and replays the same catch or trainer kept the old window open. In Gold, Silver and Crystal the reading took any entry outside `journal.NOT_PROGRESS` (`gen2/emulator.py:535-537`), so a plan, a marathon mark, a release or an event return started the hour again, and none of those is progress. Each durable kind reaches the worker through its own reading: a badge as `badges`, a catch or a gift as `owned`, `held` or `rise`, a League win as `wins`, a new map as `areas`, a level as `level`, a trainer as `flags` and `experience`. A key item counts only through its event flag, where it sets one. An evolution or a trade counts only as `owned`, when the Pokémon is new | `emulator.py:486-488` | up, for a run whose only change is a replayed entry or, in Gold, Silver and Crystal, an entry that is no progress |
| Pokédex owned | Yes, `owned` | `runtime/achievement.py:196` | same |
| Badges | Yes, `badges` | `runtime/achievement.py:195` | same |
| Hall of Fame | Yes, as `wins`. The old reading was the cartridge's `hall_of_fame_count`, which stops at 255 in Red, Blue and Yellow. The worker's count adds one on each arrival at the Hall of Fame and has no cap (`events.py:262-264`). Gold, Silver and Crystal read `history['league']` | `emulator.py:489`, `gen2/emulator.py:688` | same, since the League wins row below kept the old rule counting past 255 |
| League wins | Yes, the same `wins`. `emulator.py:367` keeps the larger of the journal count and `rewards.championship_count`, the number the old `league_rewards.wins` read (`rewards.py:289`) | `emulator.py:367` | same |
| Areas discovered | Yes, `areas`, the number status sends as `areas_discovered`: `len(mem.seen_maps)`, and `len(history['maps'])` in Gold, Silver and Crystal | `emulator.py:287`, `:489`, `gen2/emulator.py:688`, `:1135` | same |
| Improve rows | Yes. Their catches count in Red, Blue and Yellow as a rise in Pokémon held (`rise` and `held`, while `stalls.GEN1_HELD_RISE` is True). In Gold, Silver and Crystal a rarer copy or one a linked adventure asks for counts as the `collected` credit, and any other copy that writes an improve row, such as a family member or a needed copy, counts as that row (`GoalWatch.take_kept`). Their level gains count as `level`, a Pokémon's new best level | `runtime/achievement.py:220-236`, `progress_events.py:175`, `gen2/emulator.py:690-699` | same. In Red, Blue and Yellow the catches go when `GEN1_HELD_RISE` goes, and alerts go up then |
| A map not seen this window | No, a deliberate drop. A loop moves too, and the window began again on every change, so a lap between two maps started the hour again at each door. A map counts once, as a new area in the row above | old `app/watchdog.py:506` | up, for a run that circles between maps |
| Per-Pokémon experience | Yes, `trained`, each Pokémon against its own best by the same key the old reading used, and the party's total as `experience` | `runtime/achievement.py:197`, `:207-229` | same. The worker keeps lifetime bests, not a window's, so experience won back after a reload counts only past its best |

**A Marathon checkpoint (bundle nine).** A checkpoint reached restarts StallWatch (`stalls.raced`), as the progress ledger already counts it (`runtime/ledger.py`). Each checkpoint is new and the race is bounded. A Silver race's last leg took 27 game minutes after a long shiny session, and the stretch reached the `no_progress` line between checkpoints 9 and 10. A checkpoint a reload to a save taken during the race writes again counts nothing (`policies.marathon.written`), and a race stuck between two checkpoints still alerts. The marathon mark entries in the journal stay no progress.

Two changes run the other way and move alerts down. The worker counts what the tuple never read: a new event flag, an egg nearer hatching, a hatch, a new best level and, in Red, Blue and Yellow, a rise in Pokémon held. And a frame a healthy hunt spends from its budget is no quiet. One more moves them up: the old window began again on any change to the tuple, a fall too, such as owned or areas dropping after a reload and rising back, and the worker counts only a new best.

**Measured on 7 days of hosted history.** A read-only replay of 8 adventures from Nov 28 to Dec 5 2026 through the progress tool's old checks (`pokesim/replay/progress.py`), once on main and once on this branch. The old rule raises 100 watchdog flags and the new one 143, so alerts go up. 29 of the new flags fall more than 90 real minutes from any old flag, and no old flag is that far from a new one. In those 29 the last change that started the old hour again was a map not seen in the stretch 19 times, a Gold, Silver or Crystal marathon or plan entry 9 times and an improve row once. All 15 `no_progress` alerts that fired in the window sit within 90 minutes of both an old and a new flag. The replay counts too many on both sides. It keeps no experience series, so training with no new level looks quiet, and it has no hunt budgets, so no frame in it is exempt. The 100 old flags against the 15 alerts that fired show the size of that gap, so 143 is an upper bound for the new rule, not a forecast. The improve-row flag is a level gain the worker and the replay both count. The old reading took it up only at its next 1-minute check, so its hour began 18 seconds later and the next gain came before its next check found the hour run out. A Gold, Silver or Crystal catch kept for a reason `collected` does not credit no longer flags, since its improve row now restarts the stall clock in the worker and in the replay. The replay keeps a worker run's quiet stretch through a stopped gap, as the worker does, and empties it on an owner's new game. No adventure stopped for more than 75 minutes in the window or the day before it, so each replays as one run and the kept stretch moves no flag.

The tests are `tests/test_hunt_quiet.py`, `tests/test_hunt_gap.py` and `tests/test_watchdog.py`. A healthy hunt spares every minute from its start. The Seafoam hunt plays to its cap and the plain lines go on after it stands down. A short trip trips nothing, and a stuck one alerts an hour after it began and stalls at two. A hunt whose map gives no battle counts every frame past `SHARE` paces from its start, one whose battles come too far apart counts the frames past each gap, and one that turns unhealthy counts every frame from then on, as does a plain goal. A rare hunt and a shiny session that flee every other foe on their map are not reloaded, a headbutt hunt is judged at its own pace, and a hunt that ends at its budget or cap is not drawn again on the next decision. A hunt that spends its last budget on the first decision back from a trip raises nothing by itself. The watchdog alerts on the worker's quiet time, and a worker that stops sending status still alerts.

### 4.4 One ladder

1. Replan and bench the goal. Today: the Gen I `recover_stall` park, the Gen II PARK through `_parking`, a monitor stand-down, the Gen II `back_out`.
2. Reload in place. Today's `_reload_in_place`, retried at every autosave chance until one save is made, then loaded. In the League it is the League restart, as today.
3. Rewind to the save from before the stretch, with the goal benched. It emits the `Rewind` event of goal-system.md section 6, so every ledger reconciles.
4. Restart the worker once, with a `restart` row in `stall_truth` whose source is `ledger`.
5. Park the adventure and alert once. Today's HOLD and the repeating stall alert become this one alert.

#### 4.4.1 Rungs climb per incident

Not measured. Rungs climb per incident, not per stretch.

1. An incident is one trouble: a guard trip, or a stretch past its limit. Its key is the trigger, the map and the running goal's key.
2. A trip whose key matches an open incident climbs that incident's next rung. A trip with a new key opens a new incident at rung 1.
3. An incident closes at durable progress, or when its trigger stays clear for one interval: the player moves again, the battle ends, the screen changes.
4. A trip with the key of an incident that closed less than one interval ago reopens it at its old rung, so a trouble that comes back right after its rung still climbs.
5. A loop (LoopGuard, HOLD today) climbs straight to rung 5, since no reload frees a loop.

So five unrelated trips in one long healthy stretch cost five first rungs and park nothing. A run that trips and recovers again and again with no durable progress still climbs, on the stretch's own quiet incident, which climbs at its limit and then one interval at a time whatever the trips do.

Today's shadow ledger climbs per stretch. `tripped` (`runtime/ledger.py:223`) climbs the stretch's next rung at every guard trip, so five unrelated trips reach rung 5. Measured in the step 3 replay: 15 store stretches reached rung 5. How many got there by unrelated trips is not measured. A `ledger` row names its trigger and guard but not its map or goal key (`_climb`, `runtime/ledger.py:233`), so the rows cannot tell incidents apart yet. Each row has to record both.

`_unstick` enters the same ladder. A frozen guard trip climbs its incident's next rung instead of counting its own reloads. The 12 reload limit, the report at 3 and GIVE_UP go, because no incident can climb more than five rungs.

#### 4.4.2 What each rung costs

Read from the code on 8ed6d90b, not measured. "Takes back" is the game time a rung replays. The PlayClock never goes back, so the time is lost.

| Rung | Takes back | Other cost | When it is refused |
|---|---|---|---|
| 1, bench | nothing | the benched goal waits. Red, Blue and Yellow: 60,000 frames (16.7 game minutes), doubling with each stand-down in a row up to 480,000 (133.3) (`RETRY`, `policies/director.py:34`). Gold, Silver and Crystal: 1,000,000 frames (277.8 game minutes) (`STAND_DOWN`, `gen2/standdown.py:22`) | never |
| 2, reload in place | nothing, since it saves the game as it stands and loads that save back (`runtime/emulator.py:453`) | one load, and the policy's plans and menus | when the game cannot be saved (`runtime/emulator.py:459`). Today it is then never tried again in the stretch (`:468`) |
| 2, a frozen guard's reload | back to the newest settled autosave at least 30 game seconds before the trouble began (`_unstick`, `emulator.py:670`, `runtime/reload.py:10`, `:24`). That is the guard's own limit plus 0.5 to 5.5 game minutes, so 10.5 to 15.5 for the 600 s stuck guard. In the League, the whole attempt, from the League entry save (`runtime/emulator.py:351`) | the battle under way is lost, and a boss loss sends the team to train (`emulator.py:677-682`) | when every save predates the latest trade or reward barrier or, with a barrier set, is damaged. It keeps playing where it stands (`emulator.py:725`) |
| 3, rewind | the whole stretch. On the timer alone it climbs at the limit plus two intervals, 288 game minutes at today's 120 and 84, plus up to one autosave gap of 5 game minutes (`config.py:40`) | the stretch's activity: experience, catches, items, money | when a trade or a custom reward completed after the save (`_behind_barrier`, `runtime/emulator.py:340`, barriers at `:47`). Then it takes nothing back and frees nothing, and the incident goes on to rung 4 |
| 4, restart | back to the newest autosave, at most 300 game seconds (`config.py:40`, `runtime/game_loop.py:119`) | the boot's wall time | never, but it cannot be measured headless (section 8) |
| 5, park | nothing | every game minute until the owner acts | never |

The rewind needs its own save. `before-stall.state` is kept at the first autosave after StallWatch's last reset (`runtime/capture.py:27`, `stalls.py:45`). StallWatch resets on `Supervisor.progressed`, which counts experience. In a circling stretch the save is then from just after the last experience gain, minutes old and inside the stretch, so rung 3 would replay less than the stretch and free no more than rung 2. Rung 3 loads a save kept at the ledger's own durable progress instead, and none is kept when `KEEP_STALL_BUNDLES` is 0 (`runtime/capture.py:34`).

### 4.5 The watchdog reads the rung

Worker status gains a `progress` block: the stretch's start frame, its limit, its tier (frozen or circling), its rung and the frame it climbed at. The watchdog's quiet problem becomes "rung 5 reached", and its `_quiet` fingerprint goes. Liveness, the frozen frame count and the `stuck` reading stay as they are.

Bundle L built the first half early (section 4.3.1): the fingerprint is gone, and the worker sends its quiet time, so the watchdog reads the worker's own stretch. The block with the tier and the rung, and the rung 5 reading, stay with step 5.

## 5. How the ledger is proven before it acts

Nothing acts on the ledger until the replay below meets its bar and the lead rules on the switch.

### 5.1 Shadow in the workers

1. The ledger runs in both workers beside today's guards and changes nothing.
2. Each time it would climb, it writes one `stall_truth` row of a new kind, `ledger`, with the rung, the stretch's start, its limit, its tier, and what today's guards did in the same stretch (a bundle, a reload, a park, a help request or nothing). Nothing reads the rows for a decision, as with every `stall_truth` row today.
3. It ignores the Gen II idle and waiting resets, and records each one in the row, so the replay can count the stretches they hide.

### 5.2 Replayed over the history

A third model, `LedgerChecks`, joins `OldChecks` (`replay/progress.py:514`) and `NewChecks` (`:567`) over the same rows.

1. Store copies of the hosted app, its newest cold backup extracted outside the repo, read only, one adventure at a time.
2. A copy of the dev instance's data folder, which holds the shadow rows of section 5.1 once they exist.
3. Ground truth from `ground_truth` (`:408`): every `stall_truth` row (bundle, help, restart), the stall alerts, the reload reports, the give-ups and the labels file. A bundle folder is pruned to the newest 5, but its row stays, so the truth is no longer only the 14 bundles of the first run.
4. A healthy hunt is a stretch whose `encounter_counts` rows show at least a quarter of the expected rate, or one that ended in durable progress with no rung and no owner action.

#### 5.2.1 What counts as truth

Not measured. The rows of item 3 are what today's guards did, so they cannot judge a ladder meant to do better than those guards. Step 3 also scored the reload reports, give-ups and help rows in wall seconds, which made a single 20 game minute spell into 12 game hours on a statistics axis 36 times wall speed. The scorer now counts them in game seconds (#816).

1. **A hand-labelled sample.** Stretches drawn across every adventure, each read by hand from its trace, maps and screenshots and labelled stuck, circling with nothing gained, or healthy. The sample includes League laps: rematch stretches where only the wins rise. The label file of item 3 holds them, so the replay scores against them first.
2. **Shadow rows from live workers.** The fair measure of the ledger is its own `ledger` rows (section 5.1) from workers running #810 or later, scored against the sample. A row replay rebuilds the ledger from logged rows and misses what only a live worker reads, the held count and the best levels among them. The scorer scores those rows since #816.
3. Item 3's rows stay as a second truth, reported beside the sample, never in its place.

### 5.3 Replayed live over the stalls

Row replay cannot say whether a rung frees a run. The live replay can.

1. Each saved stall bundle plays from its `before.state` headless (`replay/capture.py`), with the ledger allowed to act on the copy.
2. Each stuck scenario in `data/scenarios` plays the same way, and the run reports which still get stuck, as it does today.
3. Production runs are not frame exact (replayable-bugs.md), so a bundle replay shows that a rung can free that place, not that it freed the original run.

### 5.4 What the report counts

| Column | Meaning |
|---|---|
| False fires on healthy hunts | rungs the ledger would climb in a healthy stretch (5.2, item 4), split by the top rung each reached |
| Game minutes lost | per adventure per week, by rung, from the costs of section 4.4.2, on healthy stretches |
| Misses on real stalls | true stalls with no rung by their limit plus one interval |
| Time to detect | median and worst, in PlayClock frames and game minutes, beside `OldChecks` |
| Rungs per incident | how often each rung would fire, and in 5.3 how often each freed the run |
| Level-ups | the first three columns with and without the best-level count of 4.2 |
| Held rise | the first three columns with and without `GEN1_HELD_RISE` |
| Hidden stretches | Gen II stretches today's idle and waiting resets hid, and how long each ran |
| `quiet_unclimbed` | the fifth counter's count per adventure (section 6) |

The bar is per rung, since a bench and a park do not cost the same. It replaces the single count of section 12, "at most one false alarm per adventure per week". None of it is measured yet.

1. **Rungs 1 and 2** by the game minutes they lose per adventure per week on healthy stretches, from the costs of section 4.4.2: a benched goal's wait, a reload's replay. The number is the lead's, set from the first fair measure (section 5.2.1).
2. **Rung 3** near zero on healthy stretches, since it throws the whole stretch away.
3. **Rung 5** zero on healthy stretches.
4. **Catches**, unchanged: every labelled stall caught, and a median time to detect no worse than today.
5. `quiet_unclimbed` reads 0 in every bundle replay and every stuck scenario.

Rung 4 has no bar yet (section 8).

### 5.5 Defects carried into step 4

Found in the red-deep diagnosis of step 3, measured on that save. No patch now. Each gets one failing test when step 4 is ordered.

1. **a. Held read as 0.** The held count read 0 in 26 reads. Each recovery from 0 counted as a held rise, and held rises reset StallWatch 65 times in the stretch. `held_rose` (`stalls.py:108`) compares with the previous snapshot only, and the ledger and `Quiet` both take a held rise as progress. The rule to test: a rise is against the best, and an untrusted read sets nothing.
2. **b. Shared best-level key.** `Quiet` keys a best level by trainer ID and DVs (`invariants.py:204`), and the ledger's `level_key` (`runtime/ledger.py:76`) uses the same key. Species 117 at level 82 and species 12 at level 100 shared it, so a party swap read as a level-up from 82 to 100 and ended the stretch at PlayClock frame 3,773,537,194. The rule to test: the key tells two Pokémon apart, the species among it.
3. **c. The Gen I Hall of Fame count stops at 255.** pokecore reads the raw byte, and the red-deep save holds 255. Gold, Silver and Crystal already add back the wins past their cap (`count_league`, `gen2/emulator.py:53`). Red, Blue and Yellow do not. Readers that compare or wait for a rise, so are dead or wrong at the cap:
   - `invariants.py:192`, `Quiet`'s score, so a League win never ends its stretch.
   - `policies/kinds.py:399`, `Rematch.finished`, where only the Hall of Fame map half still ends the rematch, with `hof_count` recorded at `policies/collection.py:1531`.
   - `planning/progress.py:57`, the `league` progress event, and `scenarios.py:740-742`, the scenario's `champion` gain.
   - `emulator.py:700-701` into `call_off_league` (`runtime/supervision.py:313`), where "no new Hall of Fame entry" stays true across wins.

   The rule to test: every Gen I reader reads one League count that rises past 255, as `count_league` does for Gen II. The ledger already counts Gen I wins from `championships` (`emulator.py:476`), so it does not carry this defect.

## 6. The fifth counter: quiet with no new rung

`quiet_unclimbed` counts a quiet stretch that went past its limit, or past its last rung, by more than one rung interval with no new rung climbed. It sits in `invariants.py` beside `pc_churn`, `goal_flap`, `task_repeat` and `back_outs`.

1. A stretch starts at the PlayClock frame of its last durable progress. A reload never moves it back.
2. Its first rung is due at its limit (section 4.3). Each later rung is due one interval after the last.
3. The counter counts once each time a due rung is overdue by one interval. A stretch at rung 5 is parked and alerted and counts nothing more.
4. Until the ladder acts, a climb is any of today's actions in the stretch: a `Supervisor.climb` result (PARK, RELOAD, HOLD, GIVE_UP), a `_reload_in_place` that loaded, a `recover_stall` park, a `back_out`, a monitor stand-down.
5. The limit is 0 in the ladder gate, the stuck scenario replays and the nightly soak, so one count fails them. The soak exits nonzero on it. A live worker asks for help named `quiet_unclimbed` once, as the other four classes do.

Reading the code, not measured, two of today's cases should count: a stretch whose one reload in place found the game unsaveable (the first of the four further facts in section 1), and a party that circles under level 100 with no durable progress, which `progressed` never lets go quiet. The step that adds the counter starts with a failing test for each.

The interval is not chosen yet, and "twice the worst healthy value" is no longer the rule (section 4.3). Measured in step 3, before the scorer fix of #816: over the 115 healthy climbed store stretches, the gap from a stretch's last rung to its durable progress had a median of 25.2 game minutes, a p99 of 101.3 and a worst of 109.7. The lead sets the interval from the first fair measure (section 5.2.1), and the counter reads whatever interval the ladder uses.

## 7. Steps, for the lead to order

Each is one PR. Agent time excludes CI and preflight.

1. Done in #808: the fifth counter and its two failing tests, counted in the gate, the scenarios and soak, with no limit moved on any other class.
2. Done in #810: the ledger in shadow in both workers, with the `ledger` rows of section 5.1.
3. Done in #813, scorer fixed in #816: `LedgerChecks` in the replay and the report of section 5.4 over the store copies, the dev data and the bundles.
4. Held. If the bar is met: the guards and `_unstick` climb through the ledger, with the reload retry, the rewind rung and the restart rung. About 5 hours. Its worker half for a healthy hunt was built early in bundle L (section 4.3.1): StallWatch, `Quiet` and the ledger count no frame a healthy hunt spends from its budget.
5. The watchdog reads the rung, its fingerprint goes, and the Gen II idle and waiting resets give way to declared quiet. About 3 hours. Bundle L removed the fingerprint and sends the worker's quiet time in status (section 4.5). The rung reading and the Gen II waits stay held.

What the revision needs before step 4, all in shadow, each a PR for the lead to order or drop:

1. The duration sample of section 4.3, recorded where the planning monitor clears a goal's spent count. About 1 hour.
2. The map and the goal key on each `ledger` row, and the shadow ledger climbing per incident (section 4.4.1). About 3 hours.
3. One durable-progress function for the ledger, `Quiet` and `LedgerChecks` (section 4.2.1), with a failing test for each row where they disagree today. About 3 hours.
4. The hand-labelled sample of section 5.2.1. About 2 hours of agent reading per 50 stretches.

## 8. Open questions

1. Level-ups: the best-level count of section 4.2, or none, decided by the level-up columns of section 5.4.
2. The keep list: step 4 changes what resets StallWatch, from `progressed` to the durable tier. That needs the lead's ruling at that step, not before.
3. The restart rung cannot be measured headless, since a headless replay has no worker to restart. Its only evidence is owner restarts in `stall_truth` followed by durable progress within one interval. Its bar is open for the same reason.
4. The League rule of section 4.2.2, which waits on measurement 1.
5. The hard ceiling's value, and the quantile and sample count a kind needs before its limit leaves the default (section 4.3). One candidate for the ceiling is the sweep's postgame day, 24 game hours (`app/progress_sweep.py:29`).

## 9. No behaviour change

The first PR added this note and nothing else, and the revision changes only this note. Bundle L is the one change in behaviour so far, a healthy hunt's budget as no quiet, section 4.3.1, built on the lead's ruling for the Seafoam case.

## 10. What the revision changed

| Item | Change | Measured |
|---|---|---|
| a. The bar | per rung: rungs 1 and 2 by game minutes lost per adventure per week, rung 3 near zero, rung 5 zero (5.4), with each rung's cost from the code (4.4.2) | the costs are read from the code, not measured. No number is set |
| b. The limit | from the goal kind's measured time to its own progress, under a fixed hard ceiling. "Twice the worst" is dropped (4.3, 6) | the healthy stretch lengths and rung gaps are measured, before #816. The samples the rule needs are not recorded yet |
| c. Per incident | rungs climb per incident, keyed by trigger, map and goal key (4.4.1) | not measured. The 15 store stretches at rung 5 are measured, how many came from unrelated trips is not |
| d. One definition | one durable-progress function for the ledger and `Quiet` (4.2.1) | the differences are read from the code |
| e. League wins | not durable by themselves, the rule open, the planner the seam (4.2.2) | the win rate in d8571b is measured. The seam is not |
| f. Truth | a hand-labelled sample with League laps, and live shadow rows (5.2.1), with defects a, b and c (5.5) | the defects are measured on the red-deep save. The sample does not exist yet |
