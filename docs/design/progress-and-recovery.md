# Progress and recovery

Status: proposal, 2026-11-29. No behaviour change. Every fact below was checked on main at 40a7f490, and every `file:line` is on that commit.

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
| StallWatch | both | no `progressed` high for 120 game minutes and 15 real minutes, repeat every 6 real hours, held during a boss attempt | HIGH alert, one `quiet` bundle, one reload in place | `stalls.py:25-100`, `config.py:44-49`, `runtime/emulator.py:426-468` | kept. Its reset input becomes the ledger's durable tier at the switch step. Its reload becomes rung 2 |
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
| LossLoop | both | a repeated loss to the same opponent | shadow only | `stalls.py:192` | kept in shadow |
| Supervisor ladder | both | each guard trip | PARK, RELOAD (League restart after 2 reloads in the League), report at 3, HOLD past 12 or on a loop, GIVE_UP past 12 when there is something to stand down | `runtime/supervision.py:195-293`, `STALL_RELOADS` `:47`, `MAX_RELOADS` `:55` | replaced by the ladder in section 4.4 |
| Planning monitor | both | a goal spends its budget, or 3 times its expected frames, with no progress event | `stand_down`, backoff 50,000 frames doubling, `LEGENDARY_RETRY` 36,000 linear to 180,000 | `planning/monitor.py:60-113` | kept. A stand-down during a quiet stretch counts as rung 1 |
| Invariant counters | both | `pc_churn`, `goal_flap`, `task_repeat`, `unknown_screen` past their limits (#805, #806) | a help request named by the class, once a run | `invariants.py` | kept. Section 6 adds the fifth |

### The app

| Guard | Signal and limit | Action today | Where | Fate |
|---|---|---|---|---|
| Frozen frame count | the worker's frame count stands still while not paused or trading, for `STALE_SECONDS` 60 | stop the worker, its exit schedules a restart | `app/supervisor.py:852-862`, `:893` | kept. It is liveness, not progress |
| Watchdog `stuck` | `stuck_seconds` at 900 | `stuck` problem | `app/watchdog.py:432-437` | kept, a frozen reading |
| Watchdog `no_progress` | the `_quiet` fingerprint (last achievement id, owned, badges, Hall of Fame, wins, areas, the improve row time) unchanged for 3600 PlayClock seconds, a new map or any Pokémon's experience above its window best resets it | `no_progress` problem | `app/watchdog.py:54`, `:442`, `:470-509` | replaced by the ledger's rung in status (section 4.5) |
| Watchdog `not_live` | PlayClock stands still for 900 real seconds | liveness alert, "Restart it" | `app/watchdog.py:56`, `:464` | kept, the one wall-clock check |
| Progress sweep | story: twice the slowest gap for the stage, at least 3 hours. Postgame: a day with no League win, Pokédex change or level up. Two stalls at one place within 3600 s. Full boxes quiet for 24 hours | `stalled` problem | `app/progress_sweep.py:28-48`, `app/watchdog.py:511-554` | reads the ledger's durable tier. Its stage gaps become the default expected quiet per stage |

### Offline runs

| Guard | Limit | Where | Fate |
|---|---|---|---|
| Scenario play | goal churn over its limit in 60 game minutes, a goal held too long, the invariant counters, `max_quiet` 90 game minutes, the battle timeout | `scenarios.py:914-964` | kept. Counts `quiet_unclimbed` (section 6) |
| Ladder gate | `GATE_QUIET` 20 game minutes with no progress, Gen II waiting counts as progress | `replay/rung.py:41`, `:509-549` | kept. Counts `quiet_unclimbed` |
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

Durable progress is the only thing that ends a quiet stretch.

1. Badges, event flags, Pokédex owned, League wins, a new species, a shiny, a hatch, a first-ever area.
2. A level-up, counted only when a Pokémon passes its own best level. A reload that replays the same level-up counts once, since the best survives the reload.
3. The journal whitelist, one list for both generations, made from definitions 3, 4 and 5 and the net kinds of definition 8.
4. The watchdog and the sweep read the same tier, so the hosted app and the worker agree on when a stretch began.

Activity never ends a stretch. It tells a frozen run from a circling one.

1. Experience, position, the screen, tiles explored, the Gen II `progress_key`.
2. A stretch with activity is circling. A stretch with none is frozen.
3. A frozen stretch climbs at the stuck limits, as the frozen guards do today. A circling stretch climbs at the expected quiet of its goal.

Level-ups are the open tension. Section 12 of goal-system.md kept the net kinds without levels, because "counting every level-up would count churn as progress again". The first replay also found that most of its false alarms were training with no `improve` rows. Counting a Pokémon's new best level, and nothing below it, answers both readings, since training to level 100 ends 99 times per Pokémon and replaying a level ends nothing. The replay in section 5 measures it both ways before anything acts.

### 4.3 The goal declares its expected quiet

Each goal declares how long it may run with no durable progress, in PlayClock frames.

1. The default is the StallWatch limit, 120 game minutes.
2. A hunt declares it from its expected encounters, the same rate section 4 of goal-system.md calls healthy while it stays at a quarter or more of expected.
3. A goal that waits on a clock or a condition declares the wait. That replaces the Gen II idle and waiting resets.
4. In the story the sweep's stage gaps are the default per stage. Postgame keeps the sweep's day as the ceiling.
5. Each limit comes from measured healthy runs at twice the worst healthy value, the rule the invariant counters used.

### 4.4 One ladder

Each rung is climbed at most once per quiet stretch. A stretch climbs its first rung at its limit, and each later rung one rung interval after the last. The interval comes from the replay, at twice the worst time a healthy run took to make durable progress after a rung.

1. Replan and bench the goal. Today: the Gen I `recover_stall` park, the Gen II PARK through `_parking`, a monitor stand-down, the Gen II `back_out`.
2. Reload in place. Today's `_reload_in_place`, retried at every autosave chance until one save is made, then loaded. In the League it is the League restart, as today.
3. Rewind to `before-stall.state` with the goal benched. It emits the `Rewind` event of goal-system.md section 6, so every ledger reconciles.
4. Restart the worker once, with a `restart` row in `stall_truth` whose source is `ledger`.
5. Park the adventure and alert once. Today's HOLD and the repeating stall alert become this one alert.

`_unstick` enters the same ladder. A frozen guard trip climbs the stretch's next rung instead of counting its own reloads. A loop (LoopGuard, HOLD today) climbs straight to rung 5, since no reload frees a loop. The 12 reload limit, the report at 3 and GIVE_UP go, because no stretch can climb more than five rungs.

### 4.5 The watchdog reads the rung

Worker status gains a `progress` block: the stretch's start frame, its limit, its tier (frozen or circling), its rung and the frame it climbed at. The watchdog's quiet problem becomes "rung 5 reached", and its `_quiet` fingerprint goes. Liveness, the frozen frame count and the `stuck` reading stay as they are.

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

### 5.3 Replayed live over the stalls

Row replay cannot say whether a rung frees a run. The live replay can.

1. Each saved stall bundle plays from its `before.state` headless (`replay/capture.py`), with the ledger allowed to act on the copy.
2. Each stuck scenario in `data/scenarios` plays the same way, and the run reports which still get stuck, as it does today.
3. Production runs are not frame exact (replayable-bugs.md), so a bundle replay shows that a rung can free that place, not that it freed the original run.

### 5.4 What the report counts

| Column | Meaning |
|---|---|
| False fires on healthy hunts | rungs the ledger would climb in a healthy stretch (5.2, item 4) |
| Misses on real stalls | true stalls with no rung by their limit plus one interval |
| Time to detect | median and worst, in PlayClock frames and wall minutes, beside `OldChecks` |
| Rungs per stretch | how often each rung would fire, and in 5.3 how often each freed the run |
| Level-ups | the first three columns with and without the best-level count of 4.2 |
| Held rise | the first three columns with and without `GEN1_HELD_RISE` |
| Hidden stretches | Gen II stretches today's idle and waiting resets hid, and how long each ran |
| `quiet_unclimbed` | the fifth counter's count per adventure (section 6) |

The bar is section 12's bar, unchanged: every labeled stall caught, at most one false alarm per adventure per week, and a median time to detect no worse than today. On top of it, `quiet_unclimbed` reads 0 in every bundle replay and every stuck scenario.

## 6. The fifth counter: quiet with no new rung

`quiet_unclimbed` counts a quiet stretch that went past its limit, or past its last rung, by more than one rung interval with no new rung climbed. It sits in `invariants.py` beside `pc_churn`, `goal_flap`, `task_repeat` and `unknown_screen`.

1. A stretch starts at the PlayClock frame of its last durable progress. A reload never moves it back.
2. Its first rung is due at its limit (section 4.3). Each later rung is due one interval after the last.
3. The counter counts once each time a due rung is overdue by one interval. A stretch at rung 5 is parked and alerted and counts nothing more.
4. Until the ladder acts, a climb is any of today's actions in the stretch: a `Supervisor.climb` result (PARK, RELOAD, HOLD, GIVE_UP), a `_reload_in_place` that loaded, a `recover_stall` park, a `back_out`, a monitor stand-down.
5. The limit is 0 in the ladder gate, the stuck scenario replays and the nightly soak, so one count fails them. The soak exits nonzero on it. A live worker asks for help named `quiet_unclimbed` once, as the other four classes do.

Reading the code, not measured, two of today's cases should count: a stretch whose one reload in place found the game unsaveable (the first of the four further facts in section 1), and a party that circles under level 100 with no durable progress, which `progressed` never lets go quiet. The step that adds the counter starts with a failing test for each.

The interval is not chosen yet. It comes from the replay in section 5, at twice the worst healthy value.

## 7. Steps, for the lead to order

Each is one PR. Agent time excludes CI and preflight.

1. The fifth counter and its two failing tests, counted in the gate, the scenarios and soak, with no limit moved on any other class. About 2 hours.
2. The ledger in shadow in both workers, with the `ledger` rows of section 5.1. About 4 hours.
3. `LedgerChecks` in the replay and the report of section 5.4 over the store copies, the dev data and the bundles. About 3 hours plus about 2 hours of run time.
4. If the bar is met: the guards and `_unstick` climb through the ledger, with the reload retry, the rewind rung and the restart rung. About 5 hours.
5. The watchdog reads the rung, its fingerprint goes, and the Gen II idle and waiting resets give way to declared quiet. About 3 hours.

## 8. Open questions

1. Level-ups: the best-level count of section 4.2, or none, decided by the level-up columns of section 5.4.
2. The keep list: step 4 changes what resets StallWatch, from `progressed` to the durable tier. That needs the lead's ruling at that step, not before.
3. The restart rung cannot be measured headless, since a headless replay has no worker to restart. Its only evidence is owner restarts in `stall_truth` followed by durable progress within one interval.

## 9. No behaviour change

This PR adds this note and nothing else.
