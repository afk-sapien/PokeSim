# Store busy writes

Status: proposal, 2026-12-04. No code yet. Counts are at main b555ea75. Achievements and the progress ledger are read at #877 (feat/one-achievement-function), whose section 11 sets the rule this note extends.

A write fails busy when another connection holds the database past the busy timeout. Today most such failures raise out of the call that wrote, and what that costs depends on where the call sat. This note groups every write by what losing it costs, picks one timeout and a journal mode, and gives one retry rule.

## 1. The write sites

One site is one write call or one `transaction()`, `durable()` or `with db` block. Writes inside a block count once. Store internals, the SQL helpers in `state/`, the replay tools and backup staging files are not counted. Their callers are.

| Database | May be dropped | Must retry | Atomic with another write | Total |
| --- | --- | --- | --- | --- |
| Adventure store, the worker's own connection | 39 | 70 | 25 | 134 |
| Adventure store, other connections | 1 | 0 | 2 | 3 |
| `app.sqlite` (registry, deletion, legacy import, backup) | 1 | 15 | 3 | 19 |
| `auth.sqlite` | 2 | 23 | 2 | 27 |
| Total | 43 | 108 | 32 | 183 |

The `app.sqlite` and `auth.sqlite` rows are split by function name, not read line by line.

1. **May be dropped.** The value is a cache, a prune, a counter that the next pass rewrites, or a diagnostic row. Examples: the journal prunes (`runtime/emulator.py:349-355`), `gen2/activity.py:151`, `shiny.py:146`.
2. **Must retry.** The value is state the run needs later and nothing else writes it again unless asked. Examples: the play clock (`runtime/emulator.py:614`), `runtime/preparation.py:242`, the bests key (`runtime/supervision.py:380`), the registry's adventure rows (`app/registry.py:173`).
3. **Atomic with another write.** The row only means something next to another row or a moved baseline. Examples: a journal entry and the snapshot it was diffed from (`store.py:119` through `runtime/emulator.py:466`), a catch receipt and its tally (`catches.py:81`), a reward's pending key and its durable block (`runtime/reward_delivery.py:333-334`, the same at `runtime/tm_purchase.py:103-104`), an adventure's deletion (`app/deletion.py:45`).

How each group handles a busy write today:

| Group | Raises out | Caught and dropped | Caught and retried |
| --- | --- | --- | --- |
| May be dropped | 34 | 9 | 0 |
| Must retry | 103 | 2 | 3 |
| Atomic | 29 | 0 | 3 |

The 6 retried sites are the progress events' goal watch (observe, flush and story flags in `progress_events.py`) and the ledger's stretch save (`runtime/ledger.py:296`). The 2 dropped "must retry" sites are the League history writes (`league_history.py:38`, `:65`). Once `history_recovered` is set they never run again.

Where a raised error lands:

1. The game thread: `loop_failed` logs it and runs the pass again 1 s later. The worker stops after `MAX_CONSECUTIVE_ERRORS` (10) failed passes in a row (`loop_errors.py:4`). That is a retry only for state the pass computes again.
2. A web handler: HTTP 500.
3. A trade call: an error to the coordinator.
4. Startup recovery (`runtime/participant.py:321`, `runtime/reward_delivery.py:246`): the worker fails to start.

## 2. Rows a busy database loses today

1. **Dropped on purpose.** Progress event rows at drain, reload and loss (`progress_events.py:187`, `:133`, `:144`), stall truth rows (bundle, help, restart, start and stop), League history.
2. **Lost because the baseline moved before the write.** Gen I journal entries: the previous snapshot moves before the entry is written (`runtime/emulator.py:518-570`). Gen II entries gated on `self.history` (map, catch, NPC trade, badge, `gen2/emulator.py:548-560`). Gen II entries diffed from `self.previous` are retried, since `previous` moves last (`gen2/emulator.py:606`), but entries written earlier in that pass can then be written twice.
3. **A claim commits first and its event comes later.** `gen2/returns.py:144`, `:207`, `legendary_returns.py:114`, `step_events.py:145` and the Champion counter's purchases. A busy event write loses the event and keeps the claim.
4. **A mark and its entry in two writes.** `pcvalue.py:750` and `gen2/legendary.py:18`.
5. **A hook's receipt.** A hook runs once per game event. A busy write raises out of it and the hook never fires for that event again: `catches.py:81`, `gen2/tracking.py:136`, `:153` and the activity tally (`activity_ledger.py:167`).
6. **`auth.sqlite`.** The audit row and the inbox notice each commit on their own, so a busy one loses the row while the action stands.

