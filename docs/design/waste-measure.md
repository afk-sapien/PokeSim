# What the ladder gate calls wasted

Status: 2026-12-06, revised after review. The bounded join of section 3 was proposed and is held after the controls of section 5: the gate report prints it and no verdict reads it. Ruling A (section 7) is built: a span whose own story objective goes done inside it is found, the ten story steps with no done test have one, and the baseline is rewritten at that tree. Section 8 closes item 1. Every `file:line` is on this branch: main at d477214a with the done tests, the clause and the baseline age check.

The gate fails a rung whose wasted share rises more than 2 points over the baseline (`replay/rung.py:42`, `:681-683`). This note says how a span becomes found or wasted, lists the cases where a faster run scores as more waste, describes a bounded rule, and gives the controls that held it.

## 1. How a span is labelled today

A gate run plays one rung on seeds 7, 8 and 9 (`replay/rung.py:39-40`) while fewer than 108,000 frames have passed (`:387`), so its last step can cross the budget. It stops sooner on either of these:

1. `GateWatch` (`:544-562`): nothing achieved for 20 game minutes, one battle running for 20 game minutes, or a retry loop. `GATE_QUIET` is both limits (`tools/stage_ladder.py:862-863`). In Gold, Silver and Crystal a step where the run waits on the game also restarts the quiet clock (`replay/rung.py:549-550`).
2. More than 50 errors (`:396-398`).

How a run's frames become a share:

1. **Row.** After each step the policy's goal is read, and the row is its key, or `none` when there is no goal (`:405-413`). Hunts split by kind and target, and training by trainee, when the description reads as one (`:101-108`). Otherwise the row is the key alone. A shiny hunt names no target, so its row is the key and `shiny`.
2. **Span.** A span is `[row, frames, progressed]` plus its record in the span trace of section 6 (`:357`). A row switch closes the span, with one pause slot for battles (`:366`). A switch while the pre-step snapshot is in battle puts the old span in the slot when the slot is empty, and that span goes on when its row comes back (`:416-429`). With the slot taken, a switch in battle closes the current span (`:424-425`). A switch outside battle to any row but the paused one closes the paused span (`:426-428`).
3. **Found.** A span is found if any step in it has a goal event, or if the story objective it opened on, not done at its start, shows done after one of its steps (`:415`, `:441`, section 7). `progress.events` (`planning/progress.py:30-62`) gives dex, catch, room, item, level, badge, league and event-flag events, and nothing when either read is invalid (`:32-34`). `_goal_events` (`replay/rung.py:188-279`) then adds at most one more kind, each only when nothing was found before it and both reads are valid: room after a release (`:200-202`), experience on any goal (`:203-208`), a learned move (`:212-217`), restored HP, status or PP on `heal` (`:220-226`), a new current box (`:229-232`), one bag entry fewer or more money on `restock`, `sell_supplies` and `bag_room` (`:240-244`), a smaller party on `party_collection_space` and `collection_peer_store` (`:249-253`), a change in who is in the party on `collection_train_pc` and the field-move goals (`:259-265`), with peer demand an evolution that makes a wanted copy (`:270-272`), and a new Pokégear card (`:276-278`). A read that fails keeps the last good snapshot (`:400-403`, `:452-453`), so the next comparison spans the missed read.
4. **Wasted.** A closed span that is not found adds all its frames to its row's waste (`:368-372`). The span open at the end, and a span still in the pause slot, count in the run's frames but neither as wasted nor as found (`:462-470`). The export keeps both as `[row, frames, progressed]` (`:469-470`).
5. **Share.** A run's waste is wasted frames over all its frames, in percent (`:708-728`). A rung's waste is the plain mean over its seeds, so a run the watch stopped early weighs as much as a full one (`:606`). A failed run fails the rung (`:595-598`).

The gate judges a rung in two stages. The screen compares the seed 7 to 9 mean to `tools/ladder/gate-baseline.json`: wasted share up at most 2 points at the baseline's milestone count, 10 when ahead (`:42-43`, `:681`). Stalls, errors, milestones and invariant counters are judged on their own (`:665-680`). A rung that fails the screen on waste or milestones alone goes to the paired stage, which plays seeds 7 to 29 on the merge base with its own Python and script (`tools/stage_ladder.py:621-629`) and passes when the head's mean difference is at most 1.0 point (`replay/rung.py:731-739`).

