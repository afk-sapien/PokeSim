# Achievement credit for the stall watches

Status: proposal, 2026-12-03. No code until the lead's OK. Every `file:line` is on main at e2edfb59.

The numbers come from one measured window per rung: main e7b27820, seed 7, the `post_game` stage of gold-deep, crystal-deep and red-deep, 1,296,000 frames (6 game hours) each, with no stop on quiet. A gap is the frames between two credits. The gate calls a gap of 72,000 frames a stall (`GATE_QUIET`, 20 game minutes, `replay/rung.py:41`).

This note builds on progress-and-recovery.md. It carries section 4.2.1 (one durable-progress function) to the gate and the scenarios, and it proposes the flag rule and the League rule that section 4.2.2 left open. Sections 4.3 to 4.5 do not change.

## 1. One function

Every watch keeps its own copy of "did the run achieve something".

| # | Copy | Where | Flags count as |
|---|---|---|---|
| 1 | `Supervisor.progressed` | `runtime/supervision.py:335`, flags at `:350` | a new high of the number of flags set. Both workers call it (`emulator.py:475`, `gen2/emulator.py:672`), and so do `Gen1Watch.observe` (`scenarios.py:613`) and `find_stalls` (`replay/find_stalls.py:101`) |
| 2 | `Gen2Watch.observe` | `scenarios.py:714`, flags at `:730-731` | a new high of the number set. The gate (`replay/rung.py:525`), `tools/stage_ladder.py:246` and the scenario harness call it |
| 3 | `Quiet.durable` | `invariants.py:207`, flags at `:210-213` | a new high of the number set |
| 4 | `ProgressLedger.look` | `runtime/ledger.py:140` | the bests of copy 1, kept in the store |
| 5 | `GoalWatch.story` | `progress_events.py:283` | each flag the first time it is seen set, kept in the store (`FLAGS_KEY`, `:39`) |
| 6 | Watchdog fingerprint | `app/watchdog.py:489` | not read: achievement id, owned, badges, Hall of Fame, wins, areas |
| 7 | Progress sweep | `app/progress_sweep.py:6-10` | not read: badge, area, owned, League win, a level-up |
| 8 | `held_rose` | `stalls.py:110` | not read: Red, Blue and Yellow holding more Pokémon |
| 9 | `REAL_PROGRESS` | `stalls.py:229`, a copy at `tools/live_soak.py:83` | not read: journal kinds |
| 10 | `_flags_set` | `planning/progress.py:22` | each flag set since the last step, so a flag set again counts again |
| 11 | Project flags | `policies/collection.py:1194` | a flag set since the project began |

Copies 10 and 11 measure a goal's own progress, as the planning monitor does (row 11 of progress-and-recovery section 3). They stay.

The proposal:

1. One `Achievements` in `pokesim/runtime/achievement.py`. `observe(snapshot, rows)` returns the credits one reading earns, each with its reason. Its bests and the flags it has seen live in the store, so a reload or a worker restart keeps them.
2. Copies 1 to 9 call it, so live supervision, the gate, `stage_ladder`, the scenarios, `find_stalls`, `Quiet`, the ledger, the watchdog and the sweep all read one answer.
3. The boss rule moves into it. Live gives back what a lost boss attempt earned (`StallWatch.attempt` and `lost`, `stalls.py:47-59`, `Supervisor.watch_boss`, `runtime/supervision.py:386`). `Gen2Watch` has no such rule, so today the gate keeps credit from a lost room fight that live drops.
4. The first PR keeps live's rule (copy 1) for everything but flags, so the gate and the scenarios move only where they disagree with live, each with a failing test. Section 4.2.3's move of experience to activity then lands for every caller at once.

## 2. Flags the game clears

The rule:

1. A flag earns once, the first time it is ever set. The flags seen are a union kept in the store, as `GoalWatch.story` already does. A flag cleared and set again earns nothing, so no loop that sets and clears a flag can earn.
2. One exception, the League lap. A trainer-defeat flag that the game cleared and that is set again earns once per epoch. Any first-ever credit moves the epoch: a new flag, a badge, a Pokédex entry, a first-ever area, a hatch. A repeat never moves it: a defeat flag set again, a Hall of Fame entry after the first, a League win. So a loop that clears and wins the same rooms earns one lap, then nothing until the run achieves something new. That keeps section 4.2.2: a League win is not progress by itself, and a winning rematch loop that gains nothing goes quiet after one lap.
3. Every other flag the game clears earns only its first set.

Every reset found, counted in the measured windows. Each name was cleared once per window.

| Reset | Flags | Cleared, gold / crystal / red | Set again, gold / crystal | Earns again |
|---|---|---|---|---|
| Gen II League lap, cleared at the Indigo Plateau Center and in Lance's room | 5 defeat flags (Will, Koga, Bruno, Karen, Lance) | 5 / 5 / 0 | 5 / 5 | once per epoch |
| The same lap | 9 room door flags, plus Oak and Mary in Lance's room | 10 / 10 / 0 | 9 / 9 | no |
| Bug-Catching Contest days, Gold | 10 contestant flags | 10 / 0 / 0 | 10 / 0 | no |
| Day Care | the man in the Day Care or on Route 34, parents 1 and 2 | 4 / 4 / 0 | 1 / 1 | no |
| National Park gate, contest day | officer and warp flags | 2 / 0 / 0 | 0 / 0 | no |
| Weekday sibling, Crystal | Santos of Saturday | 0 / 1 / 0 | 0 / 0 | no |
| Seafoam Islands, Red | in Seafoam Islands, cleared on Route 20 | 0 / 0 / 1 | none | no |
| Gen II temporary flags | 8 `EVENT_TEMPORARY_UNTIL_MAP_RELOAD` flags, cleared on every map load | not seen set | none | no |
| Gen I League lap | the four Elite Four flags and the champion flag (`ELITE_FLAGS`, `CHAMPION_FLAG`, pokecore `gen1.py:281-283`). `policies/team.py:344` reads them each lap | not measured, red-deep ran no lap in its window | | once per epoch |

