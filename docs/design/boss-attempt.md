# A boss attempt as one transaction

Status: closed, measured 2026-12-04, reopen only on a real case. Nothing here is built, and this branch stays unmerged. The outside review of this note (appendix) found its rule cannot be met as written. The lead then had the six weak spots that PR #877 lists under "Boss attempts: unchanged from main, known weak" measured on real runs. None did harm, so main keeps its attempt code as it is.

## Measured, 2026-12-04

The measurement read the eight running hosted adventures, read-only, and the ladder gate run of the heal loop PR (215 runs). It found 19 lost boss attempts, all in the League: 6, 1 and 12 in three adventures, and none in the other five. 18 blacked out and 1 reloaded.

| #877 weak spot | Count | How it was read |
|---|---|---|
| 1. A lost run trips the stall alert at once | 0 of 19 | no stall alert and no capture in the 15 real minutes after a loss row |
| 2. A stretch captured again after a loss | 0 | no capture after a loss starts at the same quiet frame as an earlier one |
| 2. The kept save is from inside the lost fight | not countable | only the 1 reload loss loaded a save, and the store does not say which |
| 3. A lost room fight keeps its credit outside live | 2 of 215 ladder runs | a League goal followed by `train_league`, both Gen I, no reload in either |
| 4. Holds that load nothing write loss rows | 0 of 19 | every loss row has a blackout or a reload row within 30 seconds |
| 5. A busy database skips the stall watch's loss | 0 | no "database is locked" inside `lost` in the kept logs, which cover one of the 19 losses. No capture came right after a loss |
| 6. A restart during an attempt forgets it | 0 of 19 | no restart row in the hour before a loss |

Reopen on a real case: a loss row followed by a wrong alert, a second capture of one stretch, a reload into the lost fight, or loss rows with no load between them.

Earlier status: proposal, 2026-12-04, no behaviour change. Every `file:line` is on main at c3d01630. A line marked "ref" is on `ref/boss-attempt-round3` at 07523d9d, round three of PR #877. The outside review read 0177940d, so its line numbers differ.

PR #877 grew four rounds of save and restore code for a lost boss attempt. The outside review found five new bugs, each from a round three fix. The lead ruled no more patches. #877 merges with attempts exactly as on main. This note comes first, then one generated test, then the code.

## 1. Participants

A participant holds state that a lost attempt must give back. Section 2 has one row for each of the eleven.

Knowledge is what the run has seen. It commits the moment it is seen, whatever the outcome:

1. The `Achievements` bests and the story flags seen (ref `runtime/achievement.py:75`, on main `BEST_KEY` at `runtime/supervision.py:380`).
2. The ledger's journal rows and its `after` cursor (`runtime/ledger.py:214-216`).
3. The watches' race marks, `raced` and `checkpoint` (ref `scenarios.py:462-465`).
4. LoopGuard `scanned` (`stalls.py:353`).

The Achievements tables are knowledge because a reload replays the attempt. If a lost attempt's bests were forgotten, the replay after the reload would earn them again. Every loss and reload would then read as progress. That is the 12 hour Lance loop `watch_boss` was written for (`runtime/supervision.py:389-391`). Knowledge only says what was seen. Whether a sighting moves a clock is each participant's own question, and that is what the attempt holds back.

Changes from the outline:

1. Added `invariants.Quiet` (`invariants.py:147`). An in-room durable gain ends its stretch on main and in round three, and a loss never gives it back.
2. Dropped the race marks, the ledger rows and LoopGuard `scanned` as participants. They are knowledge.
3. Dropped `StallWatch.earned`. It exists only in round three, and the effect list replaces it.
4. LoopGuard `checked` holds no effect. It is a scan cache, cleared at every settle.
5. The gate is a caller, not a participant. `GateWatch` (`replay/rung.py:510-540`) wraps the two scenario watches.

## 2. What each participant does today

"Fix" means main is wrong too. "New" means main has no attempt rule for it.

