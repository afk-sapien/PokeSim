# Finished adventures

Status: ruled 2026-11-29. Accepted: a to d, f with the live purse at 14, teach first with a TM before an HM, and the Gen I Day Care slot priced by measured steps. Gen II and section 3.3 stay out. e is ruled: a finished adventure gets new goals and never pauses (option 4). The order is section 6, and steps 1 and 2 are in. Code read on main at `3476585c`. Measured on the 2026-11-29 store copies of the eight adventures that write `progress_events` and on the six deep speed fixtures (earlier copies of six of them).

The class: in Gen I postgame the planner picks the same filler project, the League rematch, hundreds of times with nothing to show for it, while trainees that could still earn a level 100 credit never get picked. This note answers points a to f, then sets out the first change (teach first, then a Day Care slot), what stays out, two later items and the open cases.

The longest run, 1,362 picks on red 081d1d (1,313 in its fixture), is history from older code. Main does not loop from that checkpoint. A full PC ended every League win in that run, so no catch could be stored. By the timing, #621, which lets a full PC release again, ended it: the first release came about 70 minutes after the 0.7.3 release commit that carried it, and the PC has not been full since. The loops main still has are on the two patched Red adventures, d8571b and 97d34c, which step 2's test replays from their captured draws.

## 1. What each method yields

Rows per game hour of the method's own time. A goal row ends its goal, which began at the previous goal row. The count starts once both goal rows and level rows with an identity are written, so time before the shadow writers is left out.

- **net**: every row with `net=1`.
- **strict**: net rows other than `league` and `checkpoint`. These are dex, improve, badge, event and area rows.
- **level**: a `level` row that beats that copy's best level so far.

| Adventure | Method | Game h | net/h | strict/h | level/h |
|---|---|---|---|---|---|
| red 081d1d | train | 10,310.9 | 0.39 | 0.39 | 8.19 |
| | rematch | 1,639.9 | 0.56 | 0.04 | 1.08 |
| | marathon | 710.2 | 29.00 | 0.10 | 3.63 |
| | evolve | 60.4 | 8.83 | 8.83 | 2.14 |
| red d8571b, patched cartridge | rematch | 2,618.6 | 0.85 | 0.01 | 0.76 |
| | marathon | 2,211.8 * | 3.87 | 0.01 | 0.07 |
| | train | 2,046.0 | 0.06 | 0.06 | 7.23 |
| | evolve | 294.6 | 6.04 | 6.04 | 0.54 |
| red 97d34c, patched cartridge | train | 4,575.8 | 0.05 | 0.05 | 12.42 |
| | rematch | 3,105.5 | 0.74 | 0.14 | 2.00 |
| | fossil | 1,927.5 * | 0.00 | 0.00 | 0.04 |
| | legendary | 706.2 | 0.02 | 0.02 | 0.80 |
| | evolve | 265.1 | 13.55 | 13.55 | 0.57 |
| blue c16867 | train | 1,243.1 | 0.41 | 0.41 | 9.44 |
| | marathon | 79.3 | 28.17 | 0.05 | 4.43 |
| | rematch | 55.7 | 0.92 | 0.32 | 1.89 |
| yellow 7e9d00 | train | 1,109.2 | 0.36 | 0.36 | 8.41 |
| | rematch | 176.5 | 0.50 | 0.30 | 2.18 |
| | legendary | 111.0 | 0.09 | 0.09 | 0.49 |
| gold b8d82f | train | 1,353.3 | 0.57 | 0.53 | 2.91 |
| | marathon | 84.5 | 16.61 | 0.08 | 0.27 |
| silver 3e5c53 | train | 1,399.8 | 0.77 | 0.73 | 3.83 |
| | marathon | 91.5 | 18.66 | 0.05 | 0.03 |
| crystal dc4e48 | train | 1,383.1 | 0.70 | 0.68 | 4.24 |
| | marathon | 94.1 | 17.95 | 0.07 | 0.00 |

\* Includes a stretch with almost no rows (section 7). Method hours sum the time between goal rows, so such a stretch counts as one long pick.

What the table shows:

