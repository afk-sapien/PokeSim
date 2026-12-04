# A battle our move choice cannot end

Status: accepted, 2026-12-04, with the lead's rulings in sections 2 to 4. Rule A, the chooser in section 2, is not built. Rule B, recovery in section 3.2, is. Every `file:line` is on main at 52d1607a.

The class has two halves:

1. The chooser. In a trainer battle where nobody in the team can hurt the foe, the move choice keeps the battle going instead of ending it. Rule A, not built.
2. Recovery. A "battle never ended" or "battle cannot end" reload goes back to a save from before the same fight, so the fight repeats. Rule B, built.

The hosted count (read only, all hosted stores, up to 2026-12-04): 101 "battle never ended" reloads. 65 of them repeat a reload inside one stretch, and 4 stretches reached the reload cap (`MAX_RELOADS = 12`, `runtime/supervision.py:58`). The ladder gate never reloads this way: 0 of 1,977 seed runs stopped on a long battle.

## 1. Evidence

Three battles, one per cause the lead named.

| | Route 7 | Agatha | Tower 4F |
|---|---|---|---|
| Source | a Blue adventure's stall bundle, 2026-12-02 | a Red adventure's stall bundle, 2026-11-12 | the red/badges_4 ladder rung, one seed run |
| Battle | wild, on the training goal | League, Agatha's room | trainer, a Ghost foe |
| Bundle report | quiet 120 game minutes, 9 reloads | quiet 120 game minutes, 40 reloads | no reload, a blackout |
| Hosted reloads of this cause | 27 on Routes 7 and 6, the last on Dec 2 | 49 in League rooms, every one inside a repeat stretch on Nov 12 | none, a ladder case |
| Fixed by | #859 | #576 and #743 | not built, section 2 |

### 1.1 Route 7

- A foe's trapping move held the battler, then its sleep move put the battler to sleep.
- While the trap runs, the battle loop writes CANNOT_MOVE into the player's pick byte. An asleep battler gets no new pick, so its sleep count never runs (`policies/battle.py:107-114`).
- The move chosen every turn: FIGHT with the same move. It only passes the turn. The battler lost 1 HP a turn to the trap for about 200 turns (`policies/battle.py:609-611`).
- Why: main's rule for a battler that cannot act asked only for freeze.
- The bundle's last trace segment covers 25,111 frames: 893 decisions, all on the training goal, and 214 A presses.
- What would have ended it: run from the wild battle, or switch to a partner that can act. #859 added `turn_never_comes` and the switch, revive or run rule at `policies/battle.py:608-620`.

### 1.2 Agatha

- The battler out had only Struggle and a poison status move left. Agatha's foes are Ghost and Poison types.
- Struggle is Normal in Gen I, so it cannot touch a Ghost. Poison does not take on a Poison type.
- The moves chosen: Struggle or the poison move, with healing items in between.
- Why: no partner had twice the foe's next hit in HP, so no switch came. The battler was healed again and again until the reload.
- What would have ended it: switch to the partner that hurts the foe whatever its HP, and with none, spend no items so the loss comes. #576 stopped the items on a spent battler (`policies/battle.py:599-604`). #743 made the switch whenever nothing the battler knows hurts the foe (`:586-598`).

### 1.3 Tower 4F

The red/badges_4 walker change took one seed run into this battle. Read with a probe on two saved states:

| Frame | Team | Bag | Chooser |
|---|---|---|---|
| 86,805 | battle starts | | |
| 87,500 | the battler out has only moves the foe is immune to, and some at 0 PP. One partner, at 43% HP, holds the only move that hurts the foe (a Fire attack) | one Super Potion | switch to that partner (`:598`) |
| 93,000 | that partner is down, after its Fire attack took 18 of the foe's 50 HP. Every member standing has only Normal and Fighting moves | empty | FIGHT with move 1, "Nothing left here can hurt the foe, so spend no items keeping it in" (`:604`), not hopeless |
| 103,965 | blackout | | |

- The foe knows an attack, a status move and a fixed-damage move. Its attack cannot touch the battler out, so only the fixed-damage move wears the team down.
- At 93,000 the loss was certain: nobody standing hurts the foe, nothing in the bag heals or revives, and Struggle cannot touch a Ghost.
- The chooser then spent 10,965 frames losing. It kept in a member the foe's attack cannot touch.
- The battle ran 17,160 frames, under the 900 s timeout (`config.py:43`), so no reload came. The run paid those frames plus the blackout.
- What would have ended it sooner: send in the member the foe hurts most. `lose_attempt` (`:117-125`) already picks that member, but only when the foe never attacks the battler out (`:602-603`).
- What would have won it: two more Fire hits. That needs the partner standing longer, which is the team's state on entry, not the move choice.

