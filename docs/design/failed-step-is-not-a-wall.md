# A step that did not move is not always a wall

Status: accepted, 2026-12-05. Sections 1 and 2 shipped as one bundle, section 5's fixes as a second. Every `file:line` is on main at aa2c37d7.

Both generations learn walls from steps. Gen I counts a failure when the player is on the same tile 20 frames after a step, and two failures block that step for 600 frames (`policies/navigation.py:426-432`). Gen II blocks the tile ahead for 180 frames after 24 still frames (`gen2/navigation.py:158-167`). The inference is "a step that did not move met a wall". It is wrong in two classes, and the Pokémon Tower stops on the ladder gate come from both. "route:fuji stood down 4 times in a row" stops 6, 9, 7 and 7 of 23 seeds on the hosted Red save, red/badges_4, blue/badges_4 and yellow/badges_4.

## 1. Objects that stand on a tile

Today `_index_world` counts every STAY object as standing on its tile, except item balls, Oak and Blue (`policies/navigation.py:622-625`). A path then steps into the 6F Rare Candy ball, the step fails twice, and the route learns a wall that is a ball.

Why the three were left out is not recorded. The line came with the first public commit, 3bd87970 on 2026-09-10, which squashed the earlier history. It has no comment and no test. Live object positions and the show and hide read below existed then too.

The rule:

1. Every STAY object blocks its tile while the game shows it. The sprite no longer matters.
2. A hidden or collected object does not block. `cleared_objects` already reads the game's own show and hide flags for every toggleable object (`policies/navigation.py:368-374`), plus seven event checks (`:375-388`). Yellow reads its own data bundle, so its flags line up.
3. A path walks round a ball where it can. Pickups and errands already aim at a tile next to the object (`policies/progression.py:48-71`).
4. Where a shown ball is the only way on, the walk picks it up. A scan of the Red and Yellow map data, with and without Cut and Surf, finds one object whose pickup lets a warp or side reach a warp, object or sign it could not before: the 6F Rare Candy at (6,8), alone in a one-tile corridor between the stairs from 5F and the stairs to 7F. Oak and Blue join nothing. A data test pins this.

The pickup (`Navigator.ball_route`, `StrategicPolicy._ball_in_the_way`):

- It runs only when the guided walk has no route. The search counts each shown ball as a step, takes the route with the fewest balls, walks to the first, faces it and presses A once. Other walks never pick up a ball this way.
- A ball counts only if the game would put its item in the bag: onto its own stack under 99, or into a free entry of 20 (`pickups.bag_takes`). No entry is kept free, unlike a pickup detour.
- A full bag: no press. The ball stands like any object, the walk reports no route as at any wall, and the goal waits as any no-route goal does. The ball counts again once the bag has room. In a dungeon, the Tower included, a bag at 20 of 20 with anything to sell starts a sale trip (`policies/shopping.py:228-233`), and a battle can use up a stack. The PC visit that stores spent key items runs only for gifts (`policies/kinds.py:48-52`). The walk itself does not go and make room.
- No hosted arrival was full. All 8 hosted Gen I adventures that reached 6F picked up the Rare Candy 0.1 to 4.8 minutes after entering it. The 3 with saves near 6F hold 15 to 18 of 20 entries in all 16 of those saves.
- One press per bag. The bag at the press is kept per ball. A ball still shown with the same bag stays shut, so a press the game refuses costs one A, never a loop. Any change to the bag opens it again, so it is not a wall forever. The walk never steps into a ball now, so the 600-frame block never learns one.
- The record is not saved. A restart costs at most one more press.

How today's code passes 6F at all: by luck. In the 6 runs on main that reached 7F, the player stood at (6,7) above the ball and an errand pressed A at it. Five times the chat errand (a 15% roll per check, `policies/errands.py:241-275`) faced the ball as it would a person, after the walk had found no route (3 runs), explored (1) or opened a menu (1) there. Once a Collector "investigate a nearby item" detour (`:212-235`) walked to it and picked it up. With a full bag the detour skips the ball, and the chat presses once and never tries that key again, so the walk stands at a wall until the gate stops it.

Gen II: no. `gen2/navigation.py:216-217` blocks every visible object and every remembered one, with no sprite left out, and drops an object whose event hides it (`:148-152`). `gen2/policy/navigation.py` leaves no sprite out either.

## 2. Movement held by the game

Today a step counts unless the player is in battle, off the overworld, or held by one of two reads: wStatusFlags7 bit 3 or a D-pad bit in wJoyIgnore (`policies/strategic.py:721-727`).