**The dropped event from the alert.** On 2026-12-04 at 08:00 UTC every hosted game was reported as not moving while another service on the host held the CPU at 100% for about 85 s. One Gen I worker, on the largest hosted store, logged nothing from 07:58 to 08:00:38. Then:

1. 08:00:38: the goal watch's encounter counts failed busy and were kept for the next decision. Nothing lost.
2. 08:00:43: an activity tally failed busy at `activity_ledger.py:167` and raised out of the emulator hook mid-tick. **One tally was lost** (one of wild, trainer, defeat, ball, item or bought, the log does not say which). This is group 2 item 5 above, still unhandled on main.
3. 08:00:45: the manager's supervisor check could not write the library summary to `app.sqlite` (`app/registry.py:334`). The next pass wrote it. No row lost.

The hosted logs reach back to mid-November and hold one more lost write: on 11-15 the goal watch emptied its pending encounter counts before a busy write. #634 fixed that on 11-16. Which connection held the store at 08:00 is not known. The candidates on a worker's store are the manager's progress sweep and a trade's receipt read (section 3).

## 3. The busy timeout

**Today.** No `PRAGMA busy_timeout` anywhere. Every wait comes from `sqlite3.connect(timeout=)`. Writers all wait 5 s, set in three places:

1. `state/schema.py:237`, the default of `schema.connect`, used by `Store` and every other adventure connection.
2. sqlite3's own default, for `app/registry.py:55` (`app.sqlite`) and `app/auth.py:129` (`auth.sqlite`).
3. An explicit 5 at `stall_truth.py:107`.

Two manager readers wait less: the trade receipt at 0.1 s (`app/coordinator.py:359`) and the progress sweep at 0.5 s (`app/progress_sweep.py:95`).

**Proposal.** One constant, `BUSY_SECONDS = 5.0`, in `state/schema.py` next to `connect`. The registry, auth and stall truth connections pass it. The value stays 5 s. With section 4's journal a reader never waits on a writer, so the two short reader waits have nothing left to guard and take the same constant.

## 4. The journal: WAL, yes

**Today.** No `journal_mode` anywhere, so all three databases use the rollback journal (`delete`). The hosted stores confirm it. `synchronous` is FULL by default and nothing lowers it. The comment at `app/registry.py:131` about a write-ahead log is stale.

Under the rollback journal a reader blocks a writer. The progress sweep reads each running adventure's store every 300 s through 6 statements. The slowest finds the last catch by walking `events` back from the newest row: 54 to 70 ms warm on deep Gen II stores, 560 ms cold on a deep Red store of 157,000 events. A worker commit that lands during that read waits for it, and a slow host stretches the read.

**Measured** on a whole copy of a hosted Gen I store (196 MB, 144,596 events, 105,306 progress rows), with main's `Store`: 2,000 commits of one 5.2 KB key and one progress row each, two runs. The local disk and a running gate make these timings relative, not the hosted disk's numbers.

| Measure | Rollback journal (today) | WAL, synchronous FULL | WAL, synchronous NORMAL |
| --- | --- | --- | --- |
| Commit median / p99, ms | 11.5 to 13.0 / 34 to 35 | 3.0 to 6.0 / 12.7 to 14.8 | 0.12 to 0.16 / 4.3 to 6.0 |
| Commits failed busy while a reader held a 2 s read, 20 ms timeout, of 2,000 | 1,919 and 1,930 | 0 and 0 | 0 and 0 |
| Key read median, µs | 45 | 42 | 43 |
| Last 1,000 progress rows, median ms | 1.6 to 2.0 | 1.7 to 1.9 | 1.6 to 1.7 |
| Largest `-wal` file, no reader / with reader | none | 4.1 / 7.0 MB | 4.1 / 5.8 MB |
| Checkpoint, ms | none | 4.0 to 9.4 | 7.8 to 20.9 |

With no pause between commits, WAL still failed none, but its file grew to 12 MB (FULL) and 59 MB (NORMAL) because checkpoints could not keep up. A worker commits far slower than that.

**Proposal.** WAL for the adventure stores and `app.sqlite`, with `synchronous` left at FULL. It removes the case where a reader blocks a writer, at a cost of a few MB of `-wal` per running store and checkpoints of a few ms. NORMAL is faster still, but it can lose the last commits on a power cut, and `durable()` exists to prevent exactly that, so it is not proposed. `auth.sqlite` is small and written by one connection, so it can stay as it is.