Before section 7's rewrite, the baseline file's `"commit": "5db7dacc"` was a label kept from an earlier write, not the tree every row was measured on. The file at 5db7dacc had 59 rungs and its label read d8996787. Later changes added rungs and rewrote rows (9aa03663 added red-deep/post_game at 4.06). It has 65 rungs. Section 7 rewrites every row from one gate run.

What is not an event: reaching a map or a tile, a battle with no experience (a catch try that fails, a run, a loss), a trainer's dialogue, and a story step whose only trace is an object the game hides, such as the guard who leaves the Game Corner (`policies/progression.py:549-551`). Story milestones are not all flags or badges. Red, Blue and Yellow count the starter as any party (`policies/progression.py:76`) and the Champion also by standing on the Hall of Fame map (`:80-81`). Gold, Silver and Crystal count the Champion by the Hall of Fame count (`gen2/policy/story.py:48`) and note the Ice Path on arrival in Blackthorn City (`:385-386`).

## 2. Faster runs that score as more waste

Each case has one traced row. Rows from yellow/badges_4 are the item 1 cross-seed trace (base f5f40f1e, head 5b25e46d, which is item 1 on f5f40f1e, 69 seeds, every span total matched the rung). Rows from other rungs are the first version's sweep on 9ad1695c.

### 2.1 A walk with no event in it

A walk span is found only if a goal event lands in it. On a walk that is most often battle experience, though a catch, an item ball or any other event in section 1 counts as well. A run that meets fewer wild battles, or whose only battle is a catch try that fails, reaches the goal sooner and scores the walk as wasted.

Seed 71, `poster_guard`, the walk to the guard:

| arm | span | frames | in battle | found | the row's last span ends at frame |
|---|---|---|---|---|---|
| base | 3 | 16,741 | 11,547 | yes | 1,926,411 |
| head | 3 | 6,845 | 1,127 | no | 1,916,513 |

The head finished the row 9,898 frames sooner and scored 6,845 more wasted frames.

Seed 43, the same walk: the head's span 5 is 8,322 frames with a catch try (4,204 in battle, no experience, no catch), wasted. The base's is 9,802 frames with a fight, found. The head beat the guard 831 frames sooner.

### 2.2 A detour splits the walk

A row switch outside battle closes the span. A curiosity, a pickup or a chat in the middle of a walk cuts it in two, and the part before the detour is judged alone.

Seed 58, `poster_guard`: the base walked to the guard in one 14,708-frame span with 6,732 frames in battle, found. The head walked the same maps in 6,676 frames with no battle, then a curiosity detour closed the span as wasted. The guard fight landed in the next span (5,849 frames, found). The head spent 12,565 frames on the row against the base's 14,748 and scored 6,676 more wasted.

### 2.3 Arrival is no event

yellow/post_game seed 8, span 16: `collect_coins`, 7,206 frames, no battle. It began away from its goal's one tile and ended on it, then the goal turned to `collect_plan`. Wasted. The same trip with one wild fight on the way would be found. The row never comes back in that run, and under section 3 it stays wasted.

The Nov 26 Fly branch measured this class: flights whose only result was arriving added 1.27 points on red post_game and 1.54 on blue post_game, while the walked route hid the same trip behind Victory Road experience.

### 2.4 The window is fixed

The run plays 108,000 frames whatever it reaches. A run that saves frames early spends them on whatever goal comes next, often one it cannot finish in the window, and those spans are judged there.

`fuji` is the last goal yellow/badges_4 reaches. On the 23 seeds where the head reached it more than 2,000 frames sooner than the base, its wasted frames rose 1,083 a seed. On the 23 where the head came later, they rose 40.

Seed 43, `fuji`:

| arm | reached at (frames into the run) | frames on the row | wasted |
|---|---|---|---|
| base | 87,144 | 20,615 | 400 |
| head | 69,221 | 37,945 | 5,652 |

The head got there 17,923 frames sooner and had 17,330 more frames to spend on a goal neither arm finished. Story milestones are compared by count (`replay/rung.py:644-651`), so the gate cannot see that the head was sooner. Bundle M keeps each milestone's first-hit frame in the run file, and the gate judges nothing on it.

### 2.5 The open span is never counted

The span open when the window ends, and a span still in the pause slot, count neither way (`replay/rung.py:462-470`), though their frames are in the share's denominator. A run that is stuck at the end in one long span scores 0 for it. A run that moves on and opens new spans has its later spans judged.

