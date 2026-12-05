# Ending every hold

Status: approved 2026-12-04 and built: the rule of section 3 and the owner view of section 5. Every `file:line` for what runs today is on main at bb578a83, from before the build. Those in sections 3 and 4 and in the paragraphs after the table of section 5 that name the build's own code are at the build's head.

A hold is the ladder's last rung for a stretch that reloads cannot end: the run stops reloading and waits, logged once as "not reloading again" (`emulator.py:701-711`, `gen2/emulator.py:818-828`). Today nothing ends a hold but progress or a person. This note gives every hold one fixed grace period of played frames, after which the existing ladder tries once more.

## 1. The count

Read only, all hosted stores and worker logs, up to 2026-12-04. Two runs held, and no hold ended by itself:

1. **Route 22**, a live Red adventure: one hold of 45.6 hours (below).
2. **A live Gen II adventure**, 2026-10-31 22:14Z to 2026-11-07 19:42Z: 165.5 real hours with no journal row but `stall` rows. It held 23 times, 149.8 hours in all, the longest 44.9 hours. Each hold was "stuck and 12 reloads did not help". The ladder of that time kept its hold in memory, so every worker restart cleared it. After every restart the run was stuck again at once, and 12 reloads later it held again. The deploy that carried #324 released it, and progress came 3 minutes later. Its game time is not on record: the in-game clock sat at its 999:59:59 cap, and progress rows with frames start on 2026-11-11.

Three more stretches reached the cap of 12 reloads and never held. At the next guard trip the ladder tries a give-up before a hold, and holds only when there is nothing to give up (`runtime/supervision.py:318-324`):

| Stretch | Goal | After reload 12 | Played frames to progress |
|---|---|---|---|
| 1 | train | no guard trip before progress | 195,446 |
| 2 | rematch | gave up at the next guard trip | 198,341 |
| 3 | rematch | gave up at the next guard trip | 170,936 |

The repeat hold, a hold after a battle reload that changed nothing, exists only since #882 (bb578a83), so none is measured yet. Every hold on record lasted until a person or a fix ended it.

Route 22 in detail:

| | |
|---|---|
| Where | a live Red adventure, the Route 22 rival battle |
| Held | 2026-11-13 04:11Z to 2026-11-15 01:48Z, 45.6 hours |
| Game time | about 696 million frames, about 3,200 game hours with no progress |
| Alerts | 10 stall alerts: one 32 minutes in, one every 6 hours, two after restarts |
| Worker restarts | 4, and none released it, since the ladder keeps its state through a restart |
| Released by | an owner restart. Progress came back 4 seconds later |

## 2. Why a battle does not end

A battle ends only through turns: a blackout to the last Center, a win, a run from a wild battle, a catch. A held battle is one where no turn leads to any of them.

| Class | Turns | Example |
|---|---|---|
| Turns that hurt nobody | go on | Gen I: a team with nothing that touches the Gastly line, against a foe that hurts nobody (`battle-never-ends.md` section 2.2). A lone frozen member against Lorelei's Dewgong, which only rests against Poison (`policies/battle.py:73-80`), and freeze never counts down (`policies/battle.py:107-114`) |
| Healing that outpaces damage | go on | Gen II: two level 100 Shuckle with Leftovers. A critical Struggle and its recoil take less than the 12 HP each regains a turn, so Struggle ends nothing (review finding 6) |
| Wrong read | stop | the driver presses for a screen that is not up |
| A menu the driver cannot leave | stop | |
| Frozen game | stop | Route 22 |

Route 22 was a frozen game, not a wrong read. A patched cartridge's rival table gave the rival an empty party, and the game hung in its own party lookup before any move menu: an empty foe party, a level 147 foe and a blank text box. The driver read that right, and no press could move it. #591 fixed the table.

So a hold whose turns go on does not always end in a blackout. The first two classes go on for as long as the game runs. Tower 4F is no evidence either way: it blacked out 17,160 frames in, under the 900 second battle timeout, so it never reached a hold.

## 3. The rule: one grace period per hold