The fix is one function, `movement_ignored(memory)` in `pokecore.gen1`. It names the state that makes the game ignore the D-pad now, or returns None. Each state is a branch of pokered's overworld loop or joypad read, and each gets a test.

| State | Read | pokered source |
|---|---|---|
| A scene ignores the D-pad | wJoyIgnore & $F0 | engine/joypad.asm:29 |
| Every button dropped | wStatusFlags5 bit 5 | engine/joypad.asm:23 |
| Simulated pad | wStatusFlags5 bit 7 | home/overworld.asm:68 |
| A trainer engaging | wStatusFlags7 bit 3 | home/trainers.asm:141 |
| A battle about to start | wCurOpponent not 0 | home/overworld.asm:64 |
| Safari game over | wSafariZoneGameOver | home/overworld.asm:54 |
| Warp from a map script | wStatusFlags3 bit 3 | home/overworld.asm:58 |
| Fly or dungeon warp | wStatusFlags6 bit 3 or 4 | home/overworld.asm:62 |
| The walking partner's scripted walk (Yellow) | wSpritePlayerStateData1PictureID not 1 | home/reset_player_sprite.asm, pokeyellow's partner movement code |

The scripted walk row came after the Yellow rerun (section 5, item 6). A Yellow map script, the Fan Club's among them, can run the walking partner's scripted walk in place of the overworld loop. The walk swaps the player's sprite slot with the partner's as it starts and swaps them back as it ends, so in between the player's slot holds the partner's picture id. Only ResetPlayerSpriteData writes the player's id, 1. Bike and surf change the graphics, not the id. In one replay each, the slot held 1 at all 19,205 Red decisions and at all but 6 of 13,093 Yellow ones, the 6 at the Fan Club door.

The Tower fight setup rows had wStatusFlags7 bit 4 and wCurOpponent set, with bit 3 and joy-ignore clear. Bit 4 alone holds nothing. With wCurOpponent set, the loop jumps to the battle before it reads the pad. The read is wCurOpponent.

Covered by a row above, with no read of their own: a door step-out and NPC walk scripts set joy-ignore and the simulated pad (`engine/overworld/auto_movement.asm:6-16`, `:84-96`), and a ledge hop sets joy-ignore (`engine/overworld/ledges.asm:42-43`). Spinning tiles already wait at `policies/strategic.py:716`. Not a hold: wStatusFlags5 bit 2 (A only) and wMovementFlags bit 6 (the sprite check only).

Gen II: yes. `gen2/policy/__init__.py:365` passes `script_running`, bit 2 of wScriptFlags (pokecore `gen2/state.py:230-235`). pokecrystal clears that bit while a script waits on a movement or a delay (`engine/overworld/scripting.asm:30-55`), as when a trainer walks up. wScriptRunning stays set until the script ends (`:2259`, `:2309`), and PlayerEvents reads no input while it is set (`engine/overworld/events.asm:244-246`). A step tried in that window blocks a tile for 180 frames. pokecore's `walking()` already reads both (`gen2/state.py:282`). wJoypadDisable and auto input are set only in battle, menus and boot. Fixed after the Yellow trace (section 5) with the same shape: `gen2.state.movement_ignored(memory, version)` names a script command running or a script waiting, and the policy passes it to the navigator.

## 3. Measurement

The gate stop and its limits stay as they are. Section 5's fixes were measured against main a55b398f on the same 23 seeds (7 to 29): hosted Red and Blue and red, blue and yellow badges_4 for 432,000 frames with the stop on, and the three hosted Gen II saves to the Azalea rival for 216,000 frames. Stand-downs other than Yellow's boss_guard row (section 4) went from 18 to 4: hosted Red 2 to 1, hosted Blue 2 to 0, blue/badges_4 8 to 1, yellow/badges_4 6 to 2, red/badges_4 0 both. Runs reaching 7F stayed 23, 17, 8 and 23 on hosted Red, hosted Blue, red and blue. Yellow went from 1 to 0. Median frames to 7F: hosted Red 242,914 to 250,785 (1 run faster, 4 slower, 18 the same, which is churn), hosted Blue 318,150 both, blue/badges_4 181,449 to 173,470. The 69 Gen II runs were identical frame for frame. These numbers include the text box read, which left the second bundle before it shipped (section 5, item 1).

## 4. Open, not fixed

