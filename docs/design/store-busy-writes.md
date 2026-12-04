# Store busy writes

Status: proposal for PR 1, revised 2026-12-04 after review. No code yet. Line numbers are at main b555ea75.

A write fails busy when another connection holds the database past the busy timeout. Measured on a copy of a large store, the rollback journal fails about 1,920 of 2,000 commits behind a 2 s read and WAL fails none (section 2). So PR 1 is small:

1. WAL with `synchronous` FULL, and one busy timeout in one place.
2. Every copy of a store made WAL-safe, each fix with a failing test first.
3. A hook never raises out of a busy write, and its receipt and its tally commit together.

Everything else waits for a count of busy errors after the deploy (section 6). Section 5 lists what waits and why.

## 1. The alert

On 2026-12-04 at 08:00 UTC every hosted game was reported as not moving while another service on the host held the CPU at 100% for about 85 s. One Gen I worker, on the largest hosted store, logged nothing from 07:58 to 08:00:38. Then:

1. 08:00:38: the goal watch's encounter counts failed busy and were kept for the next decision. Nothing lost.
2. 08:00:43: an activity tally failed busy at `activity_ledger.py:167` and raised out of the emulator hook mid-tick. **One tally was lost.** The hook runs once per game event, so nothing tries it again.
3. 08:00:45: the manager's supervisor check could not write the library summary to `app.sqlite` (`app/registry.py:334`). The next pass wrote it.

Which connection held the store is not known. The candidates are the manager's progress sweep and a trade's receipt read, both readers. Under the rollback journal a reader blocks a writer.

## 2. WAL and the busy timeout

**Today.** No `journal_mode` anywhere, so every database uses the rollback journal. `synchronous` is FULL by default and nothing lowers it. Writers wait 5 s, set in three places: the default of `schema.connect` (`state/schema.py:237`), sqlite3's own default for `app/registry.py:55` and `app/auth.py:129`, and an explicit 5 at `stall_truth.py:107`.

**Measured** on a whole copy of a hosted Gen I store (196 MB, 144,596 events, 105,306 progress rows), with main's `Store`: 2,000 commits of one 5.2 KB key and one progress row each, two runs. The local disk makes these timings relative.

| Measure | Rollback journal (today) | WAL, synchronous FULL | WAL, synchronous NORMAL |
| --- | --- | --- | --- |
| Commit median / p99, ms | 11.5 to 13.0 / 34 to 35 | 3.0 to 6.0 / 12.7 to 14.8 | 0.12 to 0.16 / 4.3 to 6.0 |
| Commits failed busy while a reader held a 2 s read, 20 ms timeout, of 2,000 | 1,919 and 1,930 | 0 and 0 | 0 and 0 |
| Key read median, µs | 45 | 42 | 43 |
| Largest `-wal` file, no reader / with reader | none | 4.1 / 7.0 MB | 4.1 / 5.8 MB |
| Checkpoint, ms | none | 4.0 to 9.4 | 7.8 to 20.9 |

**Proposal.**

1. WAL for the adventure stores and `app.sqlite`, `synchronous` left at FULL. NORMAL can lose the last commits on a power cut, which `durable()` exists to prevent. `auth.sqlite` is small, has one connection, and stays as it is.
2. `BUSY_SECONDS = 5.0` in `state/schema.py`, the default of `schema.connect`. The registry, auth and stall truth connections pass it. The value does not change.
3. The two manager readers keep their short waits: the trade receipt at 0.1 s (`app/coordinator.py:359`) and the progress sweep at 0.5 s (`app/progress_sweep.py:95`). WAL can still return busy to a reader during recovery, the last connection's close and exclusive locking, and both already fall back (`app/coordinator.py:365-367` returns `{}`, `app/watchdog.py:524-525` keeps the cached reading).
4. The mode is set and read back in two places: the writable path of `schema.connect`, after `migrate`, and the registry next to its `synchronous=FULL` (`app/registry.py:69`). A store that does not come back as `wal` logs once and opens in its old mode, which loses nothing, and the next open tries again. The switch fails only while another connection is inside a read, and both readers finish well inside 5 s. Once set, the mode stays in the file.
5. `-wal` and `-shm` take the database file's mode, checked: `app.sqlite`'s 0600 holds for both.

**What WAL does not fix.** Two writers on one store still wait on each other: the legacy pair trade writes a worker's store from another connection (`trade/pair.py:134`, `trade/event.py:146`), and the trade paths that open a peer's store writable migrate an older one (`trade/service.py:63`, `trade/pair.py:72`, `trade/event.py:55`, `:72`). A commit that waits on its own disk sync when the host stalls is slow, but not busy.