| # | Participant | Main, in a lost attempt | Round three | The rule requires | Kind |
|---|---|---|---|---|---|
| 1 | Ladder: `reloads`, `exhausted`, `league` | `held` set at `runtime/supervision.py:398`. A credit resets the ladder in place and saves it (`:383`). `lost` takes the max back (`:425-427`) | `_start_over` and `_keep_ladder` (ref `runtime/supervision.py:332`, `:341`) and `unkept` | the credit's reset is an effect at its frame. Climbs, give-ups and call-offs commit at once as increments. A win replays the reset at its frame | fix: a restart keeps the saved reset |
| 2 | Loss row and `LossLoop` | written after the ladder save, in their own commits (`:428-434`) | the same, four commits per loss | written in the settle transaction | fix: a partial settle |
| 3 | Stall clock: `frame`, `since` | held at `stalls.py:51`, put back at `:58-62` | a six-field tuple (ref `stalls.py:64`). The window restarts when `earned` (ref `:80-84`) | in-room progress is an effect at its frame | as main |
| 4 | Stall marks: `alerted`, `captured`, `fresh` | progress clears them (`stalls.py:44-45`). A loss puts back `alerted` as it was at entry and leaves the other two | all three in the tuple, so a capture inside is undone (bug 1) | each is dated by the stretch it fires for | fix: a second capture and a repeat alert |
| 5 | Before-stall save | `keep_before` has no veto (`runtime/capture.py:27-40`, called at `runtime/emulator.py:348`). An in-room autosave replaces the save | vetoed while `stall.held` is set (ref `runtime/capture.py:35`) | reads the committed `fresh`, since a replaced file cannot be put back | fix |
| 6 | LoopGuard `since` | `hold` and `lost` at `stalls.py:276-296`. The scan reads the current `since` (`:309`) | the scan reads from `held` (ref `stalls.py:328`). A return confirmed inside moves `since` (ref `:385-388`) (bug 2) | each move is dated by its row id. The scan reads the committed view | new |
| 7 | Ledger stretch: `since`, `rung`, `due`, `last`, `acted`, `hiding` | no attempt rule. An in-room durable row ends the stretch (`runtime/ledger.py:140`, `:214-216`) | `attempting` and `ended`, `_start` (ref `runtime/ledger.py:175-177`), `lost` (ref `:266-283`) (bug 5) | a row at or after the entry row is an effect | new |
| 8 | `Quiet`: `since`, `rung`, `due` | no attempt rule (`invariants.py:193`, `:207`) | credit from `achieved` (ref `invariants.py:526`), never given back | in-room gains are effects | new |
| 9 | Scenario watch clocks | no boss rule. `Gen1Watch` (`scenarios.py:510`, `observe` `:607-620`), `Gen2Watch` (`:635`, `observe` `:714-758`) | their own `Supervisor` and `StallWatch` (ref `scenarios.py:535-536`). `reset` calls `lost` (ref `:544`) | the same `Attempt` as live | new |
| 10 | `find_stalls` open stall | no boss rule (`replay/find_stalls.py:100-112`) | `pending` (ref `replay/find_stalls.py:131-137`) holds the stall (bug 4) | only the recovered line waits for the settle. A loss reopens the stall, merged with any stall noticed inside, at the earliest start | new |
| 11 | `stage_ladder` progress frame | no boss rule (`tools/stage_ladder.py:240-250`, `_prune` `:323`) | prunes by `watch.clock.held[0]` (ref `tools/stage_ladder.py:249`) | prunes by the committed progress frame | new |

## 3. The rule

1. An attempt opens at the reading that sees the boss, and it owns that reading's gains. Both workers call `_watch_boss` before `_note_progress` (`emulator.py:491`, `gen2/emulator.py:597`), so main already does this.
2. The entry row id is the last journal row id before the opening reading writes anything. Gold journals a first-visit map at `gen2/emulator.py:550`, before `_watch_boss`, and that row belongs to the attempt.
3. An effect belongs to the attempt by when its cause happened, never by when it was seen. A cause with a PlayClock frame is dated by its frame. A journal row has no frame, so it is dated by its row id against the entry row id.
4. A loss undoes exactly the attempt's effects. Anything dated before entry stays, even when it was first read inside the room.
5. A win commits the effects in frame order, as if there had been no attempt.
6. Knowledge (section 1) commits at once in both cases.

Each participant has two views:

1. The current view is the committed state plus the open effects. The quiet check, the alert and `capture_due` read it, as on main.
2. The committed view leaves the open effects out. `keep_before`, the guard scan and the climb read it.
3. A rung that loads a save, or a blackout, ends the attempt, so the attempt settles as lost first, as main's `_unstick` does (`emulator.py:684-685`, `gen2/emulator.py:801`). Nothing else settles a loss.
4. Park, hold and give-up load nothing. Main settles a loss before them too. Here they leave the attempt open.
5. A park, hold or give-up climbed inside an open attempt is caused by it, but a later loss keeps the rung. The ladder does not go back to its state from before entry, for three reasons:
   1. The climb reads the committed ladder and fires on quiet in the current view, which holds every in-room gain. A loss only takes gains away, so the quiet that fired the climb still stands.
   2. The rung has already acted in the game: a park walked away, a hold kept the fight going, a give-up set a goal aside. A loss cannot take that back, as it cannot put back a replaced save (section 2, row 5).
   3. Back at the ladder from before entry, the next stall climbs the same rung again. A run of holds in one fight would repeat, as main's loss before every climb lets it today.

   So a climb commits at once as an increment. A win applies it in frame order with the attempt's effects: a reset from an in-room gain before the climb comes first, and one after the climb clears it.

