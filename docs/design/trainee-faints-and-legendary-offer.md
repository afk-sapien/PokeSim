# The trainee that faints first, and the legendary goal that cannot run

Status: proposed for bundle R, items b and c. Not built. Every `file:line` is on main at a7a7538e. Item b is measured on the gate's Crystal post_game seeds 9 and 15, item c on a private copy of a hosted Red save, both read only.

## 1. The trainee that faints before it earns any experience (item b)

### What happens

Seeds 9 and 15 of the Crystal post_game rung, 108,000 frames each on a7a7538e.

| Seed | Heal trips | After a trainee faint | Those trips | Battle start to the next experience | Gate's wasted training frames |
|---|---|---|---|---|---|
| 9 | 5 | 1 | 3,219 f | 10,802 f | 10,208 f |
| 15 | 2 | 2 | 1,276 f and 2,194 f | 14,648 f and 8,516 f | 4,846 f |

The other 4 trips on seed 9 followed a partner's wear. All 3 faints have one shape.

1. The trainee leads the walk on the training site with the Lucky Egg, 14 or 15 levels over the site's top wild level, at full HP twice and at 0.82 once.
2. The wild foe is 16 or 17 levels under it. By `move_score` the trainee needs 4 turns to knock the foe out and the foe needs 2.
3. The trainee stays in by the level rule, 5 levels over the foe and over half its HP (`pokesim/gen2/policy/battle.py:841-842`). The first hit leaves it just over half, the second knocks it out.
4. The forced switch then sends a partner 39 or 40 levels over the trainee, which wins. The trainee gains nothing, and its faint alone sends the party to heal (`pokesim/gen2/training.py:387-407`).

Three walk fighters stood ready in every case (`walk_fighters`, `pokesim/gen2/training.py:210-227`).

### Cause

One level margin, `LEAD_MARGIN` 5 (`pokesim/gen2/training.py:199`), answers three questions: who leads (`share_lead`, `:230-236`), who holds the Lucky Egg (`held_wanted`, `:247-273`) and whether a leading trainee fights a foe out (`trainee_switch`, `pokesim/gen2/policy/battle.py:841`). Level says little about one battle. A trainee 16 levels over a foe whose moves hit it hard and resist its own still loses.

The battle already has a better measure. `trainee_switch` races the two sides, turns to knock the other out with a tie going to the foe (`:828-840`). It runs that race only against a foe with Mean Look, or a wild foe with a self-KO move. The docstring (`:795-800`) says why the race was kept narrow: a trainee that leaves a battle gives half its experience to the partner sent in. That cost is real only for a trainee that would have won.

### Proposal

1. Race every wild foe on the training walk. While `walk_fighters` is not None (the training site and the walk to it) and a partner that can damage the foe stands ready, a leading trainee runs the race at each of its turns against any wild foe, not only the two kinds above. It stays while it wins and leaves for the damaging partner with the most room when it loses, before the foe's next hit. A trainee that wins, like the docstring's Kingler at 1 or 2 turns against 3 or 4, stays and pays nothing. The level rule at `:841-842` stays for trainer battles and for a walk with no partner that can fight.
2. Who leads does not change. `share_lead` and `held_wanted` keep the level margin. A trainee that leads with the Lucky Egg and leaves a lost race still takes half the battle's experience, half again with the egg, three quarters of a battle in all. Holding the Exp. Share behind a partner pays it half. So leading stays the better seat even for a trainee that loses some races. `heal_trip` (`:364-384`) keeps its stand-down after 2 faints or 2 short trips, as a backstop that should now fire less.
3. A trainee too low to lead is never sent in. On the training walk, the forced switch after a faint (`pokesim/gen2/policy/battle.py:178-186`) and the zero-score switch (`:233-234`) pick from the walk fighters that can damage the foe, by the same move score as today, and never pick the trainee while one stands. Today both pick from every living member, so a trainee holding the Exp. Share below the margin can be sent into a battle it cannot survive, and its faint alone sends the party to heal (`pokesim/gen2/training.py:407`). With no such fighter left, both rules pick as today. Neither seed had this case. It is the same class from the other seat, found by review.
4. The Exp. Share holder then never fights on the walk. It holds the share, never leads, is never sent in, and its wear sends no one to heal, as today (`:407`).