1. Training earns 7 to 12 new best levels per game hour in every Gen I adventure. The rematch earns 0.76 to 2.18.
2. The rematch's net rows are almost all `league` rows. Its strict yield is 0.01 to 0.32 per hour.
3. The marathon's 16 to 30 net rows per hour are almost all `checkpoint` rows. Its strict yield is 0.01 to 0.10. d8571b's 3.87 includes a writer gap.
4. On d8571b the rematch took more game hours than training, at about a tenth of training's level yield.

## 2. Points a to f

### a. A filler job is worth what it yields

Agreed. Today a rematch at the money cap sits in `Tier.FILLER` with `values.SMALL`, 0.05, over `EXPECTED_FRAMES['rematch']`, 100,000 frames (`pokesim/policies/collection.py:186-188`, `pokesim/planning/values.py:16-31`). That value is a constant. It ignores who gains anything.

Proposed value: the experience the League pays to party members below 100 that enter battle, valued as `values.level_step` values a training step for those copies. With no such member the value is 0 and the rematch is not offered. Below the cap the rematch keeps `Tier.UPKEEP` and its one unit, since it funds something.

The data agrees that the rematch does pay some members. It earns 0.76 to 2.18 new best levels per hour in every Gen I store. Training the same copies earns 7 to 12. So once the value counts real experience, training outranks the rematch on its own numbers.

### b. Equal filler must not starve

The fix: the yield value from a, plus a cooldown after a no-yield run.

Rule: when a filler pick of one project key ends and no progress row was written during it, that key sits out for one marathon `INTERVAL`, 1,296,000 frames or 6 game hours (`pokesim/policies/marathon.py:15`). Progress is defined as in f.

Why this rule:

1. A yield value alone is still an estimate. The measured class is an estimate (`SMALL`) that delivered 0.01 strict rows per hour on d8571b. Only a rule keyed to what actually happened catches an estimate that is wrong.
2. The marathon already uses this cooldown, so the arbiter gains no new kind of machinery.
3. A share would spend a fixed fraction on every kind, including kinds that yield nothing. Its fractions would be hand-kept numbers.
4. The top rate winning every draw is correct while it keeps yielding. The cooldown touches only a winner that has stopped yielding.

When every filler is cooling down, the adventure has nothing left to do. That is case e, ruled as option 4: the adventure gets new goals and never pauses. Until those goals exist, the planner picks as it does today (section 2.e, "Until the new goals").

The draw cools the key itself. A project's goal row is written as the next decision notes the new project, so the count reads it only after the next draw. Left at that, a dry key could win the draw that follows it, and fully dry draws then tripped the limit within 60 game hours. So when a draw starts a project it notes the newest progress row and the purse (`Repeats.began`). The next draw asks the f function whether any row since then, or the purse, is progress, and cools the key that just ended when nothing is (`Repeats.ended`). The goal row and the count stay where they were.

### c. party_first blocks must expire

`party_first` (`pokesim/policies/collection.py:222-236`) drops every boxed trainee whose tier is the same as or lower than a party trainee's. It does this whether or not the party trainee ever wins a draw. A party trainee that keeps losing to the rematch therefore keeps every boxed trainee out.

Proposed rule: a party trainee blocks only while it is making progress. Once 14 or more picks of any project have passed since its last new best level (the f limit), it stops counting as a blocker and the boxed trainees come back. Points b, c and f then share one definition of progress and one count.

This comes from reading the code. The stores do not record which options `party_first` removed, so the block is not measured.

### d. Short families with no train project

**The PP filter is a hole as it stands.** `can_train` (`pokesim/policies/collection.py:156-162`, applied at `:1504`) sums base PP over moves with power and requires `TRAINING_PP = 20` (`:59-61`). It came from #203: a Red Chansey whose only attacking move was Double Slap (10 PP) trained for 600,000 frames and walked to the Pokémon Center a hundred times. The filter is right that such a copy cannot battle-train. But nothing else ever lifts it, so the credit can never be reached.

On both patched Red adventures, the filter alone blocks all four missing credits:

| Adventure | Copy, all boxed | Attacking moves (power/PP) | Base PP | Battle to 100 (planner) |
|---|---|---|---|---|
| d8571b | DITTO | none (Transform) | 0 | 23.1 game h |
| d8571b | EXEGGUTOR | Solar Beam 120/10 | 10 | 26.8 game h |
| d8571b | CLEFABLE | Double Slap 15/10 | 10 | 18.0 game h |
| 97d34c | CLEFABLE | Double Slap 15/10 | 10 | 18.0 game h |
| 97d34c | CHANSEY | Double Slap 15/10 | 10 | 17.3 game h |
| 97d34c | LAPRAS | Body Slam 85/15 | 15 | 28.3 game h |
| 97d34c | DITTO | none (Transform) | 0 | 23.1 game h |

- d8571b also holds two EXEGGCUTE copies that the filter blocks. EXEGGUTOR's level 100 credit covers EXEGGCUTE as well, so they need no work of their own.
- Neither bag holds an Exp. All, a Rare Candy or any TM. d8571b holds HM01 to HM05 and 97d34c holds HM01 to HM04.

The filter should stay as the gate for battle training. It should then hand the copy on to teaching, or to the Day Care when no machine helps (section 3).

**"A stronger reachable copy" is correct.** The skip at `:1494` drops a copy only when a stronger copy of the same species is reachable, and that stronger copy is the one offered. In these two adventures the weaker CLEFABLE and EXEGGCUTE were skipped, but their stronger copies were blocked by PP too, so the skip cost no credit by itself.

It does become a hole if the stronger copy fails a filter that the weaker copy passes. The fix belongs in the first change: count only copies the planner would actually train (after teaching) in `reachable_best`.

### e. A truly finished adventure

Situation: 151 owned, every credit earned, hunts spent.

What the planner does today, read from `pokesim/policies/collection.py:1526-1540` and `:186-196`:

1. The candidates left are all filler: the rematch at the cap, the marathon once each 6 game hours (`Tier.RACE`), explore and trainer, and training for families that already hold their credit.
2. Every one of them is worth `SMALL`. The score is value over frames, so the cheapest one wins every draw.
3. In the stores the winner is the rematch, with a marathon cutting in about every 17.7 picks. Red 081d1d spent 857 game hours like this (f).

None of the eight stores is measured as finished. That stretch is the closest measured shape.

The options. The owner ruled option 4: a finished adventure gets new goals and never pauses. Options 2, 3 and 5 are not taken.

| Option | What it does | Cost |
|---|---|---|
| 1. Today | League and marathon laps forever | One worker of the six, plus rows and screenshots that keep growing, for no progress |
| 2. Pause when finished (not taken) | The planner reports "finished" and stops picking projects. The worker stays loaded and unpaused, waits at an overworld safe point and keeps answering trades. A peer request or an owner action wakes it | The finished test, plus an idle wait and a wake path in the worker. Frees the emulation time but not the worker slot |
| 3. Walk only | Keep running on cheap walking, which feeds the Champion shop's Rare Candies and the Day Care | Still one worker. Yields nothing once every copy is at 100 |
| 4. New goals (ruled) | Perfect copies (`values.PERFECT` exists) or shinies | No end by design. It changes what "finished" means, and the owner chose it |
| 5. Hand the worker over | As 2, and the worker pool gives the slot to another adventure | As 2, plus a change to the worker pool |

This note leaned towards 2, because it is the only option that both stops the waste and keeps the save as it is. The owner chose 4, and the reasons below for keeping trades open stay as the record. An adventure that never pauses keeps answering trades.

**Why option 2 had to keep answering trades.** Today a paused adventure cannot trade:

1. The pair service refuses while either side is paused (`pokesim/trade/service.py:184`).
2. Preparing a trade raises "Resume autonomous play before preparing a trade" while the emulator is paused or under manual control (`pokesim/runtime/preparation.py:101-102`, `pokesim/gen2/preparation.py:97`). The coordinator reports it as a paused adventure (`pokesim/app/coordinator.py:487-488`).

A finished adventure is often the one that holds what the others need. A plain pause would therefore cost every peer trade that needs one of its Pokémon, for as long as it stays paused.