## 4. The protocol

1. Begin. The Supervisor records the boss, the entry frame and the entry row. It writes the open record under kv `boss-attempt-v1` in one transaction: an attempt id, the boss, the entry frame and row, and the committed values of the participants that keep state in the store.
2. Effects. A participant that sees a gain asks the attempt to date it. A cause inside the attempt joins the record's effect list with its owner, kind, frame or row, and value. Nothing changes in place. A cause outside applies at once, as today.
3. Settle order. The ladder, the loss row and `LossLoop`, the stall clock and marks, LoopGuard, the ledger stretch, `Quiet`, then the caller's own clock. Each participant computes its new committed values from the record. Memory does not change yet.
4. One write. The closed record, `supervisor-ladder-v1`, `progress-ledger-v1` and the loss row go in one `store.durable()` transaction (`store.py:282-305`). Memory changes only after the commit.
5. A busy save raises before anything changes, so the attempt stays open and whole. The next reading retries the settle with the same attempt id. A closed record with that id means the retry has nothing left to do, so a commit whose return was lost writes no second loss row. Bug 3 is a partial settle: `held` was cleared, then a save raised before the stall and the guard put their clocks back.
6. Restart. A starting worker reads `boss-attempt-v1`. An open record brings the attempt back with its effects. The worker's first load is a reload, so the attempt settles as lost unless the loaded save is in the boss's room at or after the entry frame.
7. The rewind case. A restart whose first load is a save from before the entry frame, even one in the same room from an earlier attempt, settles the attempt as lost. It writes one loss row and drops every effect in the record.
8. The record is kv `boss-attempt-v1`, with its own entry in `state/domains.py` beside `supervisor-ladder-v1` (`state/domains.py:104`). It is owned by `pokesim.runtime.attempt` and reset by both restarts, so a new game deletes it.

The restart covers the holes in the review's section 3:

1. The Supervisor starts with `held=None` (`runtime/supervision.py:242`). The record now says an attempt is open.
2. A credit's ladder reset is saved in place (`:383`), so a restart keeps it. The reset is now an effect, saved only by a win.
3. LoopGuard starts fresh (`emulator.py:129`, `gen2/emulator.py:202`), and its first scan takes the newest real progress row through `journal.marked` (`stalls.py:345-349`), even the attempt's trainer row. That scan now stops `since` before the entry row.
4. The ledger's saved state leaves out `attempting` and `ended` (ref `runtime/ledger.py:292`). Its in-room stretch end is now an effect in the record.
5. StallWatch and `Quiet` live in memory and start a new stretch on restart, as today (`emulator.py:127`, `gen2/emulator.py:200`). Their inputs after the restart are dated against the restored attempt.

## 5. One Attempt object

The Supervisor owns one `Attempt` in `runtime/attempt.py`. The workers, the gate, the scenarios, `stage_ladder` and `find_stalls` reach it through their Supervisor. Today the rule has six copies: `Supervisor.held`, `StallWatch.held`, `LoopGuard.held`, the ledger's `attempting` and `ended`, `find_stalls`' `pending`, and the watches' own Supervisor.

1. `begin(boss, frame, row)` writes the open record.
2. `inside(frame=None, row=None)` says whether a cause belongs to the attempt.
3. `effect(owner, kind, value, frame=None, row=None)` holds a provisional effect, or returns False so the owner applies it at once.
4. `committed(owner)` and `current(owner)` are the two views.
5. `settle(won)` runs section 4 steps 3 to 5 and returns False on a busy store.

A participant gives two functions: its committed state for the record, and how its effects apply on a win. A loss needs nothing from it, since nothing changed in place.

