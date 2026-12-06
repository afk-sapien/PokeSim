# Gen II training rate: one rule for the trainee

Status: revised 2026-12-05 for the lead's ruling on 82b4e20a and the outside review. Bundle N. Code comes arm by arm (section 3), each piece with its failing tests first. Every `file:line` is on main at 7292214e. Arm 3 (Room 2) was measured and dropped as built on 2026-12-06 (3.5, 5.10). The self-KO race fix passed and arm 4 changed nothing, both on 2026-12-06 (3.5).

**Pass line.** Per arm, measured on trainee levels and net trainee experience per all elapsed game frames (section 3): Gold rises, Silver and Crystal do not fall, and trainee faints and the longest stretch with no trainee experience do not get worse. Each piece ships only if its own arm beats the arm before it. If Gold lands at 1.0x or below, N does not merge and the trace goes to the lead.

Words used here:

- The share: the Gen II held item that splits a battle's experience with its holder.
- The egg: the held item that pays its holder 1.5x.
- Full pay: what one participant earns from a battle with no share held in the party (section 6).
- Fight room: what `fight_room` (`gen2/ledger.py:134`) counts, the lesser of HP above the heal line and strong-move PP.
- Tall: a trainee at or above a room's line (section 2.1), the `walk_fighters` test (`gen2/training.py:182`).

How numbers are marked:

- **Measured** is a number from a run, with its trace. Traces under `pg-trace/` are scratch files kept outside the repo: `win2/<game>/post_game/seed-N/win.jsonl` has one row per training battle, `trip/<game>/post_game/seed-N/trip.jsonl` has goal, map and battle per step plus each heal check. Both come from 108,000-frame replays of gate 20261205-191654, about 107,150 traced frames each.
- **Nominal** is cartridge arithmetic without the game's integer rounding (section 6).
- **Model** is an estimate, not yet run.

A battle count means training battles that ended inside the window. The trip trace counts one more start on gold/7, gold/9 and crystal/7, where a battle began on the last traced frame and never ended. So Gold has 109 battles (35, 37, 37) and Crystal 43 (14, 11, 18).

## 1. The cause N fixes first

On the post_game replays Gold's trainee earns half of full pay in most training battles, where Crystal's earns all of it or more. The share decides who leads.

- A trainee that holds the share leads only while it has fight room (`training_lead`, `gen2/training.py:210-226`).
- Once its strong PP runs out, a partner leads and the trainee earns only the holder's half.
- Its own wear never sends the party to heal while a partner can fight. Only fainting does (`gen2/training.py:207`).
- A trainee without the share, or one the share cannot reach because the bag has no room (`share_room`, `:125-137`), leads every battle and heals on its own wear (`trainee_slot`, `:149-157`, and `:205-206`). That is the Crystal and Silver post_game fixtures today (section 5.2).

Measured, `pg-trace/win2/{gold,crystal}/post_game/seed-{7,8,9}/win.jsonl`:

| Seed | Trainee led | Not led | Median pay |
|---|---|---|---|
| gold/7 | 23 of 35 | 12 | 0.99 |
| gold/8 | 10 of 37 | 27 | 0.5 |
| gold/9 | 11 of 37 | 26 | 0.5 |
| crystal/7, 8, 9 | 43 of 43 | 0 | 1.5 alone (24 battles), 0.75 in the 19 a switch split |

- Every one of the 65 Gold battles the trainee did not lead had the same state: strong PP out, HP at or above the heal line.
- The Gold trainee held the share in all 109. No Gold battle was split by a switch.
- The Crystal trainee held nothing and was traded in all 43, which pays 1.5x (section 6).
- The 19 split Crystal battles are a scope question for the lead (section 5.1).

## 2. The rule

The trainee's level decides the room, the lead and the held item. Above the line all three games walk the same way.

### 2.1 Lines

A line is the room's top wild level plus `LEAD_MARGIN` (5, `gen2/training.py:162`), from each cartridge's wild table.

| Room | Gold and Silver top | Line | Crystal top | Line |
|---|---|---|---|---|
| Silver Cave Room 1 | 45 | 50 | 46 | 51 |
| Silver Cave Room 2 | 48 | 53 | 48 | 53 |
| Silver Cave Room 3 | 51 | dropped | 53 | dropped |

