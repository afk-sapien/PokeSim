# Readiness after any trainer loss

Status: proposal, measured, not built. The counterfactual fails ruling 5 (section 5), so this note asks for no build. Every `file:line` is on main at 2878e006.

A loss to a boss raises the loss bar: the team trains before the next try. A loss to any other trainer raises nothing, so the run walks straight back in. This note proposes one rule on the loss bar that already exists, then measures it. It adds no area wall rule and no wall table.

## 1. What the data shows

Read only. The hosted counts are from all hosted stores up to 2026-12-04. The rung numbers in sections 1 to 3 are 23 seeds each (7 to 29) on main at bb578a83, before bundle H, from the gate's rungs and two hosted saves played as rungs.

1. **Hosted play has no wall here.** 7 hosted adventures reached Pokémon Tower and all 7 entered 7F with 0 Tower blackouts. 3 hosted Gen II adventures passed the Azalea rival with 0 blackouts there. The two hosted Gen I saves we can replay reach 6F with 4 to 6 members that can hurt a Ghost/Poison foe.
2. **The rungs have a bad team.** red/badges_4 and yellow/badges_4 reach 6F with 1 to 3 members that can hurt a Ghost/Poison foe. Our own code made that team once. It is the best test we have of recovery from a bad team, so the rungs stay as they are.
3. **The gap is the walk back.** A Channeler is no boss (`planning/losses.py:28-38`), so a Tower loss notes nothing (`planning/league.py:239`). After the first Tower loss, 17 of 20 Red runs and 18 of 19 Yellow runs came back to the same floor, after a median of 17,875 and 17,310 frames. The bar had changed in 0 of them. The goals in between were the story goal itself, a look around, a heal and a party upgrade, never training.
4. **The Gen II rival is the same class.** Bundle H notes the Azalea rival at the first loss, but the bar did not keep the run out of the next try (section 4).

## 2. The rule

The loss bar (`planning/readiness.py:114-120`, rule 2, REGROWTH) applies to a loss to any trainer, in both games. It reads the battle from the last-battle record: the snapshot in Gen I, which keeps the battle mode until the last member faints (`policies/strategic.py:553-554`), and `LastBattle` in Gen II (`gen2/policy/__init__.py:305-307`). Boss rooms keep today's rule, a note at the first loss (`planning/league.py:237-238`).

1. **Trigger: the second loss at the same place.** A trainer loss outside a boss room counts one against its map. The bar is noted at the second count, for the rival too. Wild losses count nothing. Section 5 measures the first-loss trigger beside it.
2. **The goal.** The bar goes on the goal under way, as a rival loss does today (`planning/league.py:239-240`). A story goal then trains through `league.training` (`planning/league.py:194-199`).
3. **What the bar reads.** Section 3.
4. **Where it trains.** Section 4.

Out of scope, as agreed: rule 6, single-type walls and wild walls.

### 2.1 Why the second loss

After a first loss at one place, the next try often wins by chance:

| Start | Place | Next try after loss 1 | Next try after loss 2 |
|---|---|---|---|
| red/badges_4 | Tower floors | 11 won, 5 lost, 7 no try | 1 won, 4 lost, 1 no try |
| yellow/badges_4 | Tower floors | 8 won, 9 lost, 4 no try | 5 won, 0 lost, 5 no try |
| gold/badges_2 | Azalea rival | 1 won, 21 lost | 5 won, 16 lost |
| crystal/badges_2 | Azalea rival | 5 won, 18 lost | 9 won, 9 lost |
| hosted Gold save | Azalea rival | 9 won, 8 lost | 2 won, 6 lost |

Hosted Gold won 6 of 23 rival fights at the first try and passed in all 23 seeds. A first-loss trigger trains every one of the 17 that lost once, and 9 of those win the next try anyway.

## 3. What the bar reads: the members that can hurt the foe

The bar compares one level with the team's best fighter (`planning/readiness.py:102-111`). That works for a level loss and fails for a type loss. The counts below are the Tower losses of the off arm in section 5, 23 seeds per rung, read at our last member's knockout.