## 3. Copies of a store

**The rule.** A WAL database is its file plus `-wal`. A copy is safe when it is made through the backup API from an open connection, or when it copies a stopped store's whole folder into a clean destination. A restore replaces the whole family: the destination's `-journal`, `-wal` and `-shm` go before the database is put back, or SQLite plays the stale `-wal` into the restored file. Checked with SQLite 3.46.1 (the deployed image) and 3.53.1 (the venv): a stale `-wal` beside a restored store is replayed, and a backup API copy keeps a row that is only in `-wal` while a plain file copy loses it.

**Unsafe today, fixed in PR 1.** Each fix lands with a failing test first, and all of them land before WAL is turned on.

| Site | What goes wrong | Fix and its failing test |
| --- | --- | --- |
| `tools/deploy_host.sh:221-223`, recovery after a failed deploy | Deletes only `*.sqlite-journal`, then untars over the folder. The failed image's `-wal` stays beside the restored database and its pages come back. | Delete `*.sqlite-journal`, `*.sqlite-wal` and `*.sqlite-shm` under `app` before the untar. Test in `tests/test_deploy_host.py` beside line 348: the failed image leaves a `-wal` with its own row, and after recovery that row is absent while a row only in the backup's `-wal` survives. |
| `docs/operations.md:315-316`, going back to 0.6.x | "restore that copy as `app.sqlite`" leaves any `app.sqlite-wal` in place. | With PokeSim stopped, remove `app.sqlite-wal` and `app.sqlite-shm`, then put the copy in place. Text only. The deploy recovery test proves the same delete-then-place step. |
| `tools/live_soak.py:162`, `:165`, reading which adventures run | Extracts `app/app.sqlite` alone, so a registry row only in its `-wal` is not seen and that adventure is left out of the gate. | Extract `app/app.sqlite-wal` with it when the archive has one. Test: an archive whose running adventure is only in the registry's `-wal` is listed. |
| `tools/live_soak.py:121`, the slim copy | Keeps only `app.sqlite` and `manager.json` at the app root. Each adventure's folder is kept whole, so only the registry is affected. | Keep `app/app.sqlite-wal` too. Same test, through `prepare`. |
| `tests/test_image_trial.py:78`, `:80` | Closes the registry before reading its bytes, so the fixture never has a `-wal` and hides the case above. `tools/image_trial.py:86` itself keeps every `app/` file. | Add a fixture whose running adventure is only in the registry's `-wal`. It passes on main, which confirms `image_trial.py` is safe. |
| `tests/test_deploy_host.py:348` | Checks only that no `-journal` is left. | Extended by the recovery test above. |

**Safe.** No change.

| Site | Why |
| --- | --- |
| `state/schema.py:197`, `:275`, migration snapshots and `schema.copy` | Backup API, then `os.replace`. |
| `app/registry.py:132`, `:138`, the copy before a migration | Backup API, then `os.replace`. |
| `trade/pair.py:81`, `trade/event.py:83` | `schema.copy`. |
| `store.py:73`, `:76`, `Store(read_only=True)` | Backs the file up into memory through the backup API. |
| `app/backup.py:141-160`, library backup | Workers stopped, registry through the backup API, adventure folders copied whole. |
| `app/backup.py:177-220`, whole-library restore | Every staged file, an empty destination, `schema.intact`, then a rename. |
| `app/manager.py:1642`, `app/cli.py:146`, `app/backup.py:250-291`, download, inspect and load one copy | Keep the whole archive and its families. |
| `app/migration.py:29-76`, desktop and archive import | Adventure lock, whole tree into a new adventure. |
| `app/legacy_import.py:150-232`, legacy pair import | Coordinator and adventure locks, whole tree, rename. |
| `app/deletion.py:41-79` | Closes the viewer and renames the whole folder. |
| `tools/image_trial.py:86`, `:88` | Extracts every `app/` file except secrets, then opens read-only. |
| `tools/live_soak.py:1370` | Copies the prepared input whole, so it is safe once `prepare` keeps the family. |
| `replay/profile_simulation.py:56`, `:85`, `tools/nightly_soak.py:390` | Read-only open, or a whole copy of a fixture nothing writes. |
| `tests/test_save_compat.py:79` | One file, but the fixture is closed and in the rollback journal. |
| `tests/test_state_schema.py:155`, `:160` | Archives every staged file. |