gold-randomized/new_game seed 7: the span open at the end is `collection_train`, 13,224 frames, 11,788 of them in battle, with no event yet. It counts neither way. The run's closed wasted frames are 264. Across the sweep the open span holds 13.42% of a run's frames on the mean, and none of them is judged.

## 3. Proposed and held: the bounded join

The first version of this note proposed a row join: a wasted span was found whenever its row came back and progressed. Review refused it. One return credited every earlier failed try, which hides the waste the gate exists to catch. This section replaces it.

**Held.** The controls of section 5 ran on 2026-12-06. The rule moves the bad control's paired difference by 0.02 points (+1.65 to +1.67) and leaves item 1 failing both stages (paired +2.20 to +1.89). It is not the missing piece, so no verdict reads it. `replay/waste.py` computes it, and the gate report prints it beside today's share.

**A closed span with no goal event is found only when it is the single dry approach to an objective, the next span of the same row shows that objective done, and no row outside the supply stops progresses before it does.**

1. **Objective.** For a story goal, a key in `pokesim/story/gen1.json` or `gen2.json`, the objective is the first row of that key for the game whose `done_when` does not hold when the span opens.
2. **Shown done.** The objective is shown done when its `done_when` holds after a step of the span: every flag set, every `clear` flag unset, the items held and the dropped items gone, the badges, a party, each move known by a party member, each named object hidden (the guard gone), Saffron open, the Hall of Fame count, the Pokégear cards. An event of any other kind on the row shows nothing: an item while fishing credits no earlier try.
3. **Single dry approach.** Count the closed spans of the row and objective with no goal event, from the run's start or the step after the objective was last shown done. With two or more before the success, none is credited. The return must be the row's very next span. If that span ends without showing the objective done, the dry span stays wasted, whatever a later span does.
4. **Nothing else progresses first.** From the dry span's close to the step where the return shows the objective done, no goal event may land in a span of another row, except a supply stop. A battle that pauses the return and earns experience is such an event. The supply stops are `restock`, `buy_balls` and `sell_supplies` (`RESTOCK_GOALS`, `replay/rung.py:57`), and `heal`. A supply stop neither credits nor resets: it is never the return and never ends the join.
5. **Everything else as today.** A span with an event is found. A span that shows its own objective done with no goal event was today's label when this section was written. Under ruling A it is found (section 7), and the report counts these spans. The open span and the paused span are not judged. Shares and the rung mean are as in section 1.

Where the trace cannot tell the objective, nothing is credited:

1. **Goals outside the story tables.** Hunts, training, fishing, curiosities, coins, boot, the PC and bag goals and the rest. The row names a hunt's target and a trainee, but no event says which Pokémon a catch or a level went to, and a key alone does not say which errand of its kind a span served. In the first version's sweep these rows hold 36% of the closed wasted frames.
2. **Story rows with no `done_when`.** When this section was written: `hideout_elevator` and `league_entrance` in Red, Blue and Yellow, and eight Gold, Silver and Crystal rows, the five Ice Path legs, `warehouse_exit`, `blackthorn` and `board_ship`. Section 7 gives all ten the place test the policy already reads. `board_ship` holds only its place half.
3. **A `done_when` that names a choice the trace does not hold**, such as the fossil.

What the rule credits and refuses on rows already in this note:

1. **Credited.** The item 1 walks of 2.1 and 2.2, when the next `poster_guard` span shows the guard gone and no other row's event lands first. A curiosity in 2.2 that picks up an item ends the join, and the walk stays wasted.
2. **Refused.** red/badges_4 seed 8, `hideout_elevator` spans 12, 15, 17, 19 and 21 (54 to 3,964 frames), each wasted today and found by span 23 under the row join. The row had no `done_when`, and five dry tries came before the success. All stay wasted. Under ruling A only a span that itself reaches the lift's floor at its bound is found, so these dry tries stay wasted.
3. **Refused.** gold/red seed 9, `super_rod` spans 4 (4,209 frames) and 6 (1,364 frames), found by span 10's item, flag and experience under the row join. Fishing has no completion the trace can read, and there are two dry tries. Both stay wasted.

The rule does not touch 2.4 and 2.5. The window and the open span are not span labels, so section 5 reports them and judges neither.

## 4. Effect on every rung

From the candidate baseline sweep of section 5: 65 rungs on seeds 7 to 9 at main with bundle M, each run scored under today's rule and the bounded join from the same step trace.