1. Two Yellow rows with nothing on any tile ahead and every hold flag 0. Gone after section 5: main has 3 such rows in the rerun, the second bundle 0.
2. Blue seed 14, stopped on route:train_soul:26. Gone: the run reaches 7F at the same frame with no stand-down, as do the six other blue/badges_4 seeds that stood down on train_soul.
3. A full bag, nothing to sell and no stack used up: the 6F ball stays shut and the story goal waits with no owner. Seen 0 times. No rerun waited at the ball.
4. Not traced, from the rerun. Yellow stands down once on route:boss_guard:202:24,14 in every run on main and on the bundle, a trainer on the target tile. The bundle adds one route:guard_drink row (blue/badges_4 seed 25, which reaches 7F 210,838 frames sooner than on main) and one route:hideout row (yellow/badges_4 seed 22). Yellow seed 18 has one fuji row on map 67 whose aimed tile holds a walking townsperson on its own spot.
5. Gen II walk under a hold. Closed: no measured case, probe of 8 runs, 2026-12-06. The stranded count and its no-route (`gen2/policy/navigation.py:172-175`), the stuck mode (`:182-184`) and region failures (`gen2/navigation.py:405`) read no hold. The talk branch (`gen2/policy/__init__.py:413`) takes every decision with wScriptRunning set or a text box open, so only bit 2 alone with no text box reaches the walk, as while a phone call rings. The probe replayed the 8 Gen II seed runs of the 2026-12-05 gate that stood down on a route, 108,000 frames each. All 8 came back frame for frame with their 14 stand-downs. Of 29,871 decisions, 26,629 were held, in 344 spans, and 0 reached the walk. All 14 no-routes came with no hold. Region failures 0, back-outs 0. A fix waits for a measured case, in the Gen I shape: wait, and touch no counter.
6. Gen II level 2 rescue presses A at random. A back-out at level 2 mixes A and directions in from a sequence seeded by the recovery count (`gen2/policy/__init__.py:232-234`), so a press can answer a prompt. Open: the 2026-12-05 gate has 0 back-outs on every Gen II seed, and the hosted logs hold 1,925 level 2 lines in 5 adventures, all from 2026-11-07 to 2026-11-15, 1,912 of them from one adventure on 11-14 and 11-15, and none since.
7. Gen II signs. The Gen II data bundle holds no bg_events, so nothing in Gen II reads where a sign stands. Open, with no data format change until a case is measured.

## 5. The Yellow rows, traced

Open item 1 above. Three Yellow rows were traced frame by frame. Each was an A press that talked to the walking partner: twice a curiosity detour pressed at the tile its townsperson had walked off, and the partner had stepped onto it. Once the recovery A (`policies/strategic.py:2195-2197`) faced the partner. The partner's text held the player about 270 frames with every read in section 2 clear, each step tried then counted, and the walk found no route 140 to 180 frames after the A.

1. A text box holds the player. DisplayTextIDInit sets wFontLoaded bit 0 before any person's or sign's text, the start menu or the walking partner's text, and CloseTextDisplay clears it as the box closes (engine/menus/display_text_id_init.asm:34, home/text_script.asm:131). In 60 D-pad tests with the bit set the player never moved. The read is not in this bundle. With it, yellow/badges_4 wasted 2.51 points more than main a55b398f on the 23 paired seeds, over the gate's 1.0 limit, most of it on seeds 8 and 25. So a step counted as a wall there was doing useful work, and that cause is traced before the read comes back.
2. The partner is no wall. pokeyellow's `CollisionCheckOnLand` (home/overworld.asm:1237-1249) lets a step pass through the following partner once wPikachuCollisionCounter runs out, and only a turn sets it, to 8 frames (`:189`). Its tile is not added to the occupied set, where it would close the tile behind the player on every route.
3. A curiosity detour reads its townsperson's tile once, when it picks them (`policies/errands.py:211-220`). Before the A it reads the live tile again, and if a townsperson who walks about stands off the tile it faces, the detour ends with no press.
4. Gen II steps tried while a script waits count no failure (section 2, Gen II).
5. In the rerun, with item 1, the three no_timed rows next to a walking townsperson (yellow/badges_4 seeds 19 and 26 on map 141, seed 22 in Lavender) are gone, and no stand-down comes from the partner.
6. The walking partner's scripted walk holds the player. It is a row of section 2. In 24 D-pad tests at the 6 Yellow decisions where the player's slot held another picture id, none moved.
7. With a target on the current map, the explorer takes no step off that map (`Navigator.explore`). Held at the Fan Club door with up, left and right counted as failures, it took the exit mat out of the room that held its target.