**No SQLite file copied.** Checkpoints, named saves and rewind (`runtime/emulator.py:343`, `:363`, `:401`, `checkpoints.py:178`, `:323`, `:341`), exports (`save_export.py:22`, `gen2/save.py:22`, `web/app.py:845-860`), replay captures (`replay/capture.py:142`, `:158`) and the nightly export (`tools/nightly_soak.py:377-378`) copy `.state` and `.json` files only. The store stays where it is.

**Made by hand.** `tools/deploy_host.sh:249` keeps rewind-undo archives but no code makes or restores them. The same rule applies: take them with the app stopped and restore the whole family.

**Read-only opens.** `mode=ro` on a WAL store needs a folder SQLite may write, or both sidecars. Every reader in the code opens a live folder, a scratch copy or a test folder, all writable: the stopped viewer (`app/supervisor.py:299` to `state/schema.py:245`), the two manager readers, the imports, `schema.intact`, `app/backup.py:227`, `tools/deploy_host.sh:79`, `tools/image_trial.py:89`, `:106`, `:139`, the replay tools and the soak tools. A cleanly closed WAL store alone on read-only media fails to open. PR 1 tests the stopped viewer on a cleanly closed WAL store and says in `docs/operations.md` that a store must be copied off read-only media before PokeSim opens it.

## 4. Hook writes

A hook runs once per game event, inside the tick, on the game thread. Nine hooks write a receipt and a count in one transaction, and a busy write raises out of the tick and loses both:

1. The three the review names: the activity tally (`activity_ledger.py:166-169`), the Gen II activity tally (`gen2/activity.py:150-153`) and the Gen I wild shiny (`shiny.py:145-147`, whose `record` at `:74-80` counts only behind its receipt).
2. Six more of the same shape: the Gen I catch (`catches.py:81`) and the Gen II hatch, wild shiny, contest shiny, contest keep and catch (`gen2/tracking.py:96`, `:112`, `:123`, `:136`, `:153`).

**Proposal.** One queue on `Store`, used by all nine.

1. The hook reads everything it needs from memory and the clock at the hook (fingerprint, species, amount, frame, identity) and hands the write and those values to `store.hook_write`.
2. With the queue empty, the write runs at once in its own transaction. A busy error (`schema.busy`) queues it instead. With the queue not empty, a new write goes to its end, so the order holds.
3. Once per pass, each emulator's loop flushes the queue oldest first. Each write is its own transaction, leaves the queue only after its commit, and the flush stops at the first busy one. Any other error raises as today. This is the pattern of `progress_events.py:278-280`.
4. A second try is harmless: each write checks its receipt first (`add_activity_receipt`, `add_shiny`, `add_capture`), so a write that did commit counts nothing again. The time stored with a receipt is the commit's, late by the wait at most.
5. A clean stop flushes the queue before the final autosave and logs any write still queued. A crash loses what is queued, as today. While the queue is not empty the worker logs its length once a minute, so section 6 sees it. Nothing stops the worker for a queued write.
6. **A rewind or a new game after a queued write.** The write belongs to play that already happened, so it lands first, as an immediate write would have. Two places flush the queue before the game changes:
   - `replace_game` (`runtime/emulator.py:369`), the owner's rewind and restart, flushes it before it keeps the game, so before the stall record the page writes, the trackers' restart flush and the restart's transaction. A flush that stays busy refuses the replacement with a reason, as a refused rewind does today, and the old game plays on with nothing about the replacement written. The restart then resets the written rows like any other row of the old game: a catch receipt goes, a lifetime activity tally stays.
   - Each generation's `_load_state_file` flushes it before it loads, which covers the guards' reloads, the recoveries and the trade loads. One of those whose flush stays busy loads anyway, and the write lands at the next pass with the same rows, since no load reads or restores a row the nine write.

**Failing tests first.** For each of the nine: a second connection holds a write lock (`BEGIN IMMEDIATE`), the hook fires and does not raise, nothing is written, the lock goes, one pass writes the receipt and the count once, and the same fingerprint again counts nothing. Three more pin item 6: a queued write then a rewind in the same pass, a queued write then a restart, and a restart whose flush stays busy, which does not run.

## 5. Later, only if measured

None of these is built unless section 6 counts a busy error at a site that needs it.

