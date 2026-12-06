# The trained-out adventure

Status: proposed for bundle Q, no code. Every `file:line` is on main at a4410832. Evidence is read only from the hosted stores, 2026-12-04 to 2026-12-06.

On 2026-12-06 a hosted Silver adventure finished a training step at 15:46 UTC and had no training offer for about 107 real minutes. A shiny search ran instead. The Gen II no-progress guard reloaded it 7 times in 67 minutes, 4 of them to the save the previous reload had loaded, and the Marathon's last checkpoint and finish were written again after 3 of them. Training came back at 17:33, after a better-DV hunt ran.

## 1. Progress during a hunt

Cause. `progress_key` (`pokesim/gen2/emulator.py:156`) holds new tiles, maps, flags, badges, owned, items and the party. A search that paces one patch adds none after its first minutes, so the guard at `pokesim/gen2/emulator.py:990` reloads after 30 game minutes and throws the search away. Gen II never calls `invariants.spare` (`pokesim/invariants.py:554`), so it spares nothing (`docs/design/progress-and-recovery.md` 4.3.1 item 7).

Proposal. A hunt contributes its target encounters met. While `GoalWatch.healthy` (`pokesim/progress_events.py:286`) holds, at least one target met and the rate at a quarter of the expected one or better, the frames the hunt charged to its budget are not quiet, through the same `spare` Gen I uses. Searches used are the bound: once the search budget or the stand-down is spent, the hunt earns nothing.

Why it cannot mask a stall. Standing still, a menu loop and a wall bump take no step in grass, so they meet no encounter and earn nothing. The stuck checks and the battle timeout run as now. Only encounters counted to the running hunt's target count, so a trainer battle or a side trip earns nothing, and a hunt below a quarter of its rate stays quiet.

## 2. The same save twice

Cause. `reload_target` (`pokesim/runtime/reload.py:24`) returns the newest settled save before the stall less 1,800 frames. A search makes no durable progress and settles no newer save, so the next reload loads the same one and the same plan runs again. `climb` (`pokesim/runtime/supervision.py:311`) only moves back for battle reasons. The shiny stand-down is per map (`pokesim/gen2/kinds.py:189`), so the next session searched another map and failed the same way.

Proposal. When a no-progress reload would load the save the last reload loaded, with no durable progress between, the running activity's kind stands down, not its map key. The restored policy must plan something else, so the second outcome differs. A third reload to one save raises `help_request`, as `climb` does for battles.

## 3. Marathon rows written again

Cause. `marathon.observe` (`pokesim/gen2/marathon.py:105`) appends the start and checkpoint rows and `finish` (`:131`) appends the finish. The race's start frame and checkpoint live in the saved policy state and journal rows are not rewound, so a reload to a mid-race save writes the race's end again.

Proposal. Key each race row on the race's start frame and checkpoint, and skip a key already journaled, as `rewards.rewound` (`pokesim/rewards.py:199`) does for rewards. The race itself is unchanged.

## 4. A hunt offered only at one time of day

Cause. `trainee()` (`pokesim/gen2/postgame.py:472`) calls `huntable` with no time, so a copy below level 80 waits for any better-DV hunt row. `quality()` (`:385`) calls it with the current time. A copy whose hunt belongs to another time of day waits on nothing until that time comes.

Proposal. One time rule, `huntable` with the current time, used by both (`offers` already holds the time). Until the hunt's time comes, `trainee()` offers copies with no hunt waiting first, then the waiting copy. When the time comes, `quality()` offers the hunt and the copy waits again. At most one ten-level step goes to a copy a hunt later replaces.

## 5. Alerts while hunting

Today `no_progress` (`pokesim/app/watchdog.py:428`) fires at 60 quiet game minutes from the worker's own `StallWatch.game_minutes`, which already leaves out what `spare` spares. `help_request` (`:435`) shows a worker's request and sends nothing.

Proposal. With item 1, `no_progress` fires on a hunting adventure only when its hunt is not healthy or its budget is spent, with no other progress for 60 game minutes. `help_request` fires on item 2's third reload to one save, a stall the stuck checks find, or a broken invariant. A healthy hunt within budget raises neither.

## 6. Evidence and predictions

13 Gen II no-progress reloads since 2026-12-04, not 11: Silver 9, Crystal 4, Gold 0. Encounter counts are per game hour in the 30 game minutes before each reload.

| Game | Reloads | Window | With items 1 to 4 |
|---|---|---|---|
| Silver, Dec 6 | 7, 4 to the previous save | shiny search, 59 to 194 encounters, all on target | gone |
| Silver, Dec 4 and 5 | 2 | training, Marathon and better-DV hunt mixed, 4 to 16 on target | maybe |
| Crystal, Dec 6 | 1 | better-DV hunt, 92 and 133 encounters, 11 and 12 on target | gone |
| Crystal, Dec 4 and 5 | 3 | training, 71 to 148 wild encounters, no experience change | stay, cause not read |

Item 4 on the Silver afternoon: training (UPGRADE) outranks a shiny search (FILLER), so no training offer existed from 15:46 to 17:28. The better-DV hunt before it ran on a morning row. The time of day at 15:46 and 17:28 was not read, so the time-of-day cause is inferred, not shown.

The `no_progress` alert fired twice on that Silver adventure on Dec 6, both while it hunted, quiet from 14:30 and from 16:01.

Gen I has no `progress_key` guard. Its quiet stall already spares a healthy hunt, and it has no shiny search or Marathon. `reload_target` is shared, so item 2 applies to Gen I quiet-stall reloads. Gen I repeats were not counted.

Predicted hosted counts with the fix, Dec 4 to 6: no-progress reloads 13 to 4 to 6, reloads to the previous save 4 to 0, repeated Marathon finishes 3 to 0, Silver's Dec 6 `no_progress` alerts 2 to 0 or 1, and the 107-minute stop becomes training.

Order: item 1 with item 5 (one PR, `spare` for Gen II), then 2, 3 and 4, one commit each with its test.