1. **Azalea is a level loss.** The lead can hurt the foe that took the knockouts. On the rungs the lead is 4 to 6 levels over that foe and the bench 8 to 14 under. The lead's gap decides the fight: hosted Gold won 6 of 23 tries at a gap of 4 to 7 and 17 of 36 at 8 to 11, hosted Crystal 0 of 22 at 0 to 3.
2. **Red's Tower is a type loss.** In all 52 Tower losses on red/badges_4, the best fighter could not hurt the foe that was out. It stood a median 13 levels over that foe. A bar on the best fighter reads at or under that fighter's level, as Yellow's does below, so it calls the team ready at once.
3. **Yellow's Tower is neither.** In all 58 Tower losses on yellow/badges_4, the best fighter could hurt the foe that was out, a median 11 levels over it. The best fighter started those fights at a median 32.5 percent of its HP (Red: 100). Its bar read 34 to 36, never over the best fighter's level, so the team read ready at every try and no level bar reaches this loss.

So the bar counts only the members able to hurt one foe: the foe out when the last member fainted, from the last-battle record. A member counts when one damaging move's type factor against that foe is above 0. Gen I's fixed-damage moves, Seismic Toss and Night Shade, always count. No table.

| Case | Best fighter | Bar with the hurter count, measured |
|---|---|---|
| Tower, red/badges_4 | Lv 35 to 37 | 31 or 32 in 14 of the 17 first-loss runs with a bar: the best member able to hurt the foe, plus REGROWTH |
| Tower, yellow/badges_4 | Lv 34 to 36 | 34 to 36, never over the best fighter, since it can hurt the foe |
| Azalea, the three Gen II rungs | Lv 20 to 24 | 20 to 24, the same as a level bar |

When no member can hurt the foe, the bar reads all fighters, as today. Training cannot fix that team (section 6).

Gen I training leads with the best living member able to hurt the foe, through the reorder the partner already uses (`policies/strategic.py:1275-1280`). Gen II's trainee is unchanged, since the hurter at Azalea is the lead.

## 4. Where it trains: behind the trainer that won

A bar the rival walks past does not stop the second try. On crystal/badges_2 seed index 2 the second rival try came with a bar of 23 and a lead of 22. The rival stands on the path to the training ground, so the walk to train met him first.

1. Gen II trains a story goal on the next boss's ground (`planning/league.py:198-199`, `gen2/policy/errands.py:90`). For the Azalea rival that is Whitney's Route 34 (`gen2/readiness.py:48`), past the rival.
2. Gen I already offers the last boss won's ground too and walks to the nearer one it reaches (`policies/progression.py:256-260`).
3. The rule: Gen II trains a story goal on the last boss won's ground first, Bugsy's Route 33 for the Azalea rival (`gen2/readiness.py:47`), and on the next boss's ground only when no tile of the first can be reached (`gen2/training.py:493-502`).

That ground is the cost the rule pays in section 5.2.

## 5. Evidence

The counterfactual: 23 paired seeds (7 to 29) per start, main at 2878e006 (bundle H merged) against a prototype of sections 2 to 4 on the same commit. Three arms: off, first loss and second loss. The mark is the first Azalea rival win within 216,000 frames in Gen II and Tower 7F within 432,000 frames in Gen I, since no q3 rung run reached 7F in 216,000. The gate stops a run at its first stall. A run with no mark, stopped or not, counts at the window. A seed counts as faster or slower when it moves by more than 1,000 frames. The hosted starts are the three hosted Gen II saves and the two hosted Gen I saves, played as rungs.

### 5.1 Gen II: frames to the rival win

Medians over 23 seeds. "Won" is runs that beat the rival in the window. The gate stopped no Gen II run before the mark.

| Start | Off: won, frames | First loss: won, frames | Second loss: won, frames |
|---|---|---|---|
| gold/badges_2 | 23, 95,958 | 6, 216,000 | 4, 216,000 |
| silver/badges_2 | 23, 52,287 | 5, 216,000 | 10, 216,000 |
| crystal/badges_2 | 23, 86,437 | 7, 216,000 | 12, 192,923 |
| hosted Gold save | 23, 26,706 | 23, 129,654 | 23, 26,706 |
| hosted Silver save | 23, 18,377 | 23, 63,101 | 23, 18,377 |
| hosted Crystal save | 23, 75,778 | 23, 114,413 | 23, 118,954 |

Seeds slower than off, of 23:

| Start | First loss | Second loss |
|---|---|---|
| gold/badges_2 | 20 | 21 |
| silver/badges_2 | 22 | 21 |
| crystal/badges_2 | 22 | 16 |
| hosted Gold save | 17 | 8 |
| hosted Silver save | 12 | 2 |
| hosted Crystal save | 23 | 22 |

Ruling 5 asks that the median hosted save get no slower. The first-loss trigger slows all three. The second-loss trigger keeps Gold and Silver and slows Crystal from 75,778 to 118,954 frames. Both fail.