So "finished" in option 2 must not set the paused flag. The worker stops picking projects and holds at an overworld safe point, where `prepare` already succeeds. A peer's request reaches the planner through `Collection.set_demand` (`pokesim/policies/collection.py:617`). It wakes the planner, because a peer's demand can lift a hunt or a catch above `SMALL` again. The adventure then plays until the finished test holds once more.

The cost is that the worker process and its memory stay held, so option 2 frees emulation time but not the slot. Option 5 would free the slot as well, but only if the worker pool can load the adventure again on a peer request. That is the larger change.

**Until the new goals.** The behaviour stays defined, and the worker never stops:

1. **The finished test**, which lands in step 2 (section 6): 151 owned, every level 100 credit held, no hunt or train option worth more than `SMALL`, and nothing a peer asks for (`Collection.demand()` empty).
2. When every filler is cooling down (b), the planner picks as it does today. When the draw offers nothing at all, as with nobody left to train and so no League lap, the hunts for better copies are judged on their own with a normal hunt's budget. When none of those is above `PASS_FLOOR`, the one with the best chance runs (`Collection.last_resort`). When no hunt is left at all, the Kanto Marathon comes before its turn. A hunt or an early marathon whose last run was dry sits out the cooldown, and an empty draw is asked again when the first cooldown ends.
3. When the finished test holds, the f check reports "finished" for that adventure, and the picks its draws start never count towards a trip, also after the state ends.
4. Nothing stops the worker yet.

### f. The check that catches the class

**The count:** the number of picks of one project key since the last progress row. Picks of other keys in between do not reset it.

**Progress:** any of these.

1. A net row other than `league` and `checkpoint`.
2. A new best level for any copy.
3. A purse rise while the purse is below the cap. The stores do not record the purse (`statistics_history` has no money key), but the live check can read it.

This definition lives in one function. The f check calls it from step 1, and the cooldown (b) and the `party_first` expiry (c) call the same function from step 2, so the three cannot drift apart.

Most picks of one key between progress rows:

| Adventure | Store copy | Fixture | Key, span |
|---|---|---|---|
| red 081d1d | 1,362 | 1,313 | rematch, 857 game h (fixture 827) |
| red d8571b | 637 | | rematch, 223 game h |
| red 97d34c | 63 | | rematch, 20 game h |
| blue c16867 | 25 | 5 | rematch, 8.1 game h |
| yellow 7e9d00 | 7 | 7 | rematch, 5.7 game h |
| silver 3e5c53 | 7 | 7 | train, 43 game h |
| gold b8d82f | 2 | 1 | train |
| crystal dc4e48 | 2 | 1 | train |

081d1d's 1,362 and 1,313 come from older code that let a full PC block every catch (see the summary). Main does not loop from that checkpoint.

**Proposed limit: 14.** The healthy worst is 7, so 14 is twice that.

- 7 is the worst both for a rematch (Yellow) and for a different method (Silver training). Gen II's training key is a single coarse `train`, so its 7 is generous.
- The class shows on the unpatched Red adventure too, so it is not caused by the patched cartridges.
- Gen II does not show the shape, so it stays out.
- Blue's 25 cannot be judged from the stores. A rematch below the cap earns money and is healthy, and the stores cannot tell it apart from a rematch at the cap. The purse rule settles that live.
- If you rule against reading the purse, the measured fallback is twice Blue's 25, so 50. That still catches 63, 637 and 1,362.

**Why not "N picks running".** Consecutive runs of one key stop at 16 to 21 picks over 5 to 6 game hours, because the marathon cuts in every 6 game hours. Any interleaved errand resets a consecutive count. The count above keeps going through interruptions, so changing the marathon interval cannot blind it.

**Why counting `league` and `checkpoint` hides the class.** With those rows counted as progress, the longest run in every store is 1 to 4 picks. Every League lap writes a `league` row.

**Why `task_repeat` at 168 did not trip on 26 laps.** Each existing check reads a lap as either activity or progress.