## 2. The chooser, rule A, not built

The lead cut rule A from this change on 2026-12-04. Both games keep main's chooser.

- Each review round found another way for it to steer a loss wrong (section 2.4).
- What it buys is small. On Tower 4F it ends a lost battle 10,965 frames sooner, about 3 game minutes, in a case hosted has never shown.
- It does not make red/badges_4 pass, since the team still loses.

The design stays below, the predicate and the cases that broke it, for whoever reopens it.

The hole, as ruled: only a trainer battle in which hurting the foe is impossible. Wild battles are out of scope.

What the chooser must guarantee in a trainer battle:

1. A damaging move that can hit the target, when one exists. Both games already do this. Gen I scores an immune attack below any damaging one (#743). Gen II's `move_choice` (`gen2/policy/battle.py:536-560`) takes the best score.
2. A partner that can hurt the foe comes in, when the battler out cannot. Gen I `:586-598`. Gen II `gen2/policy/battle.py:230-234`, when the one out scores 0 and a partner scores above 0.
3. When hurting the foe is impossible, accept the loss: spend no item and send in the member the foe hurts most. This is the hole.

What each game does today when nobody standing can hurt the foe:

| Case | Gen I | Gen II |
|---|---|---|
| Battler out is spent, the foe attacks it | FIGHT with a move that deals nothing, no items (`:599-604`). Tower 4F | not separate, as below |
| Battler out is not spent | items through `healing_item` (`:605-607`), then the usual move | items through `remedy` (`gen2/policy/battle.py:240`, `gen2/policy/items.py:40`), no hurt check, then the best of zero scores |
| The foe never attacks anyone | `lose_attempt` returns hopeless, then a "battle cannot end" reload (`emulator.py:794-796`) | no such check, so the 900 s timeout reloads |
| A member out-heals the foe's best hit | not checked | `hopeless_battle` (`gen2/policy/battle.py:449-507`, the healer gate at `:482`), then a "battle cannot end" reload (`gen2/emulator.py:928-930`) |
| Every move out of PP | Struggle, Normal, cannot touch a Ghost | Struggle skips type matchups, so it can hurt, and `hopeless_battle` returns False (`:477`) |

### 2.1 When hurting the foe is impossible

The move scorer's zero is a guess. A Kakuna with only Harden scores zero against a Metapod, yet its Struggle hurts once Harden runs out. So the rule acts only on proof. Hurting the foe is impossible when all of these hold:

1. Every damaging move in reach is stopped by a type immunity of the foe out. A member is in reach when it stands, or when it fainted and a Revive is in the bag. A move is in reach when it has PP, or when an Ether or Elixer is in the bag. The battler out counts with its own moves and its party copy's, so Transform, Mimic and Disable add nothing it could miss.
2. Struggle is stopped too, or cannot come.
3. No move in reach skips the type check (section 2.2).
4. Nothing else takes the foe's HP. The foe is not poisoned, burned, seeded or confused, and knows no move that costs it HP (recoil, a crash on a miss, Explosion, Substitute, and the confusion after Thrash or Petal Dance).

Anything short of that takes exactly the path main takes, items and switches included.

The foe's best hit reads only moves it can use. In Gen I a trainer's foe never spends PP, since only the player's turn calls `DecrementPP` (pokered `engine/battle/core.asm:3119`), so all its moves count.

### 2.2 Per game, from the disassembly

| | Gen I (pokered `engine/battle/core.asm`) | Gen II (pokecrystal `engine/battle/effect_commands.asm`) |
|---|---|---|
| Struggle | Normal, through `AdjustDamageForMoveType`, so a Ghost is immune | `BattleCommand_Stab` returns at once for Struggle, so it skips the matchup and hurts any foe |
| Moves that skip the type check | Seismic Toss, Night Shade, Sonic Boom, Dragon Rage, Psywave and Super Fang (`SetDamageEffects` jump past `AdjustDamageForMoveType`), Counter and Bide | Struggle, Future Sight and Beat Up (no `stab` command), Counter and Mirror Coat. The fixed-damage moves and Bide run `resettypematchup` (`data/moves/effects.asm`), so they keep the immunity |
| Also counted as able to hurt | Metronome, Mirror Move, Mimic and Transform, which bring another move, any confusion move, Leech Seed into a foe that is not Grass, and poison into a foe that is not Poison | |
| When the test can hold | only against a Ghost, the Gastly line, for a team with nothing that touches it | never while anyone stands, since Struggle comes once every move's PP runs out and nothing stops it |

So the rule would live in Gen I only. Gen II keeps main's chooser, with its own reload for a battle that cannot end (`hopeless_battle`) and the timeout.

The cases a test would table:

| Case | Gen I | Gen II |
|---|---|---|
| Kakuna with Harden against Metapod | possible, Struggle hurts a Bug | possible, takes main's path |
| Xatu with Future Sight against Umbreon | no such Pokémon in Gen I | possible, Future Sight skips the matchup |
| A team with only Normal moves against Gastly | impossible | possible, Struggle skips the matchup |

### 2.3 What it would do once it holds

- It decides the whole turn for every member, before the spent, stuck and healing checks. No item goes in, not a Potion, a cure or a Revive, and nobody switches back.
- The member the foe hurts most goes in or stays in, by the foe's best hit on its party copy as a share of its full HP. Full HP and the party copy do not change in a battle, so the order holds whatever HP, status or stat stages the members have, and two members never trade places. A tie keeps the battler out.
- A frozen or sleeping member counts as awake, the same as for the foe's hit.
- The wait between switches still holds.
- When the foe hurts nobody, the battle cannot end. That stays main's hopeless decision and its "battle cannot end" reload, and section 3 decides what the next one does.
- The test reads the foe out only. A foe that switches out brings back main's path on the next turn, when the test is asked again.

What an accepted loss costs, the blackout the rule lets come: the purse halves within a few seconds of the last faint (`money_flow.py:14`), and the team wakes healed at the last Pokémon Center it used.

No goal treats the blackout itself as a stall:

- No reload guard reads it. The Gen I guards read a glitched game state, a player who has not moved, the battle clock and a battle that cannot end (`emulator.py:772-796`).
- The goals that see a blackout only replan. A boss loss raises the training bar (`planning/losses.py:1-9`). A Gen I project starts its route again from where the team healed, so the walk back is not read as a route with nothing new (`policies/collection.py:1161-1168`).
- A blackout in a boss attempt is a loss. Its progress does not count and the ladder goes back to where it stood (`runtime/supervision.py:354-406`). It is not a reload, so the ladder does not climb.
- The loss loop check counts losses to one boss and only logs while the progress model is in shadow (`stalls.py:182-210`). A Tower 4F trainer is no boss class (`planning/losses.py:24-34`).

Not in this change: a team entering Tower 4F with one Ghost answer at 43% HP. Whether that needs a planner rule or something smaller is its own piece of work (section 4).

### 2.4 The cases that broke it

Two review passes found these, on 2026-12-03 and 2026-12-04. Each is a way the chooser steered a loss it should not have, and a reopening must handle all five:

1. Struggle hurts once the last PP is gone. A Kakuna with only Harden scores zero against a Metapod, yet its Struggle hurts a Bug once Harden runs out. The proof-only predicate in section 2.1 came from this case.
2. Switching back or spending an item. With two Normal-only members left against a Ghost, a frozen member and the awake one traded places, and the cure and Revive checks still ran. Deciding the whole turn first (section 2.3) came from this case.
3. A pending hit thrown away. A trapping move's next turn and Bide's stored damage land without PP, and a switch clears them. The predicate counts only moves with PP, so a battler one hit from winning could be switched out to lose. A reopening must count a move under way as a way to hurt the foe.
4. The foe's own moves. A foe with Metronome can call Conversion, taking the battler's types, or call Explosion. A foe with Conversion can change its type again when a new member comes in. The predicate reads the foe's self-harm moves but not moves that bring another move, so it can call a battle hopeless that can still end.
5. A ranking that reads status. Members were ranked by the foe's best hit, and Dream Eater scores only against a sleeper. Two members then traded places as one fell asleep and woke. The ranking must read every member awake, as section 2.3 promises.

## 3. Recovery

What the count shows:

- A reload for a battle that cannot end goes to the battle's own save (`_unstick(self.battle_frame, ...)`, `emulator.py:793` and `:796`, `gen2/emulator.py:927` and `:930`). The same fight follows, so 65 of 101 reloads repeated inside one stretch.
- The stretch ends only at the reload cap (`runtime/supervision.py:269-277`).

### 3.1 A trainer battle the foe can win

Main's chooser stays, so the battle ends as it does on main. On Tower 4F that was a blackout 17,160 frames in, under the 900 s timeout, with no reload (section 1.3). The blackout heals the team and costs no reload.

### 3.2 A battle that cannot end

The foe hurts nobody, or a cause not met yet keeps the battle going. One rule: the same reload is not repeated. A stretch ends when the next reload would go to the same save as the one that just changed nothing.

- The ladder of saves stays as it is on main: a recent save, then inside the League its entry save, each rung tried once. Outside the League there is one rung, so the stretch ends at the second reload.
- When the same battle comes back with no net progress since a reload, and the next reload would go to the save that reload went to, the stretch ends at once, the way the cap of 12 ends it today (`runtime/supervision.py:269-277`): give up when there is a goal to give up, hold otherwise, with one capture.
- The check is keyed on the save the reload goes to, the rung (a recent save or the League entry save), not on the League. A replay's ladder picks its own save, its checkpoint and then its fallback, and keys on that.
- "Same battle" is read from the snapshot at each reload: the map, the battle kind, and the trainer class in a trainer battle or the foe's species in a wild one. The battle and its save are kept with the ladder in the store, so a restart keeps them.
- "No net progress" is read from the ladder: its reload count has not started again since that reload. `Supervisor.progressed` starts it again on any progress (`runtime/supervision.py:343-344`), and the battle goes with it.
- The save kept is the one that loaded, not the one asked for, and only once it loaded (`Supervisor.loaded`). A League entry request that fell back to a recent save keeps the recent save. A reload that was refused or loaded nothing is no reload that changed nothing, so the next one is no repeat.
- The next reload is compared by the save it can load. The League entry save counts only when its metadata reads and no rewind barrier stands in front of it (`EmulatorBase._league_entry`), else the restart goes to a recent save. So an entry save written after a fallback is a new rung and is tried.
- A League attempt given up this way ends as a call-off ends it. Its restart count starts again (`call_off_league`), so the next attempt gets its own restarts.
- A Gen II postgame League run is a held goal with no rung to give up, and it is called off only from its entry save. When the same battle comes back after a restart from that save, the restart goes ahead once more and calls the run off, as it does on main, with the one capture taken before it. A first League run has nothing to call off and holds.
- Inside the League with no entry save that can load, a reload is never a repeat, in both games. Only a restart from the entry save calls a League run off, so a hold there would last until new progress came, and nothing else releases it. The ladder climbs to its cap as on main.
- The cap of 12 stays for every other reload. An entry save whose metadata reads but whose body fails to load is asked for at each reload, up to that cap, as on main. A stretch at the cap ends as the cap, logged as on main with no repeat capture, even when the last reload left the same battle at the same save.
- A replay holds no boss attempt (`Gen1Watch` and `Gen2Watch` in `scenarios.py`, as on main), so experience inside a lost boss attempt starts its ladder again where the application drops it. A replay can then reload a battle the application would hold. The replay also asks about the timeout before it asks whether the battle can end, as both live guards do.
- No new rungs and no set-aside. The hosted count shows 0 such reloads since Dec 2, so those wait for a real case.

Two named causes are not this class:

- Red Routes 22 and 21 (18 reloads, the last on Nov 16): the rival battle froze in the cartridge's party lookup before any move choice. #591 fixed the Route 22 rival party tables.
- Gen II training (6 reloads): no PR fixed them by name. Since then, 0 such reloads in 25,758 hosted training rows.

## 4. Done when

1. A recovery scenario: a save before a battle that cannot end. The first reload happens, and the second time the same battle comes back with no progress the stretch ends with one capture (section 3.2).
2. Unit tests for section 3.2 in both games: a repeat ends the stretch, the save that loaded is the one kept, a League entry save the last restart could not load is still tried, and a League attempt given up this way starts its restart count again.
3. After the deploy, the same count script reruns on the hosted stores. Hosted is already at zero repeats since Dec 2, so it must stay at zero for a week.

Not in this change: the red/badges_4 walker change. With main's chooser it failed the rung in bundle D, and rule A did not change that, since the team still lost. It left this change on 2026-12-04. The rung is its own piece of work, starting from evidence and no code: at Tower 4F entry, who could hurt a Ghost, at what HP, what was in the bag, how far the last Center was, and which one change would have won.
