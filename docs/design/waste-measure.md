# What the ladder gate calls wasted

Status: proposal, 2026-12-06. No code, gate or baseline change. Every `file:line` is on main at 9ad1695c.

The gate fails a rung whose wasted share rises more than 2 points over the baseline (`replay/rung.py:42`, `:660-662`). This note says how a span becomes found or wasted, lists the cases where a faster run scores as more waste, proposes one rule, and gives its effect on every rung.

## 1. How a span is labelled today

A gate run plays one rung for 108,000 frames on seeds 7, 8 and 9 (`replay/rung.py:39-40`), or until `GateWatch` stops it at the first stall: 20 quiet game minutes, one battle running 20 game minutes, or a retry loop (`:512-542`).

1. **Row.** Each step runs under the policy's current goal. Its row is the goal key, split by hunt kind and target for hunts and by trainee for training (`:101-108`, `:402-403`).
2. **Span.** A span is `[row, frames, progressed]` (`:356`). A new row closes the span, with one exception: a row switch that comes while the pre-step snapshot is in battle pauses the old span, and it goes on when its row comes back (`:357-362`, `:406-419`). A paused span whose row does not come back closes when the next switch comes outside battle (`:416-418`).
3. **Found.** A span is found if any step in it has a goal event (`:405`, `:427`). The events are `progress.events` (`planning/progress.py:32-62`: dex, catch, room, item, level, badge, league, event flags) plus `_goal_events` (`replay/rung.py:188-279`): room after a release, experience on any goal (`:203-208`), a learned move (`:212-217`), a heal that restored something (`:220-226`), a new current box (`:232`), a sale, a deposit, a trainee moved, an evolution and a Pokégear card.
4. **Wasted.** A closed span that is not found adds all its frames to its row's waste (`:364-367`). The frames of the span open at the end, and of a span still paused at the end, are never counted either way (`:451`).
5. **Share.** A run's waste is wasted frames over all its frames, in percent (`:687-701`). A rung's waste is the mean over its seeds (`:570-590`). The gate compares that mean to the baseline (`tools/ladder/gate-baseline.json`, commit 5db7dacc, 65 rungs).

What is not an event: reaching a map or a tile, a story milestone with no flag or item behind it, a battle with no experience (a catch try, a run, a loss), and a trainer's dialogue.

## 2. Faster runs that score as more waste

Each case has one traced row. Rows from yellow/badges_4 are the item 1 cross-seed trace (base f5f40f1e, head main plus 5b25e46d, 69 seeds, every span total matched the rung). Rows from other rungs are this note's sweep on 9ad1695c (section 4).

### 2.1 A walk with no experience in it

A walk span is found only if a battle with experience lands in it. A run that meets fewer wild battles, or catches instead of fighting, reaches the goal sooner and scores the walk as wasted.

Seed 71, `poster_guard`, the walk to the guard:

| arm | span | frames | in battle | found | the row's last span ends at frame |
|---|---|---|---|---|---|
| base | 3 | 16,741 | 11,547 | yes | 1,926,411 |
| head | 3 | 6,845 | 1,127 | no | 1,916,513 |

The head finished the row 9,898 frames sooner and scored 6,845 more wasted frames.

Seed 43, the same walk: the head's span 5 is 8,322 frames with a catch try (4,204 in battle, no experience), wasted. The base's is 9,802 frames with a fight, found. The head beat the guard 831 frames sooner.

### 2.2 A detour splits the walk

Any row switch outside battle closes the span. A curiosity, a pickup or a chat in the middle of a walk cuts it in two, and the part before the detour is judged alone.

Seed 58, `poster_guard`: the base walked to the guard in one 14,708-frame span with 6,732 frames in battle, found. The head walked the same maps in 6,676 frames with no battle, then a curiosity detour closed the span as wasted. The guard fight landed in the next span (5,849 frames, found). The head spent 12,565 frames on the row against the base's 14,748 and scored 6,676 more wasted.

### 2.3 Arrival is no event