The Room 2 and Room 3 lines are for reference. Arm 3 walked Room 2 from its line and took Room 3 out of the fallback (G5). It was dropped (3.5), so N keeps today's rooms.

### 2.2 At or above the Room 1 line

1. Heal (arm 1): a tall trainee's own wear sends the party to heal: HP under the heal line, a status, or no strong PP left. That is the check `:205-206` makes for a trainee without the share today, extended to a tall trainee that holds it. Items and room stay as they are. A partner's wear alone does not send the party to heal while another fighter has room.
2. Lead: `training_lead` already puts the trainee first while it has fight room, so with heal trips on its own wear the trainee leads every battle. The partner still leads when the trainee cannot (fainted, or G1 and G2 below).
3. Held item (arm 2): with the egg owned, the trainee holds the egg and the share goes to the bag. Without the egg, the trainee keeps the share. Leading alone with the share pays about the same as holding nothing (section 6), so there is no menu trip for the share alone.
4. In all three post_game fixtures the egg sits on a boxed Pokémon (measured, `data/ladder/{gold,silver,crystal}/post_game/start.state`), so the first swap fetches it from the PC the way the share fetch does (`gen2/training.py:476-485`).
   - With a full party and a carried egg, the fetch waits on the hatch walk only while that egg has at most 1 cycle left (`HATCH_WAIT`). Otherwise the PC visit stores the carried egg furthest from hatching and fetches the holder. The egg keeps its cycles in the box, and the hatching trip brings it back out once the holder is a spare.
   - The same rule serves the share fetch and a boxed trainee joining, through one path. It reads only the snapshot, so it adds no saved state.
   - Measured pace before the bound, `arm-n/egg-cycles/crystal/seed-{7,8,9}/probe.jsonl`: the carried egg joined at 20 cycles and ended each 432,000-frame run at 8, after 2,991 to 3,196 steps. That is about 35,000 frames per cycle on the training walk, with 72 percent of walk frames in battle. A whole hatch from 20 cycles would take about 700,000 frames, so the fetch waited all run.
5. Room: Room 1, as today. Arm 3 (Room 2 from its line) was dropped (3.5, 5.10).

### 2.3 Below the Room 1 line

- With the share: the walk of today. The trainee holds the share, a partner leads, Room 1.
- Without the share in the bag, the party or the boxes, or with the share blocked by a full bag: the walk of today. The trainee leads and switches out of a battle it would lose (`gen2/training.py:463-469`, `trainee_switch` at `gen2/policy/battle.py:775`). `shareless` (`:115-118`) does not look in the item PC or the Day Care, so a share there reads as missing. Not changed in N.
- The egg when no trainee leads: N does not put it on the trainee. There it would replace the share and pay nothing in every battle a partner leads. On gold/8 that is 27 of 37 battles at 0 instead of 0.5 (measured, `pg-trace/win2/gold/post_game/seed-8/win.jsonl`).
- If the egg already sits on the trainee, the share hand-off swaps it into the bag as it does today (`gen2/training.py:470-487`).
- With no training project the shop's rule stands: the egg goes to the lowest level (`gen2/champion_shop.py:310-312`).

### 2.4 Guards

Each guard gets a failing test before its code. A guard that already holds on base gets a test that passes on base, and the PR says so.