The measured effect, longest gap in frames and the gaps of 20 game minutes or more:

| Rule | gold-deep | crystal-deep | red-deep |
|---|---|---|---|
| Today, a new high of the number set | 107,146, 1 gap | 37,484, 0 | 15,679, 0 |
| Item 1 alone, each flag once | 102,469, 1 gap | 37,484, 0 | 15,679, 0 |
| Items 1 and 2 | 51,787, 0 | 37,484, 0 | 15,679, 0 |

Item 1 alone finds 5 credits in gold and 3 in crystal that today's rule hides, new flags set while earlier clears held the number below its high. It does not close gold's gap. Each window ran one lap, so the epoch never held a credit back. The farm tests of section 5 cover it.

## 3. What postgame play achieves that the watch does not see

Sims are 99% postgame. Measured in the same windows:

| Per 6 game hours | gold-deep | crystal-deep | red-deep | Proposal |
|---|---|---|---|---|
| League room wins | 5 | 6 | 0 | earn by section 2 |
| Hall of Fame entries | 1 | 1 | 0 | credited today |
| Prize money earned / spent | 22,900 / 38,200 | 23,716 / 5,200 | 0 / 19,700 | no credit |
| Items gained / used | 132 / 127 | 25 / 61 | 14 / 14 | no credit |
| Experience | 156,808 in 288 steps | 153,657 in 277 | 32,526 in 690 | activity, per section 4.2.3 |
| Party at level 100, start / end | 5 of 5 / 3 of 5 | 4 of 6 / 3 of 6 | 3 of 6 / 2 of 6 | |
| Frames in gaps of 20 minutes or more | 107,146 (8.3%) | 0 | 0 | |

1. A level 100 Pokémon earns no experience, so a party of only level 100 earns no experience credit today. The trainee's best level is its durable credit, the open question 1 of progress-and-recovery section 8.
2. Money and items get no credit. They are means, and buying and selling moves them forever. A TM or a key item sets a flag and earns through it.
3. Gold's one long gap held the League lap: the five room goals ran 60,008 frames with no credit. Under section 2 the lap earns at each room.

## 4. Errands that earn nothing

Gold's 107,146-frame gap by goal: League rooms 60,008, `collection_release` 23,129, `collection_fetch_tm` 20,505, `buy_balls` 1,840, `heal` 1,664.

The proposal: an errand earns nothing for its own work.

1. An errand that earned by finishing would make a loop of errands look like progress. The Pack hand-off loop fixed in #791 was `train_pc` and `peer_store` passing a Pokémon back and forth, and every pass finished.
2. What an errand is for earns when it lands: the TM's flag (Victory Road's Earthquake is a first-ever flag in gold's window), a catch that needed the box space.
3. How long an errand may run is its goal kind's limit (progress-and-recovery section 4.3), not credit. A release that runs past its kind's limit is a stall of that goal.

The cost: the gate's limit still has to hold the errands between two credits. Gold's two errands took 43,634 frames, 61% of the 72,000-frame limit. With section 2 the gap ends at Will's win and the longest is 51,787.

## 5. The tests that fail today

1. A flag that is set while another clears, so the number set holds. Copies 1, 2 and 3 give no credit today.
2. A League lap after a first-ever credit: the game clears the five defeat flags and the run wins each room. Each earns once. Today none does.
3. A winning rematch loop with nothing new: the second lap earns nothing. Fails today in copy 1, where each League win is a new high of `wins`.
4. A lost room fight. The gate drops its credit as live does. Today `Gen2Watch` keeps it.
5. One reading sequence through every caller of section 1, with the same credit frames from each. Fails today where copy 5 and copies 1 to 3 differ.
6. The gold-deep seed 7 replay through the gate: it stalls at frame 108,950 today, and passes under section 2 (longest gap 51,787). A slow test.

A guard that passes today and must keep passing: one defeat flag set and cleared ten times with nothing else in between earns at most once.

## 6. Separate lead, measured only

The 17,985-frame wild battle on Victory Road (gold, frames 62,517 to 80,502, during `collection_fetch_tm`): one wild Pokémon, 19 balls thrown, its HP never fell and rose once, the party took damage in 8 readings, nobody fainted, and no credit followed. It is 17% of the stalled gap.

## 7. Steps, for the lead to order

1. The function, its callers and tests 1, 4 and 5, live's rule kept except for flags. About 3 hours of agent time.
2. The League rule of section 2 with tests 2, 3, 6 and the farm guard. About 2 hours, plus one Gen I lap measured on the red `post_game` rung, about 45 minutes of run time.
3. Section 4.2.3's experience move then lands in progress-and-recovery step 4, for every caller at once.