1. **Start.** At a HOLD rung with no deadline running, the ladder sets one: the PlayClock's frames plus 216,000 played frames (one game hour). No hold on record ended by itself, so none sets the number (section 1). Its basis: with the guard timeout that reads it (item 3), the first retry comes 270,000 played frames (75 game minutes) after the hold starts. The quiet stall alert needs 120 game minutes and 15 real minutes since the last progress (`config.py:45-46`, `stalls.py:85-92`), and at the hosted speed of about 2,000 to 4,240 frames a real second the retry comes 1 to 2 real minutes in, well before that alert. A wrong firing costs one ordinary reload (below). The build PR lists the played frames of every hosted hold since the bb578a83 deploy, and raises the number if any ended by itself past 216,000. It is kept with the ladder's record in the adventure's database (`runtime/supervision.py:520-524`), outside any save, and the PlayClock never goes back with a save (`play_clock.py:1`). So a reload, a rewind or a worker restart neither moves it nor clears it.
2. **Cancel.** The deadline goes on progress (`runtime/supervision.py:481-483`), on a give-up (`runtime/supervision.py:300-304`), on a League call-off (`runtime/supervision.py:456-457`), and when the held battle ends (`runtime/supervision.py:484-488`). The battle clock already clears at the battle's end in both games (`emulator.py:557-560`, `gen2/emulator.py:662-664`), and the deadline clears there too. A hold outside a battle, a cap or a loop, needs no battle and keeps only the first three. A counted reload or park also leaves the held battle, so it clears the deadline. A deadline belongs to the battle of the hold that set it: a hold in another battle starts its own.
3. **Expiry.** The ladder reads the deadline when a guard next asks it, which a hold does at every guard timeout, since it restarts the guard clocks (`emulator.py:709`): 54,000 frames for a battle (`config.py:43`). Past the deadline, and still in the held battle, it clears the deadline and gives one reload rung in place of the HOLD. The rung goes through today's reload path: the same save pick (`_reload_saves`), with the entry save inside the League even at the cap of 12, the League call-off first, the same barrier checks and the same loads. Nothing new is loaded. The rung does not raise the reload count, so no third-reload report fires again.
4. **After.** If a save loaded and the battle comes back, the repeat rule holds again (`runtime/supervision.py:314`) and a full new grace period starts. If no save loaded, the live game plays on (the claim 1 fix, section 7) and the next HOLD starts a full new grace period too.
5. **One actor per pass.** The stall watch's in-place reload (`runtime/emulator.py:529-530`) runs at the end of the same guard pass (`emulator.py:804`, `gen2/emulator.py:954`). In a pass where the expiry gave its reload, the in-place reload stays due and runs on the next pass.

What a wrong firing costs, on a hold that would have ended by itself after more than one game hour: the activity since the save the ladder picks, through the barrier checks that today's reloads already apply. A fight that is still spending PP, throwing balls or meeting new foes when the deadline passes is reloaded once.

## 4. What it guarantees

- No hold lasts past one grace period without another attempt. Counted in played frames, the bound is 216,000 plus one guard timeout, 270,000 frames (75 game minutes) for a battle. It holds across worker restarts, since the deadline and the PlayClock live outside every save. Both workers write the clock at each autosave, in a held battle too, so a restart replays at most the frames since the last one (`AUTOSAVE_SECONDS`, 18,000 frames). A crash after manual play can add at most the manual frames since the last clock write to the wait, since the deadline moved back by them is kept at the next reading and the clock that counted them only at the next autosave. Each manual frame adds to the wait at most once, so no crash adds frames the run played on its own.
- A paused game, a manual game or a trade spends none of it: the guards stand aside then (`emulator.py:1043-1046`). A paused game or a trade plays no frames. A person playing does, and each moves the deadline back by one (`runtime/emulator.py:280-281`).

What it does not guarantee:

- That the battle ends. A frozen game, or any cause that lives in the cartridge or the save, comes back after every attempt. Each round costs the walk back, one battle timeout and one grace period. Only a fix gets past it, as #591 got past Route 22 and the deploy of #324 got past the Gen II hold.
- That the two stalemates in section 2 end. Each attempt replays them.
- That nothing is lost. Each attempt is an ordinary reload, with today's barrier checks.

## 5. What the owner sees

Two additions, nothing else:

1. **The stalled status names the battle.** The ladder's record keeps the held battle's kind (trainer or wild) and place with the deadline. The worker's status (`runtime/supervision.py:500-518`) carries them, and the watchdog's stalled message (`app/watchdog.py:551-553`) adds "held in a trainer battle at Route 22". Today neither names the battle.
2. **One journal row per held battle.** At the HOLD that starts a deadline, a `stall` row: the kind, the place, and that the run tries again after one game hour. The record keeps the last battle that got a row, so the rounds of one battle add no more rows. Progress clears it. The battle is kept only once the row is written, so a write that fails is tried again at the next hold.

The rows and alerts a hold or its rounds can repeat, checked against review finding 7:

| Row or alert | Where | Today | With the grace period |
|---|---|---|---|
| "Gave up on" `stall` row | `emulator.py:669-671`, `gen2/emulator.py:739-741` | at a give-up, which ends a stretch before any hold | same |
| "not reloading again" log, `repeat` capture | `emulator.py:701-708`, `gen2/emulator.py:818-828` | once per stretch. `first` is true only while `exhausted` was false (`runtime/supervision.py:326`) | same. An expiry keeps `exhausted`, so later holds log nothing |
| Third-reload "Stuck?" row | `emulator.py:719-721`, `gen2/emulator.py:834-839,877-878` | once per stretch, at reload 3 (`runtime/supervision.py:336`) | same. The expiry rung does not count |
| Quiet "Stuck?" row and push | `runtime/emulator.py:518-528`, `stalls.py:85-92` | after 120 game minutes and 15 real minutes, then every 6 real hours until progress. A restart starts the clock again | same. A replay after a reload is no progress (`emulator.py:481-490`) |
| Quiet capture and in-place reload | `runtime/emulator.py:514-517,529-530`, `stalls.py:94-100` | once per quiet stretch | same, and never in an expiry's pass |
| `plan` row `reload:<why>` | `emulator.py:722`, `gen2/emulator.py:853`, `progress_events.py:130-135` | one per reload, none while held | one per round, at most one per 270,000 played frames |
| Stall bundle folders | `config.py:49`, `checkpoints.py:362` | newest 5 kept, each one's row stays (`store.py:525-529`) | same |
| Watchdog "stalled" alert | `app/watchdog.py:545-553,621-645` | once per open problem, and a recovery notice | names the battle |
| Same-place alarm | `app/progress_sweep.py:43-46,107` | two `stall` rows at one place in 3,600 real seconds | the new row counts, once per held battle. A hold is the recovery failing there, which this alarm is for |