| Guard | Rule | Ships with |
|---|---|---|
| G1 | The trainee leads only with a move that damages the foe in front of it, for example a Ground and Water foe against a trainee with only Electric damaging moves | arm 1 |
| G2 | After 2 trainee faints in one project, or 2 heal trips in a row with one win or fewer between them, the partner leads again for that project | arm 1 |
| G3 | An egg that cannot be moved costs the bonus, never the project, and the share stays on the trainee until the egg is in hand | arm 2 |
| G4 | A room change resets the per-room experience baseline, and a stand-down for one trainee does not close the room for the next | arm 3, dropped |
| G5 | Room 3 is out of the fallback scan, and the fallback orders maps by the trainee's level, not the party's best (`:109-110` reads the party's best today) | arm 3, dropped |

Notes per guard:

- G1. On base the zero-score switch (`gen2/policy/battle.py:230-234`) already sends a partner that can score, when the party is not trapped. The test covers that case, which may pass on base, and the case with no partner that can damage the foe, where the party runs instead of fighting on.
- G2. Faints count over the whole project. The count lives in the stand-down monitor (`gen2/standdown.py:36-55`), which already persists across reloads, under one key per trainee and project. That adds a key kind, not a table or field. **For the lead:** if a new key kind counts as new saved state, the count moves to memory and a reload re-arms the trainee lead.
  - Project scope (`project_scope` in `gen2/standdown.py`). A terminal project trains its Pokémon to a level and follows it through evolution, so the key is the trainee and its level goal. The next ten-level project for the same Pokémon starts its counts and stand-downs afresh, and an evolution inside a project keeps them. Any other project trains toward the species it evolves into and ends when it does, so its key is the trainee and that species. A project dropped and picked again for the same goal counts as the same project and keeps what it counted. The egg stand-down (G3) uses the same scope.
- G3. Today three refusals of a project's item task stand the project down (`gen2/training.py:121-122`). The egg task must not count toward that. Tests: an egg the walk cannot fetch three times running leaves the project training with the share on, and a still-boxed egg leaves the share on the trainee.
- G4. Today `observe` sets `gained` once per project (`gen2/training.py:640-643`) and `site_failed` closes `site:<map>` for every later trainee (`:651-654`, `gen2/standdown.py:99-101`). The fix resets `gained` when the derived room changes and puts the trainee in the site key. Old `site:<map>` counters in saved runs stop being read.
- G5. Tests: with Room 1 and Room 2 standing down the fallback never returns Room 3, and among the rest it picks the highest wild level the trainee outlevels.

### 2.5 Events

1. Level up across the Room 1 line: from the next decision the trainee is tall, leads, and heals on its own wear. With arm 2 and the egg owned, the next goal is the item swap.
2. Level up across the Room 2 line: nothing changes, since arm 3 was dropped.
3. A room stands down (a whole stint there gave no experience): the walk falls back to the next room whose line the trainee meets, then to the fallback list (G4, G5).
4. A losing fight: `trainee_switch` swaps the trainee out before the foe moves. The trainee stays a participant and splits that battle with the partner sent in. After the battle its own fight room decides the heal, as in 2.2.
5. A fainted trainee: the party heals, as today (`gen2/training.py:207`), and the faint counts toward G2.

### 2.6 State

N adds no saved field. Room, lead and items are derived from the snapshot and the current project at each decision.

- Room: `site` already runs at each decision (`gen2/training.py:421-425`) and writes its answer onto the project, where only the stand-down reads it (`:653`, `gen2/standdown.py:174`). Arm 3 added a line test inside `site` and was dropped.
- Lead: `training_lead` and `walk_fighters` run at each decision. G2 reads its monitor count (2.4).
- Items: from the trainee's level, the line, and whether the egg is owned (bag, party, boxes).
- The saved key `share_holder` keeps its name and its place. It now names the boxed holder of the item the fetch brings, the share or the egg, and it is set when the fetch first waits on a hatch walk, not when the PC trip starts. Hatching waits on it only while a training project runs. A save written by main names a share holder there, and it reads the same: the fetch withdraws that holder and a stall still sets the project aside.

A rewind below a line, a reload to a save from before the trainee crossed it:

- The next decision sees the lower level. It picks Room 1 and the below-line walk of 2.3.
- If the egg sits on the trainee, the share hand-off puts the share back on and the egg goes to the bag (`gen2/training.py:470-487`). That can mean one menu trip back at the line.
- A reload drops the running menu task (`runtime/reload.py:16`), so a swap the rewind cut restarts from the snapshot.
- The G2 count is in the monitor, so it survives the reload.

A trainee change, a new project:

- The project identity changes. Room, lead and items follow the new trainee's level.
- Under the line the new trainee takes the share as today. The egg stays where it is.
- Tall, the new trainee takes the egg from the old one through the arm 2 swap.
- G2 and G4 keys carry the identity, so the new trainee starts with no back-off and every room open.

## 3. Measure

### 3.1 Arms

Each arm is the arm before it plus one piece, on the same start state.

| Arm | Adds | Guards |
|---|---|---|
| base | main at 7292214e | none |
| 1 | the wear check: a tall share trainee heals on its own spent fight room (2.2 step 1) | G1, G2 |
| 2 | the egg on a tall trainee, the share to the bag | G3 |
| 3 | Room 2 by the trainee's level. Dropped, so arm 4 builds on arm 2 | G4, G5, the Room 2 walk tests |
| fix | the self-KO turn race (3.5), on arm 2 | its own tests |
| 4 | (b): a tall trainee's fight room counts the PP of every damaging move the room's foes do not resist, not only strong moves. Built on the fix. No effect, so not in N (3.5) | none new |

Crystal and Silver should not move in arm 1, since their trainee holds no share. A move there comes from a guard and the report says which.

### 3.2 Runs and metric

Replays of gold/8, silver/9 and crystal/9, post_game rung, 432,000 frames each, every arm from the same start.

Per run:

1. Trainee levels per all elapsed game frames. Levels are experience gained over each level's size, so part levels count.
2. Net trainee experience per all elapsed game frames.
3. Heal, the return walk, item fetches, tidying and errands all count in the frames.
4. Trainee faints (even when the party wins), blackouts, heal trips and frames per trip.
5. The longest stretch with no trainee experience, and stand-downs (kind and map).

If the project changes trainee inside the window, the report gives each trainee's part and says so.

### 3.3 Model, not a pass line

- Arm 1, gold/8: if the trainee leads all 37 battles, pay per battle rises 1.57x (10 at 1.0 and 27 at 0.5 today, measured, `pg-trace/win2/gold/post_game/seed-8/win.jsonl`). Heal trips take some back. At 1 trip per 10 wins it is about 1.37x.
- Arm 2: about 1.5x on top, nominal, for a lone trainee with the share in the bag.
- Arm 3: Room 2's full pay per win is 1.20x Room 1's in Gold and Silver and 1.17x in Crystal, nominal. Its frames per win and its wear are unmeasured.
- For the full rule that is about 2.0x on Gold and 1.5x on Crystal. If arm 3 lands under 1.6x on Gold or 1.2x on Crystal against base, that triggers a second look at which part of the model is off. It is not a second pass line.

### 3.4 Room 2 walk tests, before the arm 3 replays

1. A unit test on each cartridge's own map data: from the Silver Cave Pokémon Center, the training walk goal for Room 2 has a route to an encounter tile.
2. A replay smoke: the trainee reaches Room 2 and wins a wild battle there within 20,000 frames of leaving Room 1.

### 3.5 Results

Each arm's raw rows are `arm-n/<arm>/{base,arm}/{gold,silver,crystal}/post_game/seed-{7,8,9}/arm.jsonl`, one row per battle and one final row.

From arm 2 on, each run reports each trainee's part (3.2). A new trainee shows as a battle whose experience before differs from the last trainee battle's experience after, since experience moves only in battles. A part runs from its first battle's start to the next part's first battle, and the first part from the window's start. Parts count finished battles, so a part can sit a little under the run's net total (by 94 on base silver/8).

#### Arm 2, `arm-n/arm2-bound`

Net trainee experience per elapsed frame, arm 2 over base:

| Game | Seed 7 | Seed 8 | Seed 9 | Pooled |
|---|---|---|---|---|
| Gold | 1.45 | 1.38 | 1.42 | 1.41 |
| Silver | 1.07 | 1.07 | 1.09 | 1.08 |
| Crystal | 1.88 | 1.22 | 1.66 | 1.55 |

Gold and Crystal kept one trainee in all 12 runs. Silver changed trainee in all 6, so its row mixes trainees. Silver's parts:

| Seed | Side | Part | From frame | Frames | Battles | Splits | Experience |
|---|---|---|---|---|---|---|---|
| 7 | base | 1 | 0 | 415,899 | 107 | 0 | 139,554 |
| 7 | base | 2 | 415,899 | 16,068 | 5 | 5 | 1,806 |
| 7 | arm 2 | 1 | 0 | 363,963 | 83 | 0 | 141,825 |
| 7 | arm 2 | 2 | 363,963 | 68,018 | 23 | 23 | 8,865 |
| 8 | base | 1 | 0 | 431,990 | 120 | 0 | 139,722 |
| 8 | arm 2 | 1 | 0 | 369,190 | 88 | 1 | 140,889 |
| 8 | arm 2 | 2 | 369,190 | 62,791 | 21 | 21 | 8,684 |
| 9 | base | 1 | 0 | 157,206 | 7 | 0 | 5,737 |
| 9 | base | 2 | 157,206 | 262,684 | 108 | 2 | 127,566 |
| 9 | base | 3 | 419,890 | 12,095 | 4 | 4 | 1,958 |
| 9 | arm 2 | 1 | 0 | 166,446 | 7 | 0 | 5,737 |
| 9 | arm 2 | 2 | 166,446 | 173,715 | 73 | 1 | 127,963 |
| 9 | arm 2 | 3 | 340,161 | 91,827 | 32 | 32 | 14,150 |

- The Marathon goal holds training up with no trainee, at the same frames in base and arm 2 (5.8).
- On seed 9 the trainee of the TM errand before the Marathon is not the project's trainee after it (part 1).
- Each last part is the next trainee, under the Room 1 line with no share. Every one of its battles splits (5.9).
- The trace counts a second trainee on base silver/8 at the window's end, with no finished battle.

Silver's project after the Marathon ends with about the same experience in both arms, so its frames from the Marathon's end to the project's end compare the arms directly:

| Seed | Marathon ends | Base project frames | Arm 2 project frames | Base over arm 2 |
|---|---|---|---|---|
| 7 | 191,114 | 224,785 | 172,849 | 1.30 |
| 8 | 173,902 | 258,088 or more | 195,288 | 1.32 or more |
| 9 | 148,482 | 271,408 | 191,679 | 1.42 |

Base silver/8 had not ended its project by frame 432,000.

#### Arm 3, `arm-n/arm3`

Arm 3's base is arm 2's tree. Each base run matches arm 2's arm run to the frame, and arm 2's base runs match arm 1's arm runs, so the arms chain back to main.

Net trainee experience per elapsed frame:

| Game | Over | Seed 7 | Seed 8 | Seed 9 | Pooled |
|---|---|---|---|---|---|
| Gold | arm 2 | 1.03 | 1.08 | 1.02 | 1.05 |
| Silver | arm 2 | 0.98 | 1.01 | 1.01 | 1.00 |
| Crystal | arm 2 | 1.06 | 0.90 | 0.87 | 0.95 |
| Gold | main | 2.00 | 2.13 | 1.97 | 2.03 |
| Silver | main | 1.04 | 1.08 | 1.10 | 1.08 |
| Crystal | main | 1.99 | 1.10 | 1.45 | 1.47 |

Whole trainee levels over arm 2, summed over the three seeds: Gold 1.04, Silver 1.03, Crystal 1.00.

Arm 3 beats arm 2 on Gold only. It is flat on Silver and loses on two of three Crystal seeds. The lead dropped it as built.

Against the model (3.3), the full rule so far lands at 2.03x on Gold and 1.47x on Crystal over main. Both clear the second-look lines. Crystal seed 8 alone is 1.10x.

The Room 2 smoke (3.4) passes on all 9 runs. From the first step out of Room 1 into Room 2 to the end of the first won wild battle there: Gold 1,818 to 2,368 frames, Silver 2,286 to 6,766, Crystal 3,268 to 8,741.

Where the time goes:

- Gold: a Room 2 win pays 1.16x to 1.19x a Room 1 win, at about the same 1,460 frames per battle. The model said 1.20x. Room 2 holds 40 to 42 percent of the window. Each walk back from a heal crosses Room 1 and fights there, so 47 to 49 of the 123 to 128 training wins stay in Room 1. The median heal trip grows from 2,498 to 5,539 frames.
- Crystal: Room 2 holds 1 to 6 percent of the window. Room 1 battles run 3,000 to 3,400 frames and wear the trainee, so the walk turns back to heal before it reaches Room 2. That happens 13 times on crystal/7 and twice on crystal/9 before the first entry, which comes 222,043 and 59,763 frames after the site moves to Room 2. The median heal trip grows from 2,188 to 2,951 frames.
- Silver: the project after the Marathon ends 185,160, 181,661 and 181,478 frames after the Marathon's end on seeds 7, 8 and 9, against 172,849, 195,288 and 191,679 on arm 2. Arm 2 over arm 3 is 0.93, 1.08 and 1.06.

Other measures, arm 2 then arm 3, summed over the three seeds (medians and dry stretches are means of the seeds):

| Game | Heal trips | Median frames per trip | Trainee faints | Blackouts | Stand-downs | Splits | Longest dry stretch |
|---|---|---|---|---|---|---|---|
| Gold | 39, 36 | 2,498, 5,539 | 0, 0 | 0, 0 | 0, 0 | 0, 0 | 45,617, 45,573 |
| Silver | 6, 9 | 3,099, 5,594 | 0, 0 | 0, 0 | 0, 0 | 78, 80 | 112,600, 112,585 |
| Crystal | 96, 91 | 2,188, 2,951 | 17, 19 | 0, 0 | 0, 0 | 71, 67 | 30,671, 29,645 |

A trainee faint here is a battle the trainee starts up and ends down. The trace's in-battle faint flag misses a Crystal case where the trainee is the only one sent out and the party still stands at the end. The flag caught 4 of the 17 and 7 of the 19. Gold and Silver have no such case. The Crystal faint counts reported for arms 1 and 2 came from the flag. Recounted this way from the arm 1 and arm 2 runs, Crystal faints on seeds 7, 8 and 9 are 11, 5 and 7 on main (23), the same on arm 1, and 2, 12 and 3 on arm 2 (17). Arm 2 is worse on seed 8.

Gold and Crystal kept one trainee in all 12 runs. Silver changed trainee in all 6. Silver's arm 3 parts (its base parts are the arm 2 rows above):

| Seed | Part | From frame | Frames | Battles | Splits | Experience |
|---|---|---|---|---|---|---|
| 7 | 1 | 0 | 376,274 | 90 | 0 | 139,422 |
| 7 | 2 | 376,274 | 55,716 | 19 | 19 | 7,685 |
| 8 | 1 | 0 | 355,563 | 84 | 0 | 139,522 |
| 8 | 2 | 355,563 | 76,420 | 27 | 27 | 12,135 |
| 9 | 1 | 0 | 166,394 | 7 | 0 | 5,737 |
| 9 | 2 | 166,394 | 163,566 | 79 | 0 | 128,145 |
| 9 | 3 | 329,960 | 102,024 | 35 | 34 | 15,215 |

#### The self-KO race fix, `arm-n/g2fix`

16 of arm 2's 17 Crystal faints came from one foe kind that knows a self-KO move. The trainee stood far enough over it to fight the battle out, so it took the blast. The fix runs the trainee's turn race (the one it already runs against a foe that traps) against a foe that knows a self-KO move too: a partner comes in when the foe could move first.

Base is arm 2's tree with the hatch bound, and its rows match arm 2's arm rows. Per seed 7, 8 and 9, base then fix:

| Game | Faints | Partner faints | Blackouts | Net experience | Over base |
|---|---|---|---|---|---|
| Gold | 0, 0, 0 then the same | 0 | 0 | the same on every seed | 1.00 |
| Silver | 0, 0, 0 then the same | 0 | 0 | the same on every seed | 1.00 |
| Crystal | 2, 12, 3 then 1, 0, 1 | 0, 1, 1 then 0, 0, 0 | 0 | 110,504, 97,737, 109,491 then 134,985, 118,249, 112,332 | 1.22, 1.21, 1.03 |

- The two faints left are to an ordinary foe, not one that knows a self-KO move.
- The fix switched 30 times against such a foe. In 5 the foe knocked itself out on the partner, in 25 the partner knocked it out. The trainee earned its share in all 30 and no partner went down.
- Gold and Silver match base to the frame. The race changed no decision there.

#### Arm 4, `arm-n/arm4`

Arm 4 on the fix changes nothing. All 9 runs match the fix's runs byte for byte, so arm 4 is not in N.

A probe on the arm 4 tree read each heal check on the walk with a tall trainee (2,658 to 2,796 per Gold run, 940 to 1,186 per Silver run, 2,203 to 2,420 per Crystal run). The rule is live there: it reads the map's wild type lists every time. It never finds an attack to add:

- Gold: besides its strong attack and a move with no power, the trainee has two attacks, and one of the map's three wild type lists resists each of them. One resisting list is enough to leave an attack out.
- Silver: where the trainee has an attack outside the strong ones, one of the three lists resists it too. Otherwise it has only a move with no power.
- Crystal: every move outside the strong ones has no power.

## 4. The heal trip

Measured, `pg-trace/trip/{gold,crystal}/post_game/seed-{7,8,9}/trip.jsonl`, with HP loss from the win2 files. A heal trip runs from the heal check to the nurse.

- Every heal used the nearest Pokémon Center.
- Crystal: 12 heal trips in 43 battles, 1 per 3.6. All 12 began in the Silver Cave, 8 in Room 1 and 4 Outside, where 28 of the 43 battles were. That is 1 per 2.3 there. The other 15 battles were in Union Cave (section 5.6).
- Crystal causes, from the trace's heal check rows: 10 at the HP line, 1 on a status, 1 after the trainee fainted (crystal/7). Strong PP was left in all 12.
- Crystal, Room 1 to healed: 8 trips, 1,576 to 5,397 frames, median 3,306. Outside to healed: 4 trips, 876 to 1,972 frames. Back to the next training battle: about 1,100 to 1,700 frames.
- Once per Crystal run the heal walk stops on Silver Cave Outside and the training goal runs about 1,380 frames before the heal check fires again. On crystal/7 the trainee was fainted through it. The step inside it is not traced. This trace counts the trip as one, from the first check to the nurse.
- Errands after Crystal heals: 3 were followed by a TM fetch, 18,068 to 20,359 frames before training resumed. 2 were followed by a hatch, box and TM fetch chain, 25,695 and 29,141 frames.
- Crystal's trainee lost 0.3 or more of its HP in 9 of 43 battles. It fainted once, on crystal/7.
- Gold: 1 heal trip in 109 battles, on gold/7, 4,234 frames, then a shop errand, 11,616 frames to the next battle. Gold's trainee lost no HP in the 44 battles it led.

## 5. Open, not in N

### 5.1 Scope question for the lead: switch splits

- Measured, `pg-trace/win2/crystal/post_game/seed-{7,8,9}/win.jsonl`: in 19 of 43 Crystal battles a partner came in and the trainee earned 0.75 instead of 1.5.
- At the start of all 19 the trainee was out first, 5 or more levels over the foe and over half its HP. So the switch came later in the battle.
- Which check sent the partner in, the zero-score switch (`gen2/policy/battle.py:230-234`) or `trainee_switch` (`:775-821`), is not traced.
- N keeps both. Arm 1's trace records which check fires, so the lead can rule with that count. Once Gold's trainee leads every battle, Gold can split too.

### 5.2 No share in Crystal and Silver

- Fixtures, measured, `data/ladder/{gold,silver,crystal}/post_game/start.state`, counted in the bag, the item PC, the party, all 14 boxes and the Day Care: Gold's share sits on a party member. Silver and Crystal have no share and no trade item anywhere.
- Live saves, measured by a read-only scan of the newest Crystal and Silver saves for the first version of this note: the same, no share and no trade item in any of those places.
- In both live saves the share left in a trade (the share trace, sent to the lead on 2026-12-05). Bundle O closes that class.
- A done story step is not proof the exchange ran, and the share is not missing for good. The radio lottery can award one. That is the open route. The bot has no lottery goal today. Not in N or O.

### 5.3 The heal line

`HEAL_LINE = 0.6` (`gen2/ledger.py:25`) is a safety line for the whole party and gets its own measured look later. It is the open lever for Crystal's trip count: 1 heal per 2.3 to 3.6 training battles, 10 of 12 at this line (section 4).

### 5.4 Silver Cave Outside

It pays more per win than Room 1, 989 against 862 full pay in Gold and Silver, nominal. Its frames per win are unmeasured.

### 5.5 Gen I

1. Cerulean Cave: not built. Both Gen I training map lists leave the cave out (`policies/collection.py:618` and `:629`). The filter came with the first public source (3bd87970), and its reason is unknown.
2. Battles that pay no one. Measured, `pg-trace/win/yellow-deep/post_game/seed-7/win.jsonl`: 12 of 43 training battles paid no one.
   - The foe ended each with an escape move. Such moves fill 6 of the 9 grass slots of map 18 (cartridge data).
   - They cost 13,485 frames, 15 percent of training frames (measured, same file).
   - The partner took 49 percent of the pay on that seed, with the trainee at a fifth of its HP and not healed (measured, same file). That is by design. A trainee within two foe hits of fainting is not productive, so a partner with a far better matchup comes in and carries the battle (`policies/battle.py:642-646`).

### 5.6 Crystal leaves the Silver Cave late

Measured, `pg-trace/trip/crystal/post_game/seed-{7,8,9}/trip.jsonl`: in all three runs the walk moved to Union Cave late in the window, from frame 93,031, 104,457 and 94,525. Those are the 15 Union Cave battles of section 4. Traced before arm 3: the move is the walk out after the TM errand. Closed, not in N. The 432,000-frame runs report stand-downs and maps per arm (3.2).

### 5.7 Where eggs get walked

Hatching on the training walk is slow by nature: about 35,000 frames per cycle, most of them in battle (2.2 step 4). Where eggs get walked is open, not in N. N only bounds how long a fetch waits on a carried egg.

### 5.10 Room 2

Measured in arm 3 (3.5), then dropped from N.

- A Room 2 win pays about 1.16x to 1.19x a Room 1 win in Gold, at the same frames per battle.
- Each heal walk back to Room 2 crosses Room 1 and fights there again.
- Crystal's Room 1 battles run 3,000 frames or more and wear the trainee, so the walk heals before it reaches Room 2.
- Why Crystal's battles run that long is worth a cause of its own.

### 5.8 The Marathon runs with no trainee

Measured, `arm-n/arm2-silver-trace/arm/silver/post_game/seed-{7,8,9}/arm.jsonl` and the arm 2 runs of 3.5:

- On all three Silver seeds the Marathon goal takes over after the TM errand, at frame 73,868, 73,061 and 61,547. It runs with no trainee until 191,114, 173,902 and 148,482. On silver/7 that is 47 battles and no trainee experience.
- Training waits for it, and so does the egg. The egg is on the trainee 16,396, 22,208 and 15,088 frames after the Marathon ends, the PC fetch.
- Fetching the egg ahead of the TM errand was weighed and not built. It is worth at most half the errand's experience, about 6 percent of one project.

Open, not in N.

### 5.9 A trainee under the line with no share switches out of every battle

Measured, same files:

- After a Silver project ends, the next trainee is under the Room 1 line and no share exists (5.2). It leads, as 2.3 keeps, and the losing branch of `trainee_switch` sends a partner in. So every battle splits: 23 of 23, 21 of 21 and 32 of 32 in arm 2, and 5 of 5 and 4 of 4 on base once its project ends.
- In the 78 Silver splits of arm 2 that branch fired every time, 76 times with the trainee under the line and 2 times over it at half its HP or less.

Open, not in N.

### 5.11 Review items left for later

From the third outside review of N. Each is open, not in N.

1. The TM and key item pockets follow other capacity rules than `ledger.pocket` uses. Main has this too.
2. Two lookalikes of one family at the same level cap can share a training key.
3. A trainee that can hit stays in against a trapping foe when every fit partner is immune.
4. A spare entry split over two bag entries is put away by the last entry's count, while Core deposits from the first entry. Main has this too. A full stack gives one copy, which any entry has.

## 6. Cartridge facts

Checked against the pokecrystal and pokegold disassemblies, `engine/battle/core.asm`. Gold and Silver match Crystal here except one check: Crystal tests `wInBattleTowerBattle` first and gives no experience in the Battle Tower. Training never runs there.

1. With any party member that has HP holding the share, the foe's base stats and base experience are halved first (the any-holder check in the win handler).
2. `GiveExperiencePoints` then runs twice. The participant pass divides the halved base by the participant count (`.EvenlyDivideExpAmongParticipants`). The holder pass divides it by the holder count.
3. Each pass pays base times foe level over 7, then 1.5x for a traded Pokémon, 1.5x in a trainer battle and 1.5x for the egg holder, multiplied (`BoostExp` for each).

What a trainee earns from one wild battle, as a share of full pay. These are nominal. The game divides with integers before the level multiply and again at each boost, so real pay runs a little under: one example is 880 for a lone participant against 874 (two halves of 437) for the same battle with the share.

| Trainee | Pay |
|---|---|
| leads alone, holds the share | 1.0 (0.5 + 0.5) |
| holds the share, a partner leads | 0.5 |
| leads alone, holds the egg, no share held in the party | 1.5 |
| leads alone, holds the egg, a partner holds the share | 0.75 |
| holds the egg, a partner leads | 0 |
| traded, leads alone, holds nothing, no share held | 1.5 |
| traded, leads alone, holds the egg, no share held | 2.25 |

The measured medians sit on or just under these (section 1). So above the line the share goes to the bag when the egg comes.