1. `task_repeat` (`pokesim/invariants.py:7`, Gen I limit 168 at `:46`) counts menu tasks started outside battle per 60 game minutes. A lap's median pick is 0.33 to 0.66 game hours and starts only a few menu tasks. Battles do not count.
2. `goal_flap` counts stand-downs, Gen I limit 4. A League win ends the rematch as done, not stood down.
3. The ledger (`pokesim/runtime/ledger.py:39-40`) counts a new best in League wins as progress, because `Supervisor.progressed` (`pokesim/runtime/supervision.py:333`) includes wins. Every lap therefore resets its 120-minute quiet clock.

## 3. The first change: a trainee that cannot fight

Today's teach paths are party only:

- `hm_upgrade` (`pokesim/policies/move_development.py:34`) fills only an empty slot, with HM03 or HM04 (`pokesim/policies/strategic.py:66`). Every blocked copy has four moves, so it never fires.
- `best_replacement` (`pokesim/battle_power.py:86`) picks a slot by `moveset_score` and ignores PP.
- The Champion counter TMs (`pokesim/tm_shop.py:10-15`, `pokesim/investment.py:117-128`) are planned for the party only.

### 3.1 Teach first

1. **Who.** A copy in the party or a box whose family lacks a level 100 credit, that passes every train filter except `can_train`.
2. **Which move it replaces.** The non-attacking move whose loss lowers `moveset_score` least. Never an attacking move. For example, replacing Double Slap with Strength leaves 15 PP, still under 20. HM moves stay protected, as in `best_replacement`.
3. **Which machine.** Only machines that lift the copy's attacking base PP to 20 or more in one teach qualify. Among those, a Champion counter TM the purse covers comes first, the best `moveset_score` first. An owned HM is used only when no counter TM qualifies.
4. **Why TM before HM.** A Gen I HM can never be forgotten (`engine/pokemon/learn_move.asm`, `HMCantDeleteText`), and the Day Care refuses a copy that knows one (`scripts/Daycare.asm`, `CantAcceptMonWithHMText`). The collection keeps these copies, so an HM locks a slot and shuts out the Day Care forever. The TM costs 20,000 frames more (0.09 game hours), against 17 to 28 game hours of training.
5. **When the purse cannot cover a counter TM that qualifies, and an HM qualifies too.** The copy waits for the purse. It does not take the HM.
   - The HM cannot be undone and bars the Day Care for that copy forever. Waiting costs only time.
   - Below the cap the rematch keeps `Tier.UPKEEP` (a), so the purse refills by itself.
   - A League win pays ₽29,799 (`LEAGUE_PRIZE`, `pokesim/tm_shop.py:22`, measured on 30 wins). The dearest counter TM with the shop's reserve is ₽50,000 plus ₽20,000 (`RESERVE`, `tm_shop.py:16`), so even an empty purse reaches it in 3 wins. At the median lap pick of 0.33 to 0.66 game hours (f), that is about 1 to 2 game hours.
   - The TM shop already waits for a better TM the purse will reach within one win (`SAVE_WINS`, `tm_shop.py:23-25`), so waiting is not a new kind of rule.
6. **What the blocked copies get:**
   - CLEFABLE and CHANSEY: 16 learnable machines qualify. Each adds 10 to 25 PP to the 10 they have.
   - LAPRAS: 14 new machines qualify on top of Body Slam's 15.
   - EXEGGUTOR: 6 new machines qualify on top of Solar Beam's 10.
   - These counts use the adventure's own cartridge compatibility.
   - DITTO: no machine, so it goes to the Day Care.

Costs from the planner's own estimates:

| Way | Frames before training | Then | Notes |
|---|---|---|---|
| Owned HM | 1,250 (`TEACH_FRAMES`, `strategic.py:64`) | battle, 17.3 to 28.3 game h | Permanent, bars the Day Care |
| Counter TM | 21,250 (`TM_TRIP_FRAMES` 20,000 plus the teach) | battle, the same | ₽10,000, 25,000 or 50,000 |
| Day Care | Two errands, plus a PC trip of about 10,000 frames for a boxed copy (`collection.py:227`) | 542 to 932 game h of walking | No battle frames |
| Rare Candy | Champion shop, 5 per 1,000,000 walking steps, party only | 8,700 to 14,500 game h | Out of scope |
| Switch-in | At least twice the battle frames | | Out of scope |

