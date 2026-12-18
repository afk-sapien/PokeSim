# Achievement credit for the stall watches

Status: proposal, 2026-12-03. The lead accepted step 1, the flag rule and section 4. Every `file:line` is on main at e2edfb59.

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
3. The boss rule moves into it. Live gives back what a lost boss attempt earned (`StallWatch.attempt` and `lost`, `stalls.py:47-59`, `Supervisor.watch_boss`, `runtime/supervision.py:386`). `Gen2Watch` has no such rule, so today the gate keeps credit from a lost room fight that live drops. This move is closed, measured on 2026-12-04, and reopens only on a real case. The note `docs/design/boss-attempt.md` on the branch `docs/boss-attempt-note` holds the count for each of the six weak spots that PR #877 lists.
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
4. A lost room fight. The gate drops its credit as live does. Today `Gen2Watch` keeps it. Dropped on 2026-12-04 with the boss-attempt work (section 1, item 3): 2 of 215 ladder runs had such a fight.
5. One reading sequence through every caller of section 1, with the same credit frames from each. Fails today where copy 5 and copies 1 to 3 differ.
6. The gold-deep seed 7 replay through the gate: it stalls at frame 108,950 today, and passes under section 2 (longest gap 51,787). A slow test.

A guard that passes today and must keep passing: one defeat flag set and cleared ten times with nothing else in between earns at most once.

## 6. Separate lead, measured only

The 17,985-frame wild battle on Victory Road (gold, frames 62,517 to 80,502, during `collection_fetch_tm`): one wild Pokémon, 19 balls thrown, its HP never fell and rose once, the party took damage in 8 readings, nobody fainted, and no credit followed. It is 17% of the stalled gap.

## 7. Steps, for the lead to order

1. The function, its callers and tests 1 and 5, live's rule kept except for flags, and a boss attempt handled as before. About 3 hours of agent time. Test 4 needed the gate to hold a boss attempt as live does. That work is closed (section 1, item 3), so test 4 is dropped.
2. The League rule of section 2 with tests 2, 3, 6 and the farm guard. About 2 hours, plus one Gen I lap measured on the red `post_game` rung, about 45 minutes of run time.
3. Section 4.2.3's experience move then lands in progress-and-recovery step 4, for every caller at once.

## 8. Very old runs

Sections 2 to 4 measure 6 game hours near the first Champion. Real runs go on for 10,000 game hours and more. Measured read only on the eight running hosted adventures, 7,125 to 30,543 game hours deep, over each one's latest 500 game hours, counts only. The rows are the store's `progress_events`. A live stall alert is a `stall` row in the journal (`runtime/emulator.py:523`). It fires after 120 game minutes and 15 real minutes with no credit (`config.py:45-46`).

Rows per 100 game hours, and the live alerts that fired in the 500 hours:

| Run | First-ever (flag, dex, badge, area) | Hatch | League win | Improve | Level | Live alerts |
|---|---|---|---|---|---|---|
| Red, 30,543 h | 0 | 0 | 18.4 | 36.8 | 566.2 | 0 |
| Red, 18,073 h | 0 | 0 | 52.8 | 188.2 | 865.8 | 0 |
| Blue, 13,757 h | 0.6 | 0 | 14.6 | 54.2 | 755.0 | 2 |
| Red, 10,578 h | 0 | 0 | 44.6 | 64.4 | 758.8 | 0 |
| Gold, 8,619 h | 1.0 | 1.2 | 0.4 | 65.4 | 391.0 | 1 |
| Crystal, 8,597 h | 1.2 | 2.0 | 0.4 | 69.2 | 473.8 | 1 |
| Silver, 7,947 h | 2.0 | 4.2 | 0.6 | 74.0 | 430.4 | 0 |
| Yellow, 7,125 h | 0.4 | 0 | 29.0 | 34.4 | 723.6 | 0 |

Every first-ever row is a story flag. No dex, badge or area row came in any of the eight spans. The store keeps its flag set through a reload and a worker restart, and empties it only when the game restarts (`progress_events.FLAGS_KEY`).