yellow/post_game seed 8, span 16: `collect_coins`, 7,206 frames, no battle. It began away from its goal's one tile and ended on it, then the goal turned to `collect_plan`. Wasted. The same trip with one wild fight on the way would be found. The row never comes back in that run, so the trip may also be real waste, and section 3 turns on that.

The Nov 26 Fly branch measured this class: flights whose only result was arriving added 1.27 points on red post_game and 1.54 on blue post_game, while the walked route hid the same trip behind Victory Road experience.

### 2.4 The window is fixed

The run plays 108,000 frames whatever it reaches. A run that saves frames early spends them on whatever goal comes next, often one it cannot finish in the window, and those spans are judged there.

`fuji` is the last goal yellow/badges_4 reaches. On the 23 seeds where the head reached it more than 2,000 frames sooner than the base, its wasted frames rose 1,083 a seed. On the 23 where the head came later, they rose 40.

Seed 43, `fuji`:

| arm | reached at (frames into the run) | frames on the row | wasted |
|---|---|---|---|
| base | 87,144 | 20,615 | 400 |
| head | 69,221 | 37,945 | 5,652 |

The head got there 17,923 frames sooner and had 17,330 more frames to spend on a goal neither arm finished.

### 2.5 The open span is never counted

The span open when the window ends counts neither way (`replay/rung.py:451`). A run that is stuck at the end in one long span scores 0 for it. A run that moves on and opens new spans has its later spans judged.

gold-randomized/new_game seed 7: the span open at the end is `collection_train`, 13,224 frames, 11,788 of them in battle, with no event yet. It counts neither way. The run's closed wasted frames are 264. Across the sweep the open span holds 13.42% of a run's frames on the mean, and none of them is judged.

## 3. Proposed rule

**A wasted span is found when its own row comes back and progresses before any other row progresses. Supply stops in between (`RESTOCK_GOALS` and heal, `replay/rung.py:57`) do not break the join.**

Today a span is judged by what landed in one cut of its row, and whatever row runs next makes the cut. The rule judges the cut by what its row did next. A walk to the guard that a curiosity splits is found when the guard fight lands in the row's next span (2.2), and so is a walk that met no wild battle (2.1). An arrival is found when its row then progresses, and stays wasted when the row is dropped (2.3).

On the item 1 trace (69 seeds an arm), `poster_guard` wasted frames go from 157,577 (base) and 234,113 (head) to 0 and 0. The head's wasted share over the base's falls from +1.81 points (13.10% to 14.91%) to +0.60 (9.00% to 9.60%).

The rule does not touch 2.4 and 2.5. The window and the open span are not span labels, so no found-or-wasted rule changes them.

What else could be the rule, scored on the same sweep (section 4):

| rule | mean wasted share, 65 rungs | why not |
|---|---|---|
| today | 2.23 | |
| arrival or milestone, as written | 1.86 | Credits standing still: a span that begins and ends at its place counts as arrival. crystal-deep/post_game's PC spans take it from 6.29 to 0.02. 7.37 points summed over rungs are this kind. |
| arrival, beginning away | 2.06 | Misses 2.1 and 2.2: the 3 wasted `poster_guard` spans on yellow/badges_4 seeds 7 to 9 all end away, cut by the curiosity. Of its 11.05 points of credit, 3.86 are on goals that name 5 or more places and 2.51 are a second arrival on a row with nothing found between. |
| milestone alone | adds nothing | Every story milestone is a badge or an event flag, already a goal event. 34 wasted spans gained a milestone: 29 one step after an event in the span before on another row, 3 from the start state, 2 on yellow/league_first's champion row right after the last fight. |
| the Nov 26 supply join | 1.91 | Joins only when the next row is a supply stop, so the curiosity in 2.2 still cuts the walk. |
| the errand join (Gen I project, Gen II journey pick) | 1.31 | A Gen II journey pick covers 53% of a run's spans (a Gen I project 24%), so a fishing try with no catch is found by a later ball purchase. |
| arrival or the row join | 1.20 | The 0.17 over the row join is mostly arrivals whose row is then dropped, like the 2.3 row: yellow/post_game 2.22 points, crystal-deep/post_game 1.63. |
| **the row join (proposed)** | **1.37** | |