With teaching plus the Day Care, d8571b finishes its four credits in 804 game hours and 97d34c in 724. DITTO in the Day Care sets the pace in both. With the Day Care alone, one copy after another, they would take 2,363 and 2,716 game hours.

### 3.2 The Day Care as a standing slot

**Rule:** in postgame the slot is never empty while any held copy is below 100 and can go in.

A copy can go in when all of these hold:

1. It knows no HM.
2. It has no level evolution left.
3. It is not a member of the League team and not a copy the battle policy fields. Moves learned inside overwrite from slot 1 (see the facts below), so a fielded copy would come back with a moveset the battle policy did not choose.

Which copy goes in first:

1. A trainee no machine lifts, such as DITTO.
2. Then the slowest to train by battle, by the planner's battle frames to 100.
3. A copy whose family lacks its credit goes before one whose family has it. This follows from a: a credit is worth `LEVEL_100` and a credited family's training is worth only `SMALL`.

The copy is withdrawn when its experience reaches the level 100 amount, and the next copy goes in. The walking happens anyway, so the slot costs only the two errands.

**How the bot knows when to withdraw.** The game counts the steps itself: it adds 1 experience to the Day Care Pokémon per step (`IncrementDayCareMonExp`, below). The bot reads that experience from RAM and compares it with the level 100 amount for the species' growth rate. It keeps no tally of its own.

**Across a reload or rewind.** The experience lives in the game's own RAM and save, so a reload or rewind brings back the experience that belongs to that state. With no tally outside the game, nothing can drift. The measured steps per game hour only order the queue and estimate its time. They never decide a withdrawal.

Gen I Day Care facts, read from pret/pokered:

| Fact | Source | What it means for a collection copy |
|---|---|---|
| One slot | `wDayCareInUse`, `scripts/Daycare.asm` | One copy at a time, so the priority order decides |
| 1 experience per step while the party is not empty | `IncrementDayCareMonExp`, `engine/overworld/daycare_exp.asm`, called from the step routine in `engine/events/poison.asm` | Growth follows walking. Measured: 1,241.8 and 1,380.6 steps per game hour on the two patched adventures, so 542 to 932 game hours to 100. The planner's 16 frames per tile would say 55 to 91, because walking is only 9 to 10% of frames. The slot must be priced by measured steps |
| The level is computed on withdrawal and capped at 100 | `CalcLevelFromExperience`, `MAX_LEVEL`, `scripts/Daycare.asm` | Nothing is wasted past 100. A late withdrawal costs nothing |
| Moves learned there overwrite from slot 1 | `WriteMonMoves` with `wLearningMovesFromDayCare`, `engine/pokemon/evos_moves.asm` | Every learnset move between deposit and withdrawal goes into an empty slot first, then pushes the others up and deletes move 1. A taught TM can be lost, so teach after withdrawal, not before. The copy does not fight while inside, so it needs no PP |
| No evolution inside | `EvolutionAfterBattle`, "only called after battle", `engine/pokemon/evos_moves.asm` | A copy withdrawn at 100 can never evolve by level. So the slot takes only copies with no level evolution left |
| Fee of ₽100 × (levels grown + 1), needs a party below 6 | `wDayCarePerLevelCost`, `scripts/Daycare.asm` | At most ₽10,000. The withdraw errand needs a free party slot |
| A copy that knows an HM is refused | `KnowsHMMove`, `CantAcceptMonWithHMText`, `scripts/Daycare.asm` | Together with HM permanence, this is why 3.1 prefers a TM |

Gen I has no Day Care code today. pokecore's `DayCare` shortcut and `read_daycare` are Gen II only (`packages/pokecore/src/pokecore/shortcuts/actions.py:1844`, `packages/pokecore/src/pokecore/gen2/state.py:203`). So step 4 also adds a Gen I Day Care reader and shortcut to pokecore.