The longest gap in game hours under each rule, with the alerts a 120 game minute and 15 real minute watch would fire:

| Run | First-ever only | First-ever and one League lap per epoch | That and a new best level | Alerts under the last rule |
|---|---|---|---|---|
| Red, 30,543 h | 500 | 465.1 | 4.9 | 0 |
| Red, 18,073 h | 500 | 493.6 | 2.0 | 0 |
| Blue, 13,757 h | 496.3 | 388.0 | 6.7 | 5 |
| Red, 10,578 h | 500 | 499.2 | 4.2 | 0 |
| Gold, 8,619 h | 214.1 | 172.2 | 2.2 | 1 |
| Crystal, 8,597 h | 394.1 | 326.6 | 2.2 | 1 |
| Silver, 7,947 h | 306.0 | 272.8 | 1.6 | 0 |
| Yellow, 7,125 h | 305.3 | 294.0 | 4.5 | 6 |

A new best level is read from the `level` and `improve` rows, which come only from level gains. The Reds play about 26 to 32 game hours per real hour, the others about 3.4 to 3.9, so the 15 real minutes hold back every Red gap.

1. First-ever credits have run out on the three deep Reds: none in 500 game hours. The others earn 0.4 to 2 per 100 game hours.
2. Under the epoch rule alone the longest gap is 172 to 499 game hours. A watch that read only that would alert on every run nearly all the time.
3. What keeps old runs quiet is training. Today live counts each Pokémon's own best experience (copy 1) and fired 4 alerts in 4,000 game hours. A new best level, the durable tier of progress-and-recovery section 4.2, would fire about 13.

The rule for a run whose first-ever credits have run out:

1. **A new best level is the durable credit.** A Pokémon earns when it passes its own best level, kept in the store per Pokémon (progress-and-recovery section 4.2, item 2). It cannot loop: a reload replays a level already counted while the table still holds the Pokémon, which section 9 bounds, and each Pokémon earns at most 99 times. Section 4.2.3's move of experience to activity is safe only with it, since experience is what credits these runs today. It costs about 9 more alerts per 4,000 game hours, on Blue and Yellow, the runs with the longest gaps between trainees.
2. **A long-term goal's own work is not a credit.** A hunt's encounters and a goal's steps repeat without end, as errands do (section 4). A hunt that runs long is judged by its kind's limit and the hard ceiling (progress-and-recovery section 4.3). What it is for earns when it lands: the catch is a dex entry or a level gained on the copy.
3. **A finished run earns nothing and is not stalled.** When the finished test of finished-adventures.md section e holds (151 owned, every level 100 credit held, nothing above `SMALL`, nothing a peer asks for), no credit is left. The watch then reports "finished" once, through the f check, in place of a stall alert, and holds its clock. A first-ever credit, a new best level, a peer's demand or a project worth more than `SMALL` ends the finished state and starts the clock again from that frame. So the watch neither alerts forever on a finished run nor goes silent on an unfinished one.
4. Item 3 changes only the alert. The owner ruled section e of finished-adventures.md: a finished adventure gets new goals and never pauses, so the worker keeps playing.

None of the eight runs is finished by that test: each one still levels a trainee every 6 to 13 game minutes on average.

## 9. The Pokémon tables and how far a reload reaches

`Achievements` keeps four tables of Pokémon: each one's most experience, each egg's fewest cycles, each one's best level, and the Gold, Silver and Crystal copies `stalls.collected` credited. Each keeps `KEEP_MONS`, 64 (`runtime/ledger.py:45`), which stays.