The one gain is fewer blackouts. Second loss against off, summed over 23 seeds: gold 96 to 67, silver 118 to 80, crystal 77 to 62, hosted Gold 39 to 29, hosted Silver 46 to 46, hosted Crystal 117 to 61.

### 5.2 Why: training costs more than a retry

| Start | Off: frames between two losses in a row | Second loss: training frames before the next try | Second loss: that try won |
|---|---|---|---|
| gold/badges_2 | 19,939 | 65,296 | 1 of 21 |
| silver/badges_2 | 10,233 | 45,298 | 7 of 21 |
| crystal/badges_2 | 27,540 | 63,304 | 6 of 18 |
| hosted Gold save | 12,728 | 82,371 | 7 of 8 |
| hosted Silver save | 8,659 (2 pairs) | 60,330 | 1 of 2 |
| hosted Crystal save | 13,845 | 72,484 | 12 of 22 |

Medians. Training raised the best level by a median 2 at every start.

1. **A retry is cheap.** One more walk in costs 9,000 to 28,000 frames, and many tries win by chance (section 2.1).
2. **Training on Bugsy's ground is dear.** Two levels cost 45,000 to 82,000 frames, the price of 3 to 6 retries.
3. **Two levels do not win at a level loss on the rungs.** After training, gold/badges_2 won 1 of 21 next tries. Its five rows read the same: best level 20 to 22 before, 23 or 24 after, lost.

So in Gen II a REGROWTH bar costs more than the retries it saves, at every start. A larger bar costs more training at the same rate.

### 5.3 Gen I: Tower 7F

Most Gen I runs end at neither 7F nor the window. The gate stops them at a retry loop on a Tower floor: the route to Fuji stood down 4 times in a row. The hosted saves have 0 blackouts in every run, so that stop is a walk stall, not a loss, and outside this rule.

Of 23 seeds: runs that reached 7F, then runs the gate stopped before it.

| Start | Off | First loss | Second loss |
|---|---|---|---|
| red/badges_4 | 4, 9 | 3, 5 | 4, 9 |
| blue/badges_4 | 16, 7 | 16, 7 | 16, 6 |
| yellow/badges_4 | 1, 7 | 1, 7 | 1, 7 |
| hosted Red save | 17, 6 | 17, 6 | 17, 6 |
| hosted Blue save | 14, 3 | 14, 3 | 14, 3 |

1. **Red, first loss.** 3 seeds move. Seed index 11 stops off and reaches 7F at 411,898. Seed indexes 5 and 16 reach 7F off and not with the rule. Tower losses 52 to 53.
2. **Red, second loss.** All 23 seeds within 1,000 frames. 3 seeds take another path, each with Tower training after a second Channeler loss on one floor, and each ends without 7F in both arms. Tower losses 52 to 50.
3. **Blue, second loss.** 1 seed moves: the hideout boss loss waits for a second loss (section 6). Off trains, then stops on 6F at 239,895. The rule skips the training and runs the window without 7F.
4. **Yellow and the two hosted saves.** The same as off under both triggers. Yellow's bar reads the cap and the team meets it (section 3).

So neither trigger gains in Gen I. The first loss trades 4 stops for one fewer 7F. The second changes no Tower outcome.

## 6. Edges

1. **No member can hurt the foe.** 1 of the 65 Tower losses on the two rungs at bb578a83, Yellow 4F at seed index 0, had no member able to hurt a Ghost/Poison foe. The other 64 had 1 or 2. The bar falls back to all fighters, and training adds nothing there.
2. **A loss under an errand.** A loss noted while the goal under way is an errand goes on that errand's key, and the story goal does not read it. Measured in Gen I with the first-loss trigger: the final bars of 14 of 23 Red runs and 17 of 23 Yellow runs sit on a pickup or heal key. Gen II's rival losses all land on the story goal.
3. **A Gen II hurter that is not the lead.** Not exercised by any start.
4. **A boss with no boss room.** The rival and the Rocket Hideout boss fight outside a boss room, so under the second-loss trigger they wait for the second loss too, where today a loss to them notes a bar at once. On blue/badges_4 seed index 0 that skipped the training off does after the hideout loss (5.3).

## 7. Verdict

1. **Gen II fails ruling 5** under both triggers (5.1), because a retry is cheaper than two levels on the only ground the rival does not block (5.2).
2. **Yellow's Tower loss is not a readiness loss.** The team meets every bar and still loses, and starts the fights hurt (section 3). That is a heal question, outside this rule.
3. **Red's Tower gains nothing.** The hurter count raises the bar there, but neither trigger reaches 7F more often (5.3).

No build is asked for.