What bounds them: the quiet row runs at 4 a real day for the life of the fault, the `plan` row at one per round, and the rest once per stretch or once per held battle. Journal rows are never pruned by default (`config.py:66`, `store.py:531-533`), so a fault left for days grows the journal by those rates.

One effect the build fixes: a round whose reload goes back before an area's first entry writes that area's row again, since Red, Blue and Yellow restore the areas seen from the save (`emulator.py:364`, `events.py:267-271`). Before the League, the sweep reads the newest area row as progress (`app/progress_sweep.py:104-107`), so rounds can keep the watchdog's stalled alert quiet. The quiet "Stuck?" row does not move, so the owner still hears every 6 hours. The build does not leave this to watching: a round's replayed area row must not read as progress to the sweep, fixed where it is cheapest and shipped with a failing test.

A replayed catch is no progress either. The sweep credits a new Pokédex entry at the game's first `dex` row for that species (`app/progress_sweep.py:122-127`), and a replayed catch, hatch or evolution has an older one. Each game writes that row in the transaction of the entry that raised the owned count (`store.py:133-135`, `progress_events.py:87-89`): Red, Blue and Yellow from an evolution, a catch or an obtain (`events.py:150,163,167`), Gold, Silver and Crystal from every new owned species (`gen2/emulator.py:583-585`, `gen2/journal.py:49-50`). What is left: `dex` rows start with #462 (2026-11-10), so a game from before then can credit a replay once per species it first owned before then, at that species' first replay. The Bug-Catching Contest gap is closed. The cartridge sets the owned flag at the catch, before its contest branch, so `gen2/emulator.py:583-585` writes the row at the next reading, not when the contest ends.

The report button (`goal-system.md` section 9) is not built. When it is, it attaches the filtered report, never the raw capture's `.state` files.

## 6. Not built

### The rewind to the save from before the stretch, with a doubling backoff

The first version of this note ended every hold after a backoff of 60,000 frames, doubling per hold up to 480,000, by loading `before-stall.state`. Cut, for these reasons:

1. That save has no age bound, no check that it is the same game and no check that it is out of a battle (review findings 1 and 2).
2. A rewind to it can drop a catch of a species already owned, a purchase or a League win, which nothing in the ladder resets (finding 3).
3. Measured benefit zero. Of the two runs that held, Route 22 was a frozen game that no reload gets past, and the Gen II run came back after 23 restarts and every reload between them until a code fix. The 3 other capped stretches ended by a give-up or by progress before any hold.

This is rule A again: a step that acts where holds end anyway and cannot act where they last.

### Rule A as a last step

Rule A steers a loss when nobody can hurt the foe and the foe can hurt someone. After a confirmed repeat hold:

- Where it can act, the hold already ends in a blackout. Rule A only brings it sooner.
- Where holds last days, it cannot act. A stalemate has no loss to steer, and a wrong read, a stuck menu or a frozen game has no move choice. Route 22 had no move menu.

Astra's five cases (`battle-never-ends.md` section 2.4) at that step:

| Case | At the last step |
|---|---|
| 1. Struggle hurts once PP is gone | a slow win becomes a blackout |
| 2. Switching back or spending an item | a loop that rule A makes itself |
| 3. A pending hit thrown away | a slow win becomes a blackout |
| 4. The foe's Metronome or Conversion | a slow win becomes a blackout |
| 5. A ranking that reads status | a loop that rule A makes itself |

Kept cut. As a last step it ends no long hold and keeps two loops and three wrong steers.

## 7. Two claims about main

The review made two claims about main beyond this note.

1. **A Gen II reload with every save refused boots the cartridge.** Real (`gen2/emulator.py:852-894`). The class is wider: a reload that restored nothing must never wipe a game in progress. A power-cycle boots blank battery RAM in both games, which is a new game. Fixed in #888 with a failing test: the live game is kept and plays on, the outcome is logged as an error, and only a game still in its intro power-cycles. Neither log line has appeared in any hosted adventure's logs.
2. **A Red, Blue or Yellow named load accepts raw bytes with no sidecar.** Kept by design. It would matter only if an adventure kept its saves while its cartridge changed. An owner restart powers on the same cartridge (`runtime/emulator.py:379-389`), so the named saves it keeps are that cartridge's. Refusing them would refuse 2,110 rewind targets to guard a case with no known way in.