I prefer the row join to the starting point because its milestone half credits nothing real, its arrival half credits standing still or a trip whose row is dropped, and neither half reaches 2.1 or 2.2, the cases behind item 1.

## 4. Effect on every rung

The sweep plays seeds 7, 8 and 9 on all 65 rungs at 9ad1695c with the gate's own `gate-rung` command and logs each span beside `run_one`. All 195 runs finished, every run's logged wasted frames match `run_one`'s, and every rung is within 0.5 points of the bundle L gate. No new runs were needed for the table.

Under the rule 31 rungs drop and none rises. The mean goes from 2.23 to 1.37: Gen I (28 rungs) 3.79 to 2.68, Gen II (37 rungs) 1.05 to 0.38.

| rung | baseline | today | under the rule | change | credit after 3 or more wasted tries (points) |
|---|---|---|---|---|---|
| blue-deep/post_game | 1.49 | 0.98 | 0.98 | +0.0 |  |
| blue/badges_2 | 6.08 | 4.7 | 3.33 | -1.37 | 0.89 |
| blue/badges_4 | 12.92 | 13.2 | 9.45 | -3.75 |  |
| blue/badges_6 | 8.77 | 4.51 | 1.38 | -3.13 |  |
| blue/badges_8 | 0.51 | 0.06 | 0.06 | +0.0 |  |
| blue/league_first | 0.0 | 0.0 | 0.0 | +0.0 |  |
| blue/new_game | 2.6 | 1.84 | 1.0 | -0.84 |  |
| blue/post_game | 3.97 | 2.16 | 2.15 | -0.01 |  |
| crystal-deep/post_game | 8.1 | 6.29 | 6.29 | +0.0 |  |
| crystal/badges_2 | 0.86 | 0.61 | 0.61 | +0.0 |  |
| crystal/badges_4 | 5.18 | 0.0 | 0.0 | +0.0 |  |
| crystal/badges_6 | 0.0 | 0.0 | 0.0 | +0.0 |  |
| crystal/badges_8 | 0.0 | 0.0 | 0.0 | +0.0 |  |
| crystal/champion_first | 1.05 | 1.05 | 1.05 | +0.0 |  |
| crystal/kanto_entry | 0.0 | 0.0 | 0.0 | +0.0 |  |
| crystal/league_first | 0.35 | 0.0 | 0.0 | +0.0 |  |
| crystal/new_game | 3.39 | 2.47 | 0.0 | -2.47 |  |
| crystal/post_game | 0.95 | 1.57 | 0.0 | -1.57 |  |
| crystal/red | 0.66 | 1.06 | 1.06 | +0.0 |  |
| gold-deep/post_game | 22.4 | 3.7 | 2.89 | -0.81 |  |
| gold-randomized/badges_4 | 9.04 | 4.52 | 0.0 | -4.52 |  |
| gold-randomized/badges_8 | 0.0 | 0.0 | 0.0 | +0.0 |  |
| gold-randomized/league_first | 0.0 | 0.0 | 0.0 | +0.0 |  |
| gold-randomized/new_game | 2.87 | 0.24 | 0.0 | -0.24 |  |
| gold/badges_2 | 0.0 | 0.05 | 0.05 | +0.0 |  |
| gold/badges_4 | 0.0 | 0.0 | 0.0 | +0.0 |  |
| gold/badges_6 | 3.99 | 3.99 | 0.0 | -3.99 |  |
| gold/badges_8 | 0.0 | 0.0 | 0.0 | +0.0 |  |
| gold/champion_first | 1.01 | 1.01 | 1.01 | +0.0 |  |
| gold/kanto_entry | 0.0 | 0.0 | 0.0 | +0.0 |  |
| gold/league_first | 0.0 | 0.0 | 0.0 | +0.0 |  |
| gold/new_game | 2.13 | 1.23 | 0.0 | -1.23 |  |
| gold/post_game | 0.7 | 1.42 | 0.21 | -1.21 |  |
| gold/red | 0.0 | 2.86 | 0.0 | -2.86 |  |
| red-deep/post_game | 4.06 | 3.46 | 3.46 | +0.0 |  |
| red-randomized/badges_4 | 13.74 | 13.43 | 11.21 | -2.22 |  |
| red-randomized/badges_8 | 0.06 | 0.06 | 0.06 | +0.0 |  |
| red-randomized/league_first | 0.0 | 0.0 | 0.0 | +0.0 |  |
| red-randomized/new_game | 1.28 | 1.23 | 1.12 | -0.11 |  |
| red/badges_2 | 4.12 | 4.98 | 2.5 | -2.48 |  |
| red/badges_4 | 13.53 | 12.51 | 8.71 | -3.8 | 1.44 |
| red/badges_6 | 8.91 | 8.5 | 6.01 | -2.49 |  |
| red/badges_8 | 0.06 | 0.06 | 0.06 | +0.0 |  |
| red/league_first | 0.0 | 0.0 | 0.0 | +0.0 |  |
| red/new_game | 2.6 | 1.84 | 1.0 | -0.84 |  |
| red/post_game | 2.28 | 2.02 | 1.97 | -0.05 |  |
| silver-deep/post_game | 0.0 | 1.01 | 0.0 | -1.01 |  |
| silver/badges_2 | 0.0 | 0.0 | 0.0 | +0.0 |  |
| silver/badges_4 | 3.57 | 0.0 | 0.0 | +0.0 |  |
| silver/badges_6 | 0.0 | 0.0 | 0.0 | +0.0 |  |
| silver/badges_8 | 0.07 | 0.0 | 0.0 | +0.0 |  |
| silver/champion_first | 1.01 | 1.01 | 1.01 | +0.0 |  |
| silver/kanto_entry | 0.0 | 0.0 | 0.0 | +0.0 |  |
| silver/league_first | 0.0 | 0.57 | 0.0 | -0.57 |  |
| silver/new_game | 3.58 | 3.75 | 0.0 | -3.75 |  |
| silver/post_game | 0.0 | 0.0 | 0.0 | +0.0 |  |
| silver/red | 0.0 | 0.42 | 0.0 | -0.42 |  |
| yellow-deep/post_game | 8.02 | 2.33 | 2.32 | -0.01 |  |
| yellow/badges_2 | 8.49 | 3.4 | 3.09 | -0.31 |  |
| yellow/badges_4 | 13.07 | 12.97 | 9.09 | -3.88 |  |
| yellow/badges_6 | 9.59 | 7.11 | 1.53 | -5.58 | 0.15 |
| yellow/badges_8 | 0.06 | 0.06 | 0.06 | +0.0 |  |
| yellow/league_first | 0.0 | 1.05 | 1.05 | +0.0 |  |
| yellow/new_game | 1.21 | 1.17 | 0.93 | -0.24 |  |
| yellow/post_game | 1.86 | 2.48 | 2.43 | -0.05 |  |