| Bug | The snapshot or the dating at fault | With one Attempt |
|---|---|---|
| 1, a second capture and reload | The tuple (ref `stalls.py:64`) copied `captured` at entry. `capture_due` then set it for the outside stretch (ref `:124-126`), an effect dated by when it was seen. The loss put None back (ref `:80-84`) | the capture is dated by its stretch, which began before entry. It commits at once, and a loss leaves it |
| 2, a false hold | `hold` copied `since` at entry (ref `stalls.py:292-297`). A return earned before entry and confirmed inside moved `since` (ref `:385-388`). The scan still read from `held` (ref `:328`), and the loss put the old cursor back (ref `:312`) | the return is dated by its row id, before the entry row. It commits, and the scan's committed view includes it |
| 3, a busy loss save | `held` was cleared (ref `runtime/supervision.py:419`) before `_save` raised (ref `:426`), so `stall.lost` and `guard.lost` (ref `:428-430`) never ran. The veto (ref `runtime/capture.py:35`) then blocked every checkpoint, and the next entry kept the stale tuple | one write, memory after the commit, a retry by id, and no veto |
| 4, find_stalls waits out its budget | `pending` (ref `replay/find_stalls.py:131-137`) keeps the stall open. No new stall is noticed, so no escape starts (ref `:147`), and the give-up waits (ref `:181`) | the escape and the give-up read the current view. Only the recovered line waits for the settle. A loss drops the line and reopens the stall, merged with any stall noticed inside, at the earliest start |
| 5, the ledger erases a checkpoint | `_start` (ref `runtime/ledger.py:175-177`) dated a row from frame 900, before entry, by the `attempting` flag when it was read (ref `:186-197`). The loss (ref `:266-283`) rolled it back after `after` had passed it | the row is dated by its row id against the entry row. A row from before entry commits |

## 6. Write cost

Measured on 2026-12-04:

1. A copy of the largest adventure store in the newest host backup, from 2026-12-03: 588 MB. It was opened with the real `schema.connect` and written through the `Store` paths copied from `store.py:93-94` and `:248-305`.
2. journal_mode DELETE, synchronous FULL, page size 4096, on the NVMe data disk.
3. Run at `nice -n 15` and idle IO priority while a deploy smoke held the load average near 6. A live worker sees about this much contention.
4. The four shapes interleaved, 50 ms apart, in two batches of 60 and 100 runs.

The begin writes the record alone (2.4 KB). The settle writes the record, the ladder (139 bytes), the ledger (2.5 KB) and the loss row in one transaction. Round three's loss writes the ladder, the ledger, the loss row and the ladder again, in four commits.

| Shape | Batch 1: median, p90, worst (ms) | Batch 2: median, p90, worst (ms) |
|---|---|---|
| Begin, `transaction()` | 9.0, 11.8, 111.1 | 15.4, 28.3, 53.0 |
| Settle, `durable()` | 9.0, 13.2, 60.5 | 15.5, 26.2, 48.5 |
| Settle, `transaction()` | 9.5, 11.8, 48.0 | 13.9, 27.1, 68.4 |
| Round three loss, 4 commits | 35.0, 43.2, 217.7 | 65.1, 117.4, 158.8 |

1. One settle costs about a quarter of round three's loss, since a DELETE journal pays its syncs once per commit.
2. `durable()` costs no more than `transaction()`, since the connection already runs at synchronous FULL. The settle uses `durable()`.
3. An attempt is one boss room: a gym leader or a League member. Postgame time is mostly League runs. A run is about 25 game minutes and holds at most five rooms, so at most ten attempt writes: five begins and five settles.
4. That is under 0.2 s of writes per League run at the batch 2 median, and under 0.9 s if every write hit the worst.
5. A first run on a 577 MB synthetic store under a heavy gate (load near 15.6) gave a settle median of 16.6 to 31.7 ms, the same quarter of round three's loss.

## 7. The generated test

One module, `tests/test_boss_attempt.py`. No emulator and no ROM.

