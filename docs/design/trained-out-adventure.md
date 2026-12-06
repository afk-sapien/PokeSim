# The trained-out adventure

Status: proposed for bundle Q, no code. Revised after an outside review. Every `file:line` is on main at a4410832. Evidence is read only from the hosted stores, 2026-12-04 to 2026-12-06.

On 2026-12-06 a hosted Silver adventure finished a training step at 15:46 UTC and had no training offer for about 107 real minutes. A shiny search ran instead. The Gen II no-progress guard reloaded it 7 times in 67 minutes, 4 of them to the save the previous reload had loaded, and the Marathon's last checkpoint and finish were written again after 3 of them. Training came back at 17:33, after a better-DV hunt ran.

## 1. Progress during a hunt

Cause. `progress_key` (`pokesim/gen2/emulator.py:156`) holds new tiles, maps, flags, badges, owned, items, the party, egg cycles and breeding steps. A search that paces one patch changes none of them after its first minutes. A wild encounter changes no field. So the guard at `pokesim/gen2/emulator.py:989-990` reloads once `frame - progress_frame` passes 30 game minutes and throws the search away. Gen II never calls `invariants.spare` (`pokesim/invariants.py:554`, called only at `:548`), and it wires only `store.clock` (`pokesim/gen2/emulator.py:207`), not the `store.exempt` and `store.settled` Gen I sets (`pokesim/emulator.py:136-137`).

Proposal, in five parts.

1. What the guard subtracts. When the progress key changes (`pokesim/gen2/emulator.py:713-715`), the worker also keeps `PlayClock.exempt` as it stands. The guard compares `frame - progress_frame - (exempt now - exempt kept) > 3 * limit`. The stall still starts at `progress_frame` for the reload's save choice, so the save picked is the one it is today.
2. One unit, frames. Gen II charges decisions today (`pokesim/gen2/standdown.py:51`). The charge `spare` reads becomes the PlayClock frames from the last decision to this one while the hunt ran, with the hunt's key and its price in frames per target met, as Gen I's charge is (`pokesim/policies/collection.py:1362`, price at `:995-1001`). For the shiny search a target is any wild encounter on its map, so its price is frames per wild encounter there, not per shiny.
3. Health bound to the running hunt. `GoalWatch.found` and `began` restart whenever the running hunt's kind, map or target changes, not only its goal key. An encounter counts only on the hunt's map and for its target (`pokesim/progress_events.py:179-185` counts any map today). A side trip, a trainer battle or a hunt suspended for another goal charges nothing and finds nothing. Health stays `GoalWatch.healthy` (`:286-291`), a quarter of the expected rate or better.
4. A hard cap. The exemption a hunt earns is counted per hunt key and stops at 280,000 frames, `MOST_DECISIONS` times `DECISION_FRAMES` (`pokesim/gen2/standdown.py:22,29`), the most any Gen II goal may spend without progress. The count is kept beside the PlayClock in the store, so a reload or a restart does not refill it. Past the cap every frame is quiet again.
5. Both clocks. Gen II sets `store.exempt` and `store.settled` as Gen I does, so the progress ledger and the watchdog read the same spared frames as the guard.

Why it cannot mask a stall. Standing still, a menu loop and a wall bump keep the ten-minute stuck guard (`pokesim/gen2/emulator.py:987-988`) and the menu failure count (`:980-981`), which no exemption touches. A battle that never ends keeps the battle timeout (`:982-986`). A rod or field-move hunt that meets targets in place earns its exemption, which is right. A flee from every target, or a hunt made healthy by early luck, still earns at most the cap.

## 2. The same save twice

Cause. `reload_target` (`pokesim/runtime/reload.py:24-39`) returns the newest settled save at least 1,800 frames before the stall. A search settles newer saves, but they can be too recent, so the next reload can load the same one and the same plan runs again. The ladder's repeat check is for battles only (`pokesim/runtime/supervision.py:340-351`). A hunt's battles earn experience, which restarts the ladder (`pokesim/runtime/achievement.py:52,65`, `pokesim/runtime/supervision.py:481`), so 7 no-progress reloads never reached a hold.

Proposal.

1. The save that actually loaded. The streak reads `restored` (`pokesim/gen2/emulator.py:880-885`), the save that loaded after any fallback, never the target.
2. Kept together. The supervisor's saved dict (`pokesim/runtime/supervision.py:261`, written by `_save` at `:605`) gains one entry: the loaded save's name, the streak, the PlayClock frame of the last durable progress, and the stand-down's expiry. One `_save` writes all four, so a restart keeps them.
3. What resets the streak. Only durable progress, `achievement.durable` (`pokesim/runtime/achievement.py:80`): badges, flags, owned, areas, wins, hatches, levels and Pokémon held. Experience, a training gain, an egg cycle and a rise do not. The bests a reload does not rewind decide what is new, so progress the reload threw away does not count when it comes again.
4. The stand-down. On a second no-progress load of one save with no durable progress between, the kind of the activity that was running at the stall stands down: the objective `stalled_objectives` names (`pokesim/gen2/emulator.py:871`), never a suspended one. It goes through the shared monitor tables (`stand_down` and `standing_down`, `pokesim/gen2/standdown.py:145-151`), which a reload keeps, with the existing `BACKOFF` wait of `STAND_DOWN`, 1,000,000 frames (`:24-25`), on the PlayClock. `carry_over` (`:218`, called at `pokesim/gen2/emulator.py:894`) drops a restored activity of that kind, and `choose` skips the kind for new offers until it expires.
5. A third no-progress load of one save is the ladder's repeat: the stretch ends as a hold, as a battle repeat does (`pokesim/runtime/supervision.py:340-351`).