The baseline column is today's rule (commit 5db7dacc). The gate compares a rung to a baseline measured the same way, so the rule ships with a rewritten `gate-baseline.json` in the same change. This note changes neither.

On these seeds no rung's verdict at the bundle L gate changes. gold/red is the only rung more than 2 points over its baseline today (2.86 against 0.0), and it was past its baseline's story milestones, so its limit is 10 points (`replay/rung.py:43`, `:660`).

Rungs that get easier to pass for a reason that can be wrong:

1. **gold/red (2.86 to 0.0) and silver/red (0.42 to 0.0).** A fishing try with no catch is found because a later fishing span on the same row has an event. On gold/red that event is an item and a flag, not a catch. Row: gold/red seed 9, `super_rod` spans 4 (4,209 frames) and 6 (1,364 frames), no event in either, found by span 10, whose events are an item, a flag and experience.
2. **red/badges_4 (1.44 points) and blue/badges_2 (0.89).** A row that fails 3 or more times and then progresses once scores 0 for every failed try. Row: red/badges_4 seed 8, `hideout_elevator` spans 12, 15, 17, 19 and 21 (54 to 3,964 frames), each wasted today, all found by span 23, whose one event is an item.

A regression of either kind on those rungs would pass under the rule. Neither is a new blind spot: today the span that does progress is found for the same events.