1. Seeds. `random.Random(seed)` from the standard library, seeds 0 to 399 per caller. No hypothesis. A failure prints the seed and its step list.
2. Steps. A sequence of 4 to 30 steps drawn from enter, gain inside, gain outside observed inside, capture, guard scan, busy save, restart, win and lose. "Gain outside observed inside" is a row or frame from before entry, first read after it. "Busy save" makes the store's next write raise `sqlite3.OperationalError('database is locked')`. "Restart" rebuilds the caller from its store. Win and lose apply only to an open attempt.
3. Callers. Seven, each driven through the functions it calls today, with a stub host and a real store in a temp folder. `find_stalls` and `stage_ladder` run their loop bodies inline, so the test PR moves one reading of each into a function, with no behaviour change.
4. Reference model. A plain fold over the steps. It applies knowledge at once, keeps each effect with its frame or row, and drops a lost attempt's effects dated at or after its entry.
5. Checks. After a loss, the caller's state equals the model on the sequence minus the attempt's own effects. After a win, it equals the model on the sequence with the enter and win steps removed.
6. Pinned bugs. `PINNED` maps each of the five bugs to one seed index that fails with that bug on round three. The test PR runs the generator once against `ref/boss-attempt-round3` to find them. Each pinned sequence is also written out as a fixed case, so a change to the generator cannot lose it.
7. On main, bugs 1 to 3 have a cause of the same kind. Progress inside clears `captured` and a loss leaves it cleared (`stalls.py:45`). A loss puts LoopGuard `since` back past a return confirmed inside (`stalls.py:296`). `lost` clears `held` before a save that can raise, so the stall watch and the guard keep their clocks (`runtime/supervision.py:424-438`). Bugs 4 and 5 have no rule on main, so their seeds fail there only when the sequence holds an in-room gain. The test PR says which pinned seed fails on main, and by which cause.
8. Named cases, written out beside the pinned seeds:
   1. The rewind case (section 4, step 7), and its twin: a first load in the room after entry keeps the attempt open.
   2. The climb case: a hold climbed inside, then a loss. The rung stays (section 3, rule 5).
   3. The merge case: a loss reopens a recovered stall while a stall noticed inside is open. `find_stalls` keeps one stall, at the earlier start.

The state each caller exposes for the comparison:

| Caller | State compared |
|---|---|
| Live Red | ladder, loss rows and `LossLoop`, stall clock and marks, the before-stall save's frame, LoopGuard `since`, ledger stretch, `Quiet` |
| Live Gold | the same as live Red |
| The gate | `GateWatch`'s progress frame and its credit count |
| Red scenario | the `Gen1Watch` clock, `frame` and `since`, and `raced` |
| Gold scenario | the `Gen2Watch` clock and `raced` |
| `stage_ladder` | `progress_frame` and the rolling saves left after `_prune` |
| `find_stalls` | the open stall, its recovered line, and the escape and give-up counts |

## 8. Order of work

Closed with the note on 2026-12-04, kept as it was planned.

1. The test PR: the generator, the model, the seven callers' step functions and the pinned seeds. Each failing caller is marked xfail with its bug number.
2. The Attempt PR: `runtime/attempt.py`, the `boss-attempt-v1` record, begin, the one-write settle and the restart. The ladder and the loss row move onto it first, since they are the settle write. Bug 3's marks come off.
3. One PR per participant, in settle order: the stall clock and marks with `keep_before` (bug 1), LoopGuard (bug 2), the ledger (bug 5), `Quiet`, the scenario watches and the gate, then `find_stalls` (bug 4) and `stage_ladder`.
4. Each participant PR removes its xfail marks and deletes the copy of the rule it replaces.
5. When the last mark is gone, the rule has one copy, and `ref/boss-attempt-round3` can be dropped.

## 9. Rulings

Decided by the lead on 2026-12-04:

1. The climb. Only a rung that loads a save, or a blackout, settles the attempt as lost. Park, hold and give-up leave it open, and a later loss keeps their rung (section 3, rules 3 to 5). This replaces main's loss before every climb and round three's `_keep_ladder` and `_start_over`. It also ends the loss rows a run of holds in one fight writes on main.
2. The record. kv `boss-attempt-v1` with its own `state/domains.py` entry, deleted by a new game, and settled as lost by a restart whose first load is outside the room (section 4, steps 6 to 8).
3. `find_stalls`. Merge: one stall with the earliest start, since two records for one quiet stretch is the duplicate this note exists to prevent.

## Appendix: outside review of this note

The review is `/dev/shm/review-out/astra/REPORT-NOTE.md`. Its twelve findings:

1. The open record cannot reconstruct the work done since entry
2. A failed or ambiguously acknowledged commit needs recovery on the same connection
3. A room, an attempt and a successful load have different boundaries
4. One entry row cannot date both streams, and some producers discard the cause date
5. LoopGuard can resurrect a lost return or consume a real one
6. A win cannot replay a reset around an action whose choice depended on the other view
7. A capture mark and the action it paid for have different lifetimes
8. Knowledge changes later decisions, and the live participant inventory omits decision state
9. The finder and ladder forget escalation history on a provisional gain
10. Disposition of the earlier loss regressions
11. The test needs five concrete witness sequences and observations before settlement
12. A pair of typed states can replace the generic effect registry