**The key.** Copies, experience and eggs use `mon_key` (`runtime/achievement.py:79`): trainer, DVs and species. Levels use `pokemon_key`, with the evolution family in place of the species. A level or experience in the key would tell apart two catches of one species whose four DVs match, but not a copy evolved again after a reload to before its last level, which is the replay the table is for. In Gold, Silver and Crystal a pair of wild catches matches 1 time in 65,536. Two Day Care siblings share the Defense DV and half the time the Special DV, so a pair matches 1 time in 512, and a hatch reaches the copies only as an evolution for a linked adventure (`stalls.py:153`). Red, Blue and Yellow draw wild DVs from two correlated random bytes (`fair_dvs.py:1-7`), so unless the adventure turns Fair wild DVs on, two catches of one species often match. In December 2026 one hosted Yellow run held 6 groups of 2 to 5 copies on one key, 17 copies in all. One group was a boxed copy at level 40, the party copy at 39 and a boxed copy at 38. With one best per key, the party copy trained toward a level its boxed twin already held and earned nothing, so the stall alert fired on a healthy run.

**Copies on one key.** Each key keeps a best for every copy held, highest first, in the rows `key`, `key#1` and so on (`Achievements.ranked`, `runtime/achievement.py:268`). A reading gathers the copies on each key a party copy carries. In Red, Blue and Yellow that includes the boxed copies and the Day Care copy (`held_copies`); Gold, Silver and Crystal readings carry no boxes, so their party copies rank among themselves. The copies are sorted highest first and each is compared with the best at its place, so a copy below its stronger twin earns its own levels. Only a party copy earns. A boxed or Day Care copy holds its place in the sort, so the places stay right, but earns nothing: Day Care levels come from walking, and counting them would let aimless walking silence the stall alert. At equal values a boxed copy sorts before a party copy and the Day Care copy after it, so a party copy that reaches its boxed twin earns, and a Day Care copy that walks past a party copy earns nothing.

A change in how many copies a key holds, by a trade, a release, a hatch or a new catch, takes effect only once the new count has lasted `GAP` frames of scored readings, since a Gen I PC move can show a copy twice or not at all for a moment (`ram.py:467-468`). The pending count lives in memory and a load clears it. The change then refits the bests and earns nothing (`refit`): each copy takes the lowest best at or above its value, a copy with none left starts at its own value, and the bests no copy took are dropped. So a departure frees its place. With bests 50, 40 and 30 and the 50 copy traded, the list becomes 40 and 30, and training the 30 copy counts. A copy a reload brings back starts at its value, so the training it replays earns nothing. One case earns once: a load leaves a copy below its best, and then an equal or lower twin leaves. The copy takes the twin's lower best, so replaying up to its old best earns once. Each such credit needs one more trade or release that lasts, so it cannot repeat by itself. The first reading after the deploy finds one stored best per key and seeds the places below it in silence.

The trainee pick in `Collection.offers` (`policies/collection.py:1981`) uses the same keys. Copies of one Pokémon tie on potential, and each tied copy was offered training in turn. Now only the first by `copy_order` (`policies/collection.py:729`) trains: the most experience, then the party before the boxes, then party slot, or box and box slot. The pick never moves between readings, and the leader's first experience gain ends the tie.

**The eviction.** The Pokémon seen longest ago goes first (`ledger.trim`, `runtime/ledger.py:72`). Every reading puts its party's rows last, changed or not (`runtime/achievement.py:238-240`), and every look at the copies puts the copies it presented last, credited or not (`runtime/achievement.py:177`). Before this, a reading that changed nothing left its party where it was, and the copies kept the order of their first credit. The store keeps the order of its last save.

**Why 64 is enough.** A forgotten key matters only while a save from before it can still be loaded. The one bound the code enforces is the 64 keys each table keeps. How far back a reload reaches is not bounded in game time. Live makes an autosave every 300 game seconds of play and keeps 20 (`config.py:40-41`, the cadence counts game frames, `runtime/reload.py`), so a reload usually goes back at most 100 game minutes of play. It can go further:

- The store keeps the newest 20 saves by count, not by age (`checkpoints.py:226-227`), and a worker writes no autosave in a battle past a third of its timeout or one it judges hopeless (`emulator.py:630-636`), nor through a long battle or a wedged screen in Gold, Silver and Crystal (`gen2/emulator.py:437-441`). The 20 saves then span more than 100 minutes.
- With no save old enough, the reload takes the oldest one there is (`runtime/reload.py:39`).
- A named rewind loads any kept save, however old (`runtime/emulator.py:390-405`).
- A run with no autosave at all keeps playing from where it is. Only a game still in its intro power-cycles, onto blank battery RAM (`_unstick` in `emulator.py` and `gen2/emulator.py`).

The League entry save goes back only to its own attempt, inside the League, where no wild Pokémon is caught. A key is lost while it can be replayed only if 64 other Pokémon are seen between it and the save loaded, which in the usual case is 100 game minutes. In the latest 500 game hours of the eight hosted adventures, the most Pokémon that joined one in any 100 game minutes (catch, improve and receive rows, a receive being a hatch, gift or trade) was 28, on a Red, and 11 in Gold, Silver and Crystal, with at most 3 catches there. Copies are Gold, Silver and Crystal only. Pokémon brought out of the PC write no row, so the party tables have no such count.

**A busy database.** A copy is credited on the look that presents it (`credit`), and a busy database leaves its save for the next look (section 11).

Tests: `tests/test_achievement.py` brings a trainee out at its unchanged level and puts it back for one new Pokémon, then reloads to before its level (no credit), presents a copy again before a 65th copy comes (no credit after), credits a Raichu evolved again at a lower level once, and credits a copy whose save found the database busy once, on its look. `tests/test_same_key_copies.py` trains a copy below its twin (credit), brings back a traded copy by a reload (none), shows a copy twice or not at all for a moment (no change), holds a boxed and a Day Care copy above a party copy (no credit for them, credit for the party copy), plays the case that earns once, seeds the places below one stored best, and offers only the leading copy of tied copies for training.

## 10. The first reading

At a run's first reading, when the store kept no bests, `observe` only sets each one (`runtime/achievement.py:247`). Two first readings still change something.

**A rung climbed before the first reading.** Each generation calls a reading invalid only for an impossible value, such as a minute past 59 or a map past the last (`ram.py:257`, `pokecore/centers.py:65`). Invalid readings past a short grace reload (`emulator.py:771-772`, `gen2/emulator.py:922-923`), and the reload keeps its rung (`runtime/supervision.py:282-283`). If that happens before any reading set the bests, as in a new adventure or with a kept score of another length (`upgraded`), the first valid reading counts nothing and the rung stands. Main started the ladder again there only because it compared its first reading against zeros. A valid reading is no achievement, so the rung stands until the first one, which starts the ladder again (`runtime/supervision.py:343-344`). A new game earns a new area on its first walk out of the house, and a deep run a new best level every 6 to 13 game minutes on average (section 8). Until then the ladder is one rung shorter: a stall reports after two reloads, not three, and gives up after eleven, not twelve (`STALL_RELOADS`, `MAX_RELOADS`). The bound is the first achievement, not a reload's reach, and it takes a glitch.

**The first reading after the deploy.** Main kept each Pokémon's best level and the most held in its shadow ledger, saved at most once a game minute (main's `runtime/ledger.py:162`). A deploy can restore a game a level or a catch past them, and its first reading then counts `level` or `held` (`runtime/achievement.py:227,232`). It saves the new highs at once (line 336), so the second reading and a later worker restart count nothing. The `level` starts the ladder again, and the alert clock is new at a deploy anyway (`stalls.py:36`). That is one credit per adventure, at the deploy. The other bests compare as main's did.

Tests: `tests/test_gen2_quiet_collection.py` climbs a rung before the first reading, which stands through the first valid reading and goes at the first new area. `tests/test_achievement.py` reads main's store one level and one Pokémon held past its highs: `level` and `held` once, the ladder started again, then nothing, after a worker restart too.

## 11. A busy database