### Tests and measure

Failing tests first: the measured shape (a leading trainee at full HP 16 levels over a wild foe, 4 turns against 2) switches out at its first turn, the Kingler shape (1 turn against 3) stays, and a forced switch on the walk sends the tall partner, not a trainee under the margin. The gate's Gold, Silver and Crystal training rungs carry the cost. The PR reports per rung the trainee's experience per training frame, the lost races, the trainee faints and the heal trips, against a7a7538e, and the baseline rewrite lists any rung worse by over 1 point.

## 2. The legendary goal that ends on its idle budget (item c)

### What happens

A private copy of a hosted Red save, 1,300,000 frames on a7a7538e, offered the legendary goal whose first step is the current puzzle (`collect_seafoam_current`, `pokesim/policies/kinds.py:259-268`). The goal stands while either of the two hole flags is clear. In this save the first is set and the second clear.

1. The run reaches the puzzle floor 8,186 frames in and pushes BOULDER4 to (9,12), the clearing push the task list names first.
2. The task list then names BOULDER3 for the second hole at (6,16). The push search finds no plan from any square of the area (`pokesim/policies/puzzles.py:338-341`).
3. With no push, the hook (`pokesim/policies/strategic.py:1306-1318`) falls through to the goal walk. The player walks to the goal square and stands there for 599 steps, until the idle budget ends the run with "No encounter, training gain, or new route in two minutes" at 19,227 frames.
4. Nothing on the floor changed. The idle end stands the goal down for a timed wait that doubles up to 480,000 frames, and after the wait the same goal is offered again and ends the same way. On the hosted adventure the goal ran 244 times in 24 hours, 4.15% of its frames.

### Cause

The offer is right: the puzzle can be finished from this state. The run cannot finish it because `seafoam_current_task` (`pokesim/policies/puzzles.py:88-100`) is a fixed list written for one visit.

- First flag clear: BOULDER1 to (2,14), then BOULDER2 into the first hole.
- First flag set: BOULDER4 to (9,12), then BOULDER3 into the second hole.

BOULDER1 has no toggle, so the cartridge puts it back on its load square (5,14) at every map load. The only push that drops BOULDER3 into its hole is from (6,14), with the boulder at (6,15). That square is reached only through (5,14) or (6,15), so with BOULDER1 home it cannot be reached once the boulder stands at (6,15). In one visit the first branch has already moved BOULDER1, and the second branch works. A run that fills the first hole and leaves before the second, for a battle, a heal or a budget end, comes back to a floor the list cannot solve, and every later offer ends on the idle budget.

Checked offline from the recorded state: with BOULDER1 home the search fails, both with the first hole's boulder shown, as this save has it, and hidden. BOULDER1 to (2,14) has an 8-step plan from where the run stood, and after it BOULDER3 has a 24-step plan.

The tests never planned this state to the end. `test_completed_first_hole_is_not_reopened_after_room_reentry` (`tests/test_articuno_current.py:77-82`) pins BOULDER4 as the task after re-entry, and the end-to-end push test (`:39-74`) starts only from a fresh floor.

One detail stays open: the first hole's flag is set while its boulder is still shown. The search fails the same way with it hidden, so the fix does not depend on why.

### Proposal

1. The task list reads the floor as loaded, not what an earlier visit did. While either flag is clear and BOULDER1 is not at (2,14), the first task is BOULDER1 to (2,14). The rest stays: BOULDER2 into the first hole while its flag is clear, then BOULDER4 to (9,12), then BOULDER3 into the second hole. A run that stops between holes starts its next visit with the clearing push again.
2. The offer does not change. Taking it away while only the first flag is set would put the legendary out of reach for good in every such adventure, and the run can finish it.
3. The timeout does not change. The hook's fall-through to the goal walk when no plan exists stays: after item 1 no load state is known to reach it, and ending the run sooner would only offer it again sooner.

### Tests and measure

Failing test first: the end-to-end push test also starts from the floor between holes, the first flag set with its boulder hidden and with it shown, and each start must set both flags with every push planned. Both fail at BOULDER3 today. The re-entry test changes its first task from BOULDER4 to BOULDER1. Measure: the same private copy, 1,300,000 frames on the fixed head, sets both flags inside the run with no idle end of the puzzle goal.