**What WAL does not fix.** Two writers on one store at once still wait on each other: the legacy pair trade writes a worker's store from another connection (`trade/pair.py:134`, `trade/event.py:146`). A commit that waits on its own disk sync when the host stalls is slow, but it is not busy.

**What WAL needs.**

1. Every copy goes through the backup API or takes the `-wal` file with it. `Store(read_only=True)`, `schema.copy`, the registry and the backup's `app.sqlite` already use the backup API. The backup copies adventure folders whole with the workers stopped, so a `-wal` left by a crash goes with its store. A restore must keep the two together.
2. A read-only connection to a WAL store needs the `-shm` and `-wal` files or a folder it may write. A stopped adventure's store after a clean close has neither file, and `Store(read_only=True)` must still open it.
3. The mode is set once, on the first writable connection in `schema.connect`, which already migrates the file.

## 5. The retry rule

Section 11 of `achievement-credit.md` gives the rule for Achievements and the ledger: every reason comes from memory on the reading that earned it, each write waits behind one dirty flag and is tried again at the next pass, and nothing is marked seen in a way that loses the reason. This note applies the same rule to every group.

1. **May be dropped.** Catch busy, log it once per minute, go on. No caller raises a busy error out of the pass. One helper in the store does this, so the 34 sites that raise today need no code of their own.
2. **Must retry.** The value stays in memory behind a dirty flag and is written at the next pass. The pass that failed keeps playing. A hook never writes. It queues its row with its receipt, and the pass writes both. That closes the activity tally from the alert.
3. **Atomic.** The rows that belong together are one transaction, and the in-memory baseline moves only after that transaction commits. A busy one rolls back whole and the next pass computes the same rows again. The Gen II `previous` already works this way. Gen I's snapshot, Gen II's `history`, the claims and their events, and the split marks move to it. A pass writes its journal entries in one transaction, so a retry can no longer write half of them twice.
4. **The bound.** A pending write older than 60 s stops the worker, the same as ten failed passes today (10 times a 5 s wait plus the 1 s pause). The supervisor restarts it as it does now.
5. **Outside the game thread.** A web handler returns 503 with a retry hint instead of 500. A trade call returns its error to the coordinator as now. Startup recovery fails the start as now, and the supervisor's restart is the retry.

### Achievements and the progress ledger

At #877 both follow rule 2 already. `Achievements.flush` (`runtime/achievement.py:244`) writes the bests, the three tables, the most held, the copies, the story flags and each new flag's `event` row in one transaction, catches busy only and keeps its dirty flag and queued rows. `ProgressLedger._save` (`runtime/ledger.py:274`) writes the stretch, the queued climb rows and main's levels and most held in one transaction and tries again at the next call. Against main, #877 moves the bests key from raising out to retried, and the ledger's climb rows from dropped to retried.

Section 11 leaves two limits to this note:

1. **A flag can reset the live clock twice.** It needs a busy flag write, then a worker crash, then a resume from an autosave before the flag (`emulator.py:243`). The flag is then new to both the game and the kept flags. WAL makes the busy write rarer, and the cost is one extra reset of the stall clock. This note proposes no change.
2. **A busy read of today's guard rows can drop one guard's shadow climb.** `ledger.tripped` (`runtime/supervision.py:290`) reads the guard rows before it moves the rung, and no later look retries a guard's trip. That read is on the worker's own connection and waits only on another connection's write. Under WAL a reader never waits on a writer, so the read cannot fail busy. If WAL is refused, the trip is queued behind the ledger's dirty flag like a climb row.

## 6. Order of work

Each step is one PR with its failing test first.

1. The one constant and WAL. Tests: a store held by a long read takes a worker commit, a stopped WAL store opens read-only, a backup and restore keep a crashed store's `-wal`.
2. The store's busy helper for group 1 and the 60 s bound.
3. Hooks queue their rows (the activity tally, catch and Gen II tracking receipts).
4. Baselines move after the commit: Gen I journal, Gen II `history`, the claims, the split marks.
5. The web 503 and `auth.sqlite`'s audit and inbox rows in the action's transaction.

## 7. Questions

1. WAL for the adventure stores and `app.sqlite`, with `synchronous` FULL?
2. The 60 s bound for a pending write before the worker stops?
3. Does the League history's one-time recovery (`league_history.py:38`, `:65`) retry like any other write, or stay dropped?