The bounded join moves 10 of 65 rungs, every one down, by a mean of -0.15 points over all 65:

| rung | today | bounded join |
|---|---|---|
| gold/badges_6 | 3.99 | 0.00 |
| yellow/badges_4 | 12.97 | 10.98 |
| gold/new_game | 1.23 | 0.24 |
| gold/post_game | 1.42 | 0.72 |
| blue/new_game | 1.84 | 1.18 |
| red/new_game | 1.84 | 1.18 |

The other four move less than 0.3 points. The gold/badges_6 move is one span: seed 9's dry span of a story row, 12,918 frames, closed by a row switch, with a heal between it and the return that shows the objective done.

## 5. Before any baseline is written

No baseline is rewritten under the bounded join until both controls pass. Each control scores the same step traces under today's rule and the bounded join. Section 7 rewrites the baseline under ruling A, not under the bounded join.

1. **Bad control.** 916bba2a against its parent f294a368 on red/badges_6, the first Mt. Moon version of `docs/design/gate-paired-seeds.md` with 17 story throws. The candidate baseline is f294a368's seeds 7 to 9. Under the bounded join 916bba2a must still fail the screen on waste and the paired limit.
2. **Good control.** Item 1, 5b25e46d against f5f40f1e on yellow/badges_4. Both gate stages, with every credited span named.
3. **Candidate baseline diff.** Stalls, errors and milestones of the candidate baseline against today's file. Any change there is a stop.

Reported, never judged, in this bundle:

1. **Unresolved share.** The open and paused spans' frames over the run's frames, for every run.
2. **First hits.** Per pair, the difference in the frame each story milestone was first held, with a milestone one arm missed censored at that arm's stop.

### 5.1 Results, 2026-12-06

Both controls fail under both rules, and the candidate diff stops the baseline write.

| control | stage | today's rule | bounded join | verdict |
|---|---|---|---|---|
| bad, red/badges_6 | screen, head minus base | +7.67 | +7.67 | fails both |
| bad, red/badges_6 | paired, 23 seeds | +1.65 (error 0.98) | +1.67 (error 0.97) | fails both |
| good, yellow/badges_4 | screen, head minus base | +7.04 | +4.53 | fails both |
| good, yellow/badges_4 | paired, 23 seeds | +2.20 (error 1.01) | +1.89 (error 0.87) | fails both |

1. **Credited spans.** The bad control's base has 5 (1,800 frames) and its head 4 (1,260 frames). Item 1's base and head have 15 each (13,652 and 21,372 frames), all `poster_guard`, `rocket_boss` or one hideout row. Head seed 8, span 5: `poster_guard`, 5,194 frames, one dry curiosity span of 138 frames before the return showed the guard gone.
2. **Item 1's remaining difference** under the bounded join, head minus base in points: no objective the trace can read +0.66 (mostly `hideout_elevator`), a return that does not show the guard gone +0.65, two or more dry tries +0.46, a row that never returns +0.11.
3. **Same play.** Bundle M changes no step: the 46 good-control runs match the same trees without it, and all 195 candidate runs match the gate run of 652b5d63, whose `pokesim/` and `packages/` equal 9ad1695c.
4. **Candidate diff.** No stall or error changes. Milestones change on 9 rungs, 8 up and crystal/badges_2 down (0.67 to 0.33), and three rungs gain a story kind. These come from main's commits since the baseline was written, not from bundle M, so they stopped this write. The refresh at main is section 7.
5. **Reported only.** Unresolved share, mean (max): bad base 6.08% (17.26%), bad head 6.47% (17.44%), item 1 base 11.77% (47.04%), item 1 head 7.86% (24.98%), candidate 13.42% (gold/post_game 58.8%). Neither control rung earns a story milestone in 108,000 frames on any seed, so the first-hit report is empty there.

## 6. What bundle M adds

Reporting only, with no verdict change:

1. The rung export keeps the ordered span list: row, start frame, frames, events with their frames, how the span closed, its objective and the frame it was shown done. The open span and the paused span carry the same fields with their progressed bit. The export also keeps the frame each story milestone was first held.
2. The gate report prints each run's unresolved share and its bounded-join share. Neither is judged.

## 7. Ruling A and the baseline refresh

The ruling: a span is found when its own objective goes from not done at the span's start to done inside the span. An objective already done when the span began credits nothing, so standing in place earns nothing. There is no backward credit to earlier spans, and the bounded join of section 3 stays held and reported only.