1. **The general retry rule**, a dirty flag on every write the run needs later. As written it is unsafe. A deferred write can land after a newer one: `runtime/preparation.py:242` can flush after the cancellation at `:199-200` and bring a cancelled trade back (review finding 2). A busy receipt after an import at `app/backup.py:291-299` leaves a created adventure, and a repeat creates another. The census behind it was by examples, and 5 of 15 sampled sites were in the wrong group (finding 4). Its totals are withdrawn.
2. **A 60 s stop for a pending write.** A stop loses a receipt held only in memory, because the final autosave is skipped after a fatal error (`emulator.py:1075-1076`, `gen2/emulator.py:1053-1054`). An age limit is not the 10 failed passes in a row of `loop_errors.py:17-20`. The supervisor's restart has no attempt limit (`app/supervisor.py:47-54`, `:514-526`, `:917-919`), so a stop that recurs loops (finding 3).
3. **HTTP 503 for a busy web handler.**
4. **One transaction per pass for journal entries.** Attachments and notifications run per entry (`store.py:138`, `:151`, `runtime/emulator.py:466-469`), so a retried batch could notify twice (finding 2).
5. **League history** retries busy like any other write (`league_history.py:38`, `:65`), if the rule in item 1 is ever built.
6. **Writers the census missed**: the startup VACUUM (`runtime/participant.py:217-225`, `state/ledgers.py:90`), the trade paths that migrate a peer's store (section 2), and three `auth.sqlite` groups that must stay one transaction (`app/auth.py:600-604`, `:631-632`, `:342-346`). An ownership transfer spans the registry and auth connections (`app/ownership.py:160-166`), so no single auth transaction covers it.
7. **#877's two limits** stay as section 11 of `achievement-credit.md` states them: a flag can reset the live clock twice after a busy write, a crash and an older autosave, and a busy read of the guard rows can drop one shadow climb. WAL makes both rarer. Neither changes here.

## 6. After the deploy

Count busy errors ("database is locked") in each hosted adventure's log and the manager's log, across three 08:00 UTC bursts, 07:55 to 08:10:

1. Per store and per write site, where the traceback names it.
2. The hook queue's longest length, and any write still queued at a stop.

Zero in all three: nothing in section 5 is built. Any: the sites and counts go to the lead, and only the item that covers those sites is considered.

## 7. Rollback

The previous image opens a WAL store. SQLite reads the mode from the file, so code with no `journal_mode` opens it in WAL, reads and writes it, and a clean close leaves it in WAL with no sidecars. Checked with the deployed image's 3.46.1 and the venv's 3.53.1. So a rollback is safe only if every copy the older image makes is WAL-safe.

1. The image running now is b555ea75, and it is the one a rollback after PR 1 returns to.
2. Every copy path inside the image at b555ea75 is in section 3's "safe" or "no SQLite file" tables.
3. The unsafe paths are the deploy script, the live soak, a doc and two tests. The deploy script and the live soak run from the operator's checkout, not from the image, so a rollback runs PR 1's fixed copies.

**What the deploy gate must check.** `tools/deploy_host.sh:79` already opens the live `app.sqlite` read-only. It also reads `PRAGMA journal_mode`. When that is `wal`, the script refuses a target, `--rollback-to` included, that does not contain b555ea75 (`git merge-base --is-ancestor`), and names the audited commit. Failing test first: a WAL live registry and a target older than b555ea75 are refused, and the same at b555ea75 deploys.

**Not chosen.** Raising the schema version so older images refuse WAL data. Every rollback would then need a cold backup restore and lose the work since the deploy.

## 8. PR 1 commits

One commit per fix, failing test first, in this order so no commit runs WAL beside an unsafe copy:

1. `BUSY_SECONDS` in one place.
2. The copy fixes of section 3: deploy recovery, live soak, the doc, the fixtures.
3. The deploy gate check of section 7.
4. The hook queue of section 4.
5. The startup VACUUM checkpoints with TRUNCATE after it. In WAL the rebuilt file goes to the `-wal` first, so without the checkpoint the file kept its size and the `-wal` grew to match. Found by the reclaim test once WAL was on.
6. WAL on, set and read back in `schema.connect` and the registry, with `synchronous=FULL` set on the connection whatever the build's WAL default. Its tests: a worker commit goes through while another connection reads, the stopped viewer opens a cleanly closed WAL store, a store held at its open keeps its old mode and switches at the next, and the busy test at `tests/test_progress_events.py:308-315` takes a competing writer in place of its reader, since a reader no longer blocks.

A read-only open of a cleanly closed WAL store leaves an empty `-wal` and a `-shm` beside it, since a read-only connection cannot remove them. They hold nothing, and the copy rules of section 3 already carry both.
