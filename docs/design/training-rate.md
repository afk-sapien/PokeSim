# Gen II training rate: one rule for the trainee

Status: proposed, 2026-12-05, bundle N. Code follows in the same PR once the lead accepts this note. Every `file:line` is on main at 7292214e.

**Pass line.** Gold levels per training game hour must rise, and Crystal must not fall. If Gold lands at 1.0x or below, N does not merge and the trace goes to the lead.

N is one rule in four parts: the lead fix (a), measured against (a)+(b), the egg with the lead fix, and Room 2 by trainee level. Not in N: Room 3, the heal line, the missing Crystal and Silver share, and the open Gen I cases (section 5).

Words used here:

- The share: the Gen II held item that splits a battle's experience with its holder.
- The egg: the held item that pays its holder 1.5x.
- Full pay: what one participant earns from a battle with no share held in the party (section 6).

## 1. The cause N fixes first

On the post_game replays Gold's trainee earns half of full pay in most training battles, where Crystal's earns all of it or more. The share decides who leads.

- A trainee that holds the share leads only while it has room (`training_lead`, `gen2/training.py:210-226`). Room is the lesser of its HP above the heal line and its strong-move PP (`fight_room`, `gen2/ledger.py:134-146`).
- Once its strong PP runs out, a partner leads and the trainee earns only the holder's half.
- Its own wear never sends the party to heal while a partner can fight. Only fainting does (`gen2/training.py:207`).
- A trainee without the share leads every battle and heals on its own wear (`trainee_slot`, `gen2/training.py:149-157`, and `:205-206`). That is every Crystal and Silver trainee today.

Gate replays of the post_game rung, training battles only:

| Seed | Trainee led | Not led | Median pay |
|---|---|---|---|
| gold/7 | 23 of 35 | 12 | 0.99 |
| gold/8 | 10 of 37 | 27 | 0.5 |
| gold/9 | 11 of 37 | 26 | 0.5 |
| crystal/7, 8, 9 | 43 of 43 | 0 | 1.5 alone, 0.75 in the 19 battles a switch split |

- Every Gold battle the trainee did not lead had the same reason: strong PP out, HP above the line.
- No Gold battle was split by a switch.
- Crystal's trainees are traded, which pays 1.5x (section 6).

## 2. The rule

The trainee's level decides the room and the held item. Above the line all three games walk the same way.

### 2.1 Lines

A line is the room's top wild level plus `LEAD_MARGIN` (5, `gen2/training.py:162`), from each cartridge's wild table.

| Room | Gold and Silver top | Line | Crystal top | Line |
|---|---|---|---|---|
| Silver Cave Room 1 | 45 | 50 | 46 | 51 |
| Silver Cave Room 2 | 48 | 53 | 48 | 53 |
| Silver Cave Room 3 | 51 | dropped | 53 | dropped |

On gold/9 and crystal/9 the trainee is above every line from the first step, so the head runs train in Room 2 at once.

### 2.2 At or above the Room 1 line

1. Room: Room 2 from its line, Room 1 below it.
2. The trainee leads every battle, whatever it holds.
3. Its own wear sends the party to heal: HP under the heal line, a status, or no strong PP left. That is the check the shareless path makes today (`gen2/training.py:205-206`). A partner's wear alone does not, while another fighter has room.
4. Held item. With the egg owned, the trainee holds the egg and the share goes to the bag. Without the egg, the trainee keeps the share. Leading alone with the share pays the same as holding nothing (section 6), so there is no menu trip.
5. In all three post_game fixtures the egg sits on a boxed Pokémon, so the first swap fetches it from the PC the way the share fetch does (`gen2/training.py:476-485`).

### 2.3 Below the Room 1 line

- With the share: the walk of today. The trainee holds the share, a partner leads, Room 1.
- Without the share, missing for good or blocked by a full bag: the walk of today. The trainee leads and switches out of a battle it would lose (`gen2/training.py:463-469`, `trainee_switch` at `gen2/policy/battle.py:775`).
- The egg when no trainee leads: N does not put it on the trainee. There it would replace the share and pay nothing in every battle a partner leads. On gold/8 that is a 36 percent loss (27 of 37 battles at 0 instead of 0.5).
- If the egg already sits on the trainee, the share hand-off swaps it into the bag as it does today (`gen2/training.py:470-487`).
- With no training project the shop's rule stands: the egg goes to the lowest level (`gen2/champion_shop.py:310-312`).

### 2.4 Events