1. **The clause.** `replay/rung.py:441`. The run file keeps `progressed` as goal events alone, so the rule before it can be read back from any run.
2. **The ten done tests.** Each is the place check the policy already makes to move past its step. `at` lists maps with optional bounds, and `off` lists maps the player must not be on (`replay/waste.py`, `places`). In Red, Blue and Yellow: `hideout_elevator` (the hideout's fourth basement floor from x 22) and `league_entrance` (the League lobby or any League room). In Gold, Silver and Crystal: `warehouse_exit` (off the underground warehouse), the five Ice Path legs (each on its own floor, the climb and the exit corridor with bounds), `blackthorn` (Blackthorn City) and `board_ship` (any Fast Ship map). The ship's "or the first-time flag is set" half is not encoded: a `done_when` is all of its checks, and the step is offered only while that flag is unset. Only the span trace reads these keys, so play does not change. No step gets a condition the policy does not already read.
3. **The gate at 4bce7ba1.** All 65 rungs on seeds 7 to 9, read with and without the clause from the same runs. The clause moves 4 rungs, all down:

| rung | without the clause | with it |
|---|---|---|
| red-randomized/badges_4 | 13.43 | 5.27 |
| blue/badges_4 | 13.20 | 6.49 |
| red/badges_4 | 12.51 | 7.79 |
| yellow/badges_4 | 12.97 | 8.38 |

It finds 14 spans by the clause alone, 78,400 frames, all `hideout_elevator`, each shown done 36 frames before it closed. No Gen II span is found by the clause alone in these runs.

4. **Controls.** The bad control of section 5 has no span on the two new Red rows, so it reads the same under the clause: screen +7.67, paired +1.65 (error 0.98). It still fails both stages. Item 1 is closed (section 8), so the good control is not rerun.
5. **The baseline moves.** `tools/ladder/gate-baseline.json` is rewritten from that gate run, every rung at its measured value, red/badges_4 at 7.79. A stale high number only gives a regression more room. Three rungs are worse than the old file by more than 1 point:
    1. gold/red, 0.00 to 2.86: open case 1.
    2. yellow/league_first, 0.00 to 1.05: two seeds now beat the League in the window (milestones 0 to 0.67). Seeds 7 and 9 each spend a 1,692-frame `champion` span between the won final fight and the ceremony, and the League event lands in the next span (`collect_ceremony`). Open case 2.
    3. silver-deep/post_game, 0.00 to 1.01: seed 8 opens a training trip that turns to a heal after 3,271 frames with no battle won, between two heals. Seed 8 has shown it on every gate since 2026-11-28, after the old file was written.

    Milestones rise on 8 rungs and fall on crystal/badges_2 (open case 3). Stalls and errors do not change.
6. **Open cases.** Measured, not bugs, and no new condition for them now.
    1. gold/red `super_rod`: an errand walk with no story row. Seed 8's span 6 (3,691 frames) and seed 9's spans 4 and 6 (section 3) end with no event, and the next spans buy, heal or catch.
    2. yellow/league_first `champion`: the step between the final fight and the ceremony has no story row of its own, and its event lands in the next span.
    3. crystal/badges_2, a known noisy milestone: the Ilex Forest herding step. Seed 9 holds it in some gate runs and not others. Its result changed 7 times across 230 gate folders, and 12 of the paired stage's 23 seeds hold it at this tree. The drop from 0.67 to 0.33 is that swing.
7. **Freshness.** Before this rewrite the baseline was 98 commits touching `pokesim/` or `packages/` behind main, so drift on main read as change on every branch. Each merged bundle now rewrites it with `--write-baseline` as its last commit. That commit's text names every rung worse by more than 1 point with its cause, so small steps cannot add up unseen across rewrites. The gate stops before it plays on a baseline more than 10 such commits behind main (`tools/stage_ladder.py:125`, `:565`, `:722`). The age counts from the commit that last wrote the file, since a squash merge drops the branch commit the file names, to the head's merge base with `origin/main`.

## 8. Item 1, closed

Item 1 (5b25e46d, on f5f40f1e) is parked and not measured again. Across its 69 seeds on yellow/badges_4 the guard was gone earlier on 18, at the same point on 26 and later on 25. The head's extra dry guard tries are training battles and trips a curiosity split, chance after the two runs diverge, not the change. It failed both stages under today's rule and the bounded join (section 5.1). The branch stays as it is, and the person-tile rule is not built.