**The rule.** Every reason comes from memory and is returned on the reading that earned it. Each write that keeps a reason waits behind one dirty flag and is tried again at the next pass, and nothing is marked seen in a way that loses the reason. This holds for `Achievements` and the progress ledger alike.

**Which rule wins.** The earlier busy fixes of this branch (e037cb91, 9c2a2717, 62a4aaa5) chose the other rule: while the database is busy, mark nothing seen and credit it at the next pass. That makes a reason wait on a write. A busy flag write returned no `flags` on the reading that set the flag, so a stall clock due on that pass fired on the very reading that earned progress. Main credited a flag on its reading, through the count of flags set against a best kept in memory (main's `runtime/supervision.py:349-353`). For the live clock a reason one pass late can be a false stall, so the rule above wins.

**Each write against the rule.**

| Write | Where | A busy database |
| --- | --- | --- |
| Bests, the three Pokémon tables, the most held and the copies | `Achievements.flush`, `runtime/achievement.py:339` | `observe` and `credit` change the tables in memory and set `dirty` (lines 178, 242). The save stays dirty for the next reading. |
| Story flags and the `event` net row of each new flag | `flush`, same transaction | `flagged` takes the flag on its reading (line 330) and queues its row with that reading's frame and goal. The row is written once, with the save. |
| Reload ladder | `Supervisor.progressed`, `runtime/supervision.py:343-351` | Started again in memory on the reading and kept after it. A busy save leaves `unkept` for the next look. |
| Ledger stretch | `ProgressLedger._save`, `runtime/ledger.py:274` | A new stretch or a climb sets `dirty` and the save is tried at the end of each `look`, `durable` and `tripped` (`_keep`, line 268). A failed save is tried again at the next call, not a game minute later. |
| Ledger climb rows | `_save`, line 282 | Each climb queues its row (`_climb`, line 211), written in the stretch's transaction. Main and the earlier branch wrote it on its own and lost it to a busy database. |
| Main's levels and most held | `_save`, line 283 | Section 10's import from the ledger's key. The ledger keeps both in its saved state until the `Achievements` record that holds them is committed, which its save checks in the same transaction. A busy migration write and a busy retry leave the only copy on disk in place, so a worker exit before the next flush loses neither. |

**What stays outside it.** Reads. The store keeps a rollback journal, so a read waits only for another connection's commit. A busy read of the kept flags at the first reading returns no reason, and a first reading counts none anyway. A busy read of today's guard rows leaves a quiet climb for the next look, since `_climb` reads them before it moves the rung and the climb stays due. A guard's climb has no such retry (the cost below). The Supervisor's saves at a reload, a hold or a park are no reason of a reading and stay as on main, for the store busy-write note.

**The cost.** A gain whose save never landed before a worker restart counts once more after it: a best, a Pokémon's experience or level, or a copy. A flag counts none when the worker resumes on the game that set it, since the first reading unions the flags with those kept, but its `event` row is lost with the worker, as under the earlier rule. A ledger climb row queued at a restart is lost too, where main lost it at the busy write.

Two limits need a busy store plus a crash, or touch only the shadow ledger. Both belong to the store busy-write note, not this change.

1. A flag can reset the live clock twice. The flag's write fails, the worker dies, and the worker resumes from an autosave before the flag (Red resumes from the newest valid save, `pokesim/emulator.py:243`). The flag is in neither the kept flags nor the game, so setting it again is new and resets the clock a second time. Main counted the flags set, so a flag set as another cleared reset nothing there.
2. A busy read of today's guard rows can drop one guard's shadow climb. `Supervisor` calls `ledger.tripped` at `runtime/supervision.py:290`, and `_climb` reads the guard rows (line 213) before it moves the rung or queues the row. A busy read leaves neither, and no later look retries a guard's trip. Main moved the rung before that read.

Tests: `tests/test_achievement.py` holds the database busy while a reading sets a flag, while a reading earns every reason, while a copy is credited and while the ladder saves: each reason comes on its reading, the copy and the flag's row are kept once at the next reading, and the ladder starts again in memory. It holds it while main's store is migrated and once more at the retry: main's levels and most held survive the ledger's next save and a worker restart, and the ledger drops them at its first save after the record that holds them is committed. `tests/test_ledger.py` holds it while a stretch begins and while the ledger climbs: the stretch and the climb's row are kept at the next look. `tests/test_progress_events.py` holds it while a flag is set and a goal changes: the flag's row keeps the goal running when it was set.

## 12. An invalid reading

A Gen I party fails validation while a PC transfer writes it. Main compared the Pokémon held only between two valid readings (main's `stalls.py:110-113`), and the worker kept its last valid reading as the previous one for 120 frames of invalid ones, then took the invalid one (main's `emulator.py:505-510`). A drop, a long invalid stretch and the old count again was no rise.

**The rule.** `Achievements.observe` scores only a valid reading of a started game (`scored`, `runtime/achievement.py:67`). Any other reading achieves nothing, and one more than `GAP`, 120 frames, after the last scored reading forgets the count held, so the next rise compares two valid readings at most that far apart (lines 188-192). The cutoff lives in the one function, so every caller passes each reading: the Red worker (`emulator.py:503`), `Gen1Watch` (`scenarios.py:630`) and `find_stalls` (`replay/find_stalls.py:100`) no longer check the reading first. The progress ledger reads only a scored reading (`runtime/supervision.py:340`), as before. The worker's and the headless run's journal baselines use the same `GAP` (`emulator.py:516`, `adapter.py:120`).

**What stays outside it.** Gold, Silver and Crystal pass no count held, and their workers and `Gen2Watch` read only valid, started games. `Quiet` reads only a trusted reading (`invariants.py:202`), so it never sees the stretch, and it counts no `rise` anyway. The scenario replay's stand-in readings (`replay/progress.py:770`) carry neither field and count as scored.

Tests: `tests/test_stalls.py` holds three, two, an invalid reading and a reading before the start, then three: a rise. Two, 150 frames of invalid readings and three again: none. `tests/test_credit_every_caller.py` plays the second case through the Red worker a game minute before the quiet window ends, and the window ends on time.

## 13. Journal entries and the battle-reload count

Main's gate and stage ladder also counted the journal entries a watch returned, such as a trainer won, an item obtained or a map entered. Each one refreshed the gate's quiet clock (main's `replay/rung.py:525-526`) and the stage ladder's clock and count of battle reloads (main's `tools/stage_ladder.py:246-249`).

**The gate's clock, intended.** A journal entry alone refreshes nothing. Section 1 items 2 and 4 give every caller one answer, live's rule, and live never read journal kinds (copy 9). Section 3 item 2 gives items no credit. Section 2 item 2 credits a trainer's defeat flag the first time it is set and a repeat defeat only in a new epoch. So a first trainer win earns through its flag, and a trainer fought again writes an entry and earns nothing. A quiet window filled with such entries is the stall the gate reports (`replay/rung.py:525`).

**The stage ladder's count, partly intended.** Its journal part is intended by the same lines. The rest was not. The count went back to zero on any credit, where live's ladder keeps its rung through more Pokémon held (`KEEPS_LADDER`, `runtime/supervision.py:343`) and never sees a copy credited or a race checkpoint. Main did the same, so the difference is older than this branch. A run that catches a Pokémon, meets a battle it cannot end and reloads to before the catch earns `rise` on each pass, and its count never reached the cap. Both ladders now ask `restarts_ladder` (`runtime/achievement.py:73`), and the stage ladder reads the reasons of the watch's last reading (`scenarios.py:630,761`, `tools/stage_ladder.py:249-252`). Each clock still runs on any credit, as live's stall clock does.

Tests: `tests/test_credit_every_caller.py` fills a gate's quiet window with trainer entries that earn nothing, and the window ends on time (under main's rule, never). The stage ladder plays a catch, then a battle it cannot end, reloading to before the catch, and gives up after the one reload `--max-battle-reloads 1` allows (under main's rule, never).