1. Level up across the Room 1 line: the trainee leads from the next battle. With the egg owned, the next goal is the item swap.
2. Level up across the Room 2 line: the walk moves on to Room 2.
3. A room that stands down (a whole stint there gave no experience): the walk falls back to the next room whose line the trainee meets, then to the fallback list. The fallback orders maps by the trainee's level, not the party's best (`gen2/training.py:109-110` reads the party's best today).
4. A losing fight: `trainee_switch` swaps the trainee out before the foe moves. The trainee stays a participant and splits that battle with the partner sent in. After the battle its own room decides the heal, as in 2.2.
5. A fainted trainee: the party heals, as today (`gen2/training.py:207`).

### 2.5 (a) and (a)+(b)

- (a) is section 2.2 as written.
- (b), measured on top of (a): above the line the trainee's room counts the PP of every damaging move the room's foes do not resist, not only its strong moves. Gold's trainee runs out of strong PP with HP to spare (section 1), so (b) cuts Gold's heal trips. It touches no Crystal heal (section 4).

## 3. Measure

Replays of gold/8 and crystal/9, post_game rung, 432,000 frames each, on three trees: base (main), (a), and (a)+(b). Both heads carry the egg and Room 2.

Per run, by trainee band of 10 levels:

1. Levels per training game hour. Levels are experience gained over each level's size, so part levels count. A training game hour is 216,000 frames under the training goal, its heal trips included.
2. Wins per level.
3. Losses per hour and heal trips per hour.

The replay picks (a) or (a)+(b) by levels per training game hour.

Expected, against base:

| Arm | gold/8 | crystal/9 |
|---|---|---|
| (a) | about 2.0x: 1.37x from leading every battle at 1 heal trip per 10 wins instead of 1 per 37, times 1.5 from the egg | about 1.5x, from the egg alone. Crystal's lead and heal check do not change |
| (a)+(b) | up to 2.4x, if (b) brings Gold's heal trips back toward 1 per 37 | the same as (a) |

Room 2 is not in those numbers. Its full pay per win is 1.20x Room 1's in Gold and Silver and 1.17x in Crystal, but its frames per win and its wear are unmeasured.

A miss is Gold under 1.6x or Crystal under 1.2x. The counters above then say which part of the model is wrong, and one more run with Room 2 off separates the room from the rest.

Room 2 walk test, before the replays trust it:

1. A unit test on each cartridge's own map data: from the Silver Cave Pokémon Center, the training walk goal for Room 2 has a route to an encounter tile.
2. A replay smoke: the trainee reaches Room 2 and wins a wild battle there within 20,000 frames of leaving Room 1.

## 4. The heal trip

Traced on the gold and crystal post_game seeds 7 to 9, 107,000 frames each:

- Every heal uses the nearest Pokémon Center.
- Crystal, Room 1 to healed: 8 heals, 1,576 to 5,397 frames, median about 3,300. Back to the next training battle: about 1,400 more.
- Three Crystal heals were followed by a `fetch_tm` errand, 18,000 to 20,400 frames before training resumed. That is the errand, not the heal.
- Registering the bicycle costs 1,380 frames, once per run.
- Crystal: 12 heals in 44 training battles, 1 per 3.7. 28 of those battles were in the Silver Cave, so there it is 1 heal per 2.3. Eleven heals were at the HP line and 1 on a status, each with strong PP left. Crystal's trainee lost 0.3 or more of its HP in 9 of 43 battles.
- Gold: 1 heal in 111 training battles. Its trainee lost no HP in the 44 battles it led.

## 5. Open, not in N

1. The heal line. `HEAL_LINE = 0.6` (`gen2/ledger.py:25`) is a safety line for the whole party and gets its own measured look later. It is the open lever for Crystal's trip count: 1 heal per 2.3 to 3.7 training battles, 11 of 12 at this line.
2. No share in Crystal and Silver. In a real run the share comes from an exchange for the trade item, which the Lake of Rage story step gives (`story/gen2.json:77`, exchange at `gen2/training.py:377-380`).
   - Hosted, read only, newest save of each: neither holds a share in the bag, the item PC, the party, all 14 boxes or the Day Care, nor the trade item.
   - The story step is done in both. The trade item is a key item that cannot be sold or tossed, so the exchange ran and the share left later. How it left is not traced.
   - Hosted Gold holds its share on a party member. The Crystal and Silver fixtures match the hosted saves.
   - No fix in N.
3. Silver Cave Outside pays more per win than Room 1 (989 against 862 full pay in Gold and Silver). Its frames per win are unmeasured. Not in N.
4. Gen I, Cerulean Cave: not built, under 3 percent of Gen I training hours. Both Gen I training map lists leave the cave out (`policies/collection.py:618` and `:629`). The filter came with the first public source (3bd87970), and its reason is unknown.
5. Gen I, battles that pay no one. On the yellow-deep post_game replay, seed 7, 12 of 43 training battles paid no one.
   - The foe ended each with an escape move. Such moves fill 6 of the 9 grass slots of map 18.
   - They cost 13,485 frames, 15 percent of training frames. Not fixed in N.
   - The partner's 49 percent of the pay on that seed, with the trainee at a fifth of its HP and not healed, is by design. A trainee within two foe hits of fainting is not productive, so a partner with a far better matchup comes in and carries the battle (`policies/battle.py:642-646`).

## 6. Cartridge facts

Checked against the pokecrystal and pokegold disassemblies, `engine/battle/core.asm`. The two match line for line here.

1. With any party member that has HP holding the share, the foe's base stats and base experience are halved first (the loop after `IsAnyMonHoldingExpShare` in the win handler).
2. `GiveExperiencePoints` then runs twice. The participant pass divides the halved base by the participant count (`.EvenlyDivideExpAmongParticipants`). The holder pass divides it by the holder count.
3. Each pass pays base times foe level over 7, then 1.5x for a traded Pokémon, 1.5x in a trainer battle and 1.5x for the egg holder, multiplied (`BoostExp` for each).

What a trainee earns from one wild battle, as a share of full pay:

| Trainee | Pay |
|---|---|
| leads alone, holds the share | 1.0 (0.5 + 0.5) |
| holds the share, a partner leads | 0.5 |
| leads alone, holds the egg, no share held in the party | 1.5 |
| leads alone, holds the egg, a partner holds the share | 0.75 |
| holds the egg, a partner leads | 0 |

So above the line the share goes to the bag when the egg comes.