## 3. Marathon rows written again

Cause. The start row (`pokesim/gen2/marathon.py:120`), the checkpoint rows (`:121`) and the finish (`:131-136`) are queued from the race state in the saved policy. A reload restores that state (`pokesim/gen2/emulator.py:484`) and the journal and progress rows are plain inserts (`pokesim/state/journal.py:17,62`), so a reload to a mid-race save writes the last checkpoint and the finish again.

Proposal.

1. A durable race id. When the runner crosses the starting line, the race takes the next number of a counter kept in the store, outside the save, and keeps it in its activity. A reload to a mid-race save keeps the id. A reload to before the start runs a new race with a new id.
2. One mark per row. Each row is marked by race id, row kind (start, checkpoint or finish) and checkpoint number. The mark is inserted in the row's own transaction, as a hold's row and its mark are (`pokesim/runtime/supervision.py:411`), so a row and its mark land together or not at all. A row whose mark exists is skipped. A missing later checkpoint or a finish still writes.
3. The race state keeps running. `records['completed']` (`pokesim/policies/marathon.py:165`) and the next race time (`pokesim/gen2/marathon.py:136`) update whether or not the row was skipped. Only the output is deduplicated.

## 4. A hunt offered only at one time of day

Cause. `trainee()` (`pokesim/gen2/postgame.py:472`) asks `huntable` with no time (`:481`) and waits a copy below level 80 for any worth-while hunt with searches left (`:492-494`). `quality()` asks with the current time (`:392`) and also drops a species that stands down or is wanted, and offers only a reachable row (`:400-407`). So a copy can wait for a hunt nobody offers.

Proposal. One actionable test, shared: a species has an actionable hunt when `huntable` with the current time lists it, it is worth hunting, searches remain, it is not standing down and not wanted, and a row is reachable. `quality()` offers from it and `trainee()` waits a copy only for it. `offers` passes the time to both (`:271-276`). A started training step is not interrupted (`pokesim/gen2/kinds.py:96-98`). After each step `choose` runs again (`pokesim/gen2/postgame.py:246`) with the time then, so a copy trains only until its hunt can be offered. A copy a later catch replaces may get every step finished before that.

## 5. Alerts while hunting

Today `no_progress` (`pokesim/app/watchdog.py:427-428`) fires at 60 quiet game minutes from the worker's quiet clock, which leaves out what `spare` spares. With item 1, Gen II spares too, so a hunt within its cap raises no `no_progress`. Quiet from before the hunt still counts (`pokesim/stalls.py:84-94`), so an alert can still come early in a hunt that started after a quiet hour. `help_request` (`pokesim/app/watchdog.py:435-441`) shows without sending, and item 2's hold sets it through the ladder's stalled flag (`pokesim/runtime/supervision.py:296-298`).

## 6. Red, Blue and Yellow

- Item 1. Gen I already spares through `spare`. The binding to kind, map and target and the 280,000-frame cap go into the shared `spare` and `GoalWatch`, so Gen I gets both.
- Item 2. Gen I's quiet stall reloads in place: it saves the stalled game and loads that save (`pokesim/runtime/emulator.py:536-550`), once per quiet stretch, so it never loads an older save twice. Only `_unstick` (`pokesim/emulator.py:689`) goes back to an older save, through the shared `reload_target`. The streak lives in the shared supervisor, so Gen I's stuck and menu reloads get it. Its battle reloads keep the battle repeat check.
- Item 3. Gen I offers the Marathon too (`pokesim/policies/collection.py:1963`) and queues its rows at `:1137` and `:1281-1282`. An `_unstick` reload to a mid-race save can write them again. The race id and marks go into the shared race engine (`pokesim/policies/marathon.py`), so Gen I gets item 3.
- Item 4. Gen II only. Gen I has no time of day.

## 7. Evidence and predictions

13 Gen II no-progress reloads since 2026-12-04: Silver 9, Crystal 4, Gold 0. Encounter counts are per game hour in the 30 game minutes before each reload.

| Game | Reloads | Window | With items 1 to 4 |
|---|---|---|---|
| Silver, Dec 6 | 7, 4 to the previous save | shiny search, 59 to 194 encounters, all on target | 0 to 2 |
| Silver, Dec 4 and 5 | 2 | training, Marathon and better-DV hunt mixed, 4 to 16 on target | 0 to 2 |
| Crystal, Dec 6 | 1 | better-DV hunt, 92 and 133 encounters, 11 and 12 on target | 0 or 1 |
| Crystal, Dec 4 and 5 | 3 | training, 71 to 148 wild encounters, no experience change | 3, cause not read |

Silver, Dec 6. Item 4 offers training at 15:46, and training outranks a shiny search, if the time-of-day cause holds. It is inferred, since the time of day at 15:46 and 17:28 was not read. If it does not hold, each search now runs up to its cap before one reload, 108,000 quiet frames plus 280,000 spared, and the second load of one save stands the shiny kind down. That gives 1 or 2.

The `no_progress` alert fired twice on that Silver adventure on Dec 6, both while it hunted, quiet from 14:30 and from 16:01. Quiet from before each search still counts, so the prediction is 0 to 2, not 0.

Predicted hosted counts with the fix, Dec 4 to 6: no-progress reloads 13 to 3 to 8, reloads to the previous save 4 to 0 or 1 (the second load of one save is what stands the kind down), repeated Marathon finishes 3 to 0, and Silver's Dec 6 `no_progress` alerts 2 to 0 to 2. The 107-minute stop becomes training only if the time-of-day cause holds.

Order: item 1 with item 5 (one PR, `spare` for Gen II), then 2, 3 and 4, one commit each with its test.
