# Ending every hold

Status: proposal, 2026-12-04. No code. Every `file:line` is on main at bb578a83.

A hold is the ladder's last rung for a battle that cannot end: the run stops reloading and waits, logged once as "not reloading again" (`emulator.py:701-711`, `gen2/emulator.py:818-828`). Today nothing ends a hold but progress or a person.

## 1. The count

Read only, all hosted stores, up to 2026-12-04: 4 holds. 3 ended by progress within 17 minutes. 1 lasted days:

| | |
|---|---|
| Where | a live Red adventure, the Route 22 rival battle |
| Held | 2026-11-13 04:11Z to 2026-11-15 01:48Z, 45.6 hours |
| Game time | about 696 million frames, about 3,200 game hours with no progress |
| Alerts | 10 stall alerts: one 32 minutes in, one every 6 hours, two after restarts |
| Worker restarts | 4, and none released it, since the ladder keeps its state through a restart |
| Released by | an owner restart. Progress came back 4 seconds later |

## 2. Why a battle cannot end

A battle goes on only when the player chooses. The game's exits (a blackout to the last Center, running, the foe out of PP) come only while turns go on.

| Class | Blackout | Run | Foe out of PP | Reachable from a hold |
|---|---|---|---|---|
| True stalemate. Gen I only: a team with nothing that touches the Gastly line, against a foe that hurts nobody (`battle-never-ends.md` section 2.2). Gen II has none, since its Struggle hurts any foe | no | wild only | never in Gen I, where a foe spends no PP | a wild battle can run. A trainer battle has no exit |
| Wrong read. The driver presses for a screen that is not up, so the presses do nothing | no, turns stop | no | no | none |
| A menu the driver cannot leave | no, turns stop | no | no | none |
| Frozen game | no | no | no | none |

Route 22 was a frozen game, not a wrong read. A patched cartridge's rival table gave the rival an empty party, and the game hung in its own party lookup before any move menu: an empty foe party, a level 147 foe and a blank text box. The driver read that right, and no press could move it. #591 fixed the table.

A hold keeps the game running, since the hold only resets the watch. So a battle whose turns go on and whose foe hurts someone ends by itself in a blackout, as Tower 4F did on main 17,160 frames in. What holds for days is a battle whose turns stopped.

## 3. Rule A as a last step

Rule A steers a loss when nobody can hurt the foe and the foe can hurt someone. After a confirmed repeat hold:

- Where it can act, the hold already ends in a blackout. Rule A only brings it sooner, by minutes.
- Where holds last days, it cannot act. A stalemate has no loss to steer, and a wrong read, a stuck menu or a frozen game has no move choice. The one long hold had no move menu.

Astra's five cases (`battle-never-ends.md` section 2.4) at that step:

| Case | At the last step |
|---|---|
| 1. Struggle hurts once PP is gone | a slow win becomes a blackout |
| 2. Switching back or spending an item | a loop that rule A makes itself |
| 3. A pending hit thrown away | a slow win becomes a blackout |
| 4. The foe's Metronome or Conversion | a slow win becomes a blackout |
| 5. A ranking that reads status | a loop that rule A makes itself |

Verdict: keep rule A cut. As a last step it ends no long hold and keeps two loops and three wrong steers.

## 4. The rule: a hold lasts one backoff, then rewinds

Every hold, the repeat's and the cap's, ends after one backoff by loading `before-stall.state`, the first autosave after the last progress. The backoff is the existing `RETRY` (`policies/director.py:34`, `Backoff` at `planning/monitor.py:50`), in both games: 60,000 frames (16.7 game minutes), doubling for each hold of the same battle with no progress between, up to 480,000 (133.3 game minutes). Progress starts it again.

- That save is never inside a battle (`runtime/capture.py:27`), so the run meets the battle again from outside it, with a new roll.
- A refused rewind (a trade or a custom reward completed after the save, `runtime/emulator.py:410`) or no kept save (`KEEP_STALL_BUNDLES` 0) loads the ladder's reload save instead, from before the battle (`runtime/reload.py:24`). The hold still ends.
- The adventure never pauses. For this class the rule replaces rung 5's park in `progress-and-recovery.md` section 4.4.

What a wrong firing costs, on a hold that would have ended by itself:

1. The activity since that save: experience, catches, items and money. The stretch made no net progress, or the ladder would have started again.
2. That stretch's PlayClock time, which never goes back.
3. The battle comes later. In Gen I a story goal sets nothing aside (`policies/strategic.py:2141`), so the story waits that long.

A cause that lives in the cartridge or the save, as Route 22's did, comes back after every rewind. The rule then ends each hold but does not get past the battle. Each round costs the walk back, two battle timeouts and the backoff, about 2.7 game hours at the cap. Only a fix gets past it.

## 5. What the owner sees

- One journal row per held battle, at its first hold, from the `stall` event that a give-up already writes (`emulator.py:669`, `gen2/emulator.py:739`): the place, the foe's trainer class or species, and that the run went back to its last save. A repeat of the same battle with no progress between adds no row.
- The stalled status (`app/watchdog.py:551`) names the battle and the place, not only the time without progress.
- The report button (`goal-system.md` section 9, not built) needs nothing new. The hold's `repeat` capture is the bundle it attaches, and its allowlist already carries the place, the alert type, the goal tree, progress events, journal titles and log lines.

Nothing else is built: one backoff on the existing ladder, the existing save and the existing event.