**Gen II stays out.** Gen II has two slots, both gain experience, and a compatible pair breeds. PokeSim's Gen II Day Care serves breeding, through the passive `collection_hatch` (`pokesim/gen2/collection.py:712`) and `pokesim/gen2/breeding.py`. A trainee in one slot would take the breeding partner's place, and f shows no repeat class in Gen II.

### 3.3 Not in scope

- **Switch-in training.** Gen I splits experience between the copies that fought, so a switch-in costs at least twice the battle frames, and the battle code would need a switch on turn one.
- **Rare Candies.** The Champion shop sells 5 per 1,000,000 walking steps, for the party only. That is 8,700 to 14,500 game hours for one copy.
- **Exp. All.** Neither adventure holds one. It divides a battle's experience across the party rather than adding any.
- **Transform.** The battle code reads Transform only on the foe's side (`pokesim/policies/battle.py:53`). DITTO using it would need new battle-side code, and the Day Care already covers DITTO with no battle frames.

## 4. Later items, not in the first change

1. **Game Corner prizes.**
   - Gen I offers a prize project only for PORYGON, and only while it is unowned (`pokesim/policies/collection.py:1533`, `pokesim/policies/kinds.py:444`, `PORYGON_COINS` at `collection.py:302`).
   - The two prize lists hold six species: ABRA, CLEFAIRY and NIDORINA, then DRATINI, SCYTHER and PORYGON. Both patched cartridges keep both lists unchanged (read from the cartridge bytes).
   - So five species never get a prize project, neither for a new entry nor for a better copy.
   - Size: the prize kind takes any species on the cartridge's two lists, priced in coins from the cartridge, with one test per list. About 2 hours of agent work plus a suite run.
2. **A pre-evolution hunt's value ignores the evolved form.**
   - A DV hunt is valued by the hunted species' own DV tail only (`collection.hunt_chance`, `values.passing_catch`).
   - A pre-evolution catch that would become the best copy of its evolved form is also worth that form's drop, and the value leaves this out.
   - Size: take the best tail over the species' level family, with one test. About 1 hour of agent work plus a suite run.

## 5. Gen II

Gen II stays out of every change above:

- f's worst there is 7 picks (Silver training) and 2 elsewhere.
- Gen II training yields 0.53 to 0.73 strict rows per hour.
- Its Day Care serves breeding.

Gen II comes back in only if a Gen II store shows the same shape.

## 6. Order

The check comes first, then the planner, then the trainees. One PR each:

1. **The f check, report-only.** It runs in the nightly soak and in the invariants report, and fails nothing yet. Its test fails today on the red 081d1d fixture (1,313 picks) and passes on the Yellow and Silver fixtures (7 each). It writes the definition of progress from f as one function. About 3 agent hours.
2. **a, b and c together**, since they share that definition and the count. The cooldown and the `party_first` expiry call the step 1 function. This step adds the finished test (2.e), and the f check turns enforcing at 14 in the same PR. About 6 agent hours, plus up to 2 hours of gate runs if a rung moves. Its failing test replays the first draws of d8571b and 97d34c, since main no longer loops from the 081d1d checkpoint (`tests/test_filler_yield.py`).
3. **Teaching** for party and boxed copies (3.1), plus the `reachable_best` fix from d. About 5 agent hours.
4. **The Gen I Day Care slot** (3.2), with the Gen I reader and shortcut in pokecore. About 6 agent hours.
5. **The finished state** (e): new goals for a finished adventure, which never pauses (option 4, ruled). Its size waits on which goals come first.

Every code PR also runs the full local suite (5 to 6 minutes) and preflight (about 28 minutes).

## 7. Cases, recorded, no work now

- **d8571b, writer gap.** One stretch of 1,954 game hours from about 2,644, over 38.3 wall hours, with only 11 checkpoint and 5 goal rows. It inflates d8571b's marathon hours.
- **97d34c, writer gap.** One stretch of 1,782 game hours from about 5,101, over 42.2 wall hours. It inflates 97d34c's fossil and fish hours. Neither gap is explained, and both are left out of f.
- **`legendary:74:162`** stood down 4 times at Seafoam B3F.
- **`route:league_lance:113`** has no route in Agatha's Room.
