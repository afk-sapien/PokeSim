# Changelog

## 0.7.7

- Publish the 0.7.6 changes below. 0.7.6 was tagged but not published, because its macOS and Windows test jobs failed, and 0.7.7 changes nothing in the application.
- For contributors, every push to `main` runs the full platform matrix, so a platform failure shows on the commit that caused it and not first on a release tag. The tests of Linux-only host tools skip on other systems through one `linux_host` marker, and every text file the tests open names its encoding, which a guard test checks in `pokesim`, `tools` and the tests. The map audit's 60-second story bound is judged on Linux, where pull requests run it, since a macOS Intel runner took 33 to 63 seconds on the same code.

## 0.7.6

- Move to PyBoy RS 0.2.0. It follows real hardware timing, so the same presses from the same save play out differently than under 0.1.9. The emulator alone runs 6.8% faster on a deep Red save, 7.6% on a deep Gold save and 4.6% on a deep Crystal save. An 8-adventure library played from its newest backup for 30 minutes kept all 8 adventures running with no restart or error, and all 8 newest checkpoints were in the new format. pokecore moves to 0.13.0, which asks for PyBoy RS 0.2 or later and below 0.3.
- Ride the Bicycle in all six games wherever the game allows, once the run has one and 20 rideable steps lie ahead. Red, Blue and Yellow fetch the Bike Voucher and then the Bicycle. Gold, Silver and Crystal borrow it when the story's walk reaches Goldenrod City, after any errand under way, and register it to SELECT, since using it from the pack cost about 1,070 frames a mount. Cycling Road stays closed. On deep saves, 9 trips across Kanto took 4.7% fewer frames in Red, and 8 trips across Johto took 14.6% fewer walking frames in Gold and 20.2% fewer in Crystal. A rider gets off before a boulder push, so a Red rematch walk that never reached Victory Road 2F now reaches the Hall of Fame at game minute 41.
- Press in a battle as soon as the game waits for a button, in all six games, instead of after a fixed gap. Over 40 saved training battles each, the median battle took 1,466 frames instead of 1,749.5 in Gold and 1,793.5 instead of 2,074 in Red, with no wrong pick or lost press. Over four paired runs of 1,000,000 frames on deep saves, the trainee gained 142.9 experience per 1,000 training frames instead of 103.5 in Red, and 196.2 instead of 167.5 in Gold. Battle animations stay on.
- Train Gold, Silver and Crystal teams faster in the postgame. The training walk heals and picks its lead by the members that can fight where it trains. On a deep Gold save the trainee gained 37,246 experience an hour instead of 24,049, and heal walks fell from 3.11 to 0.89 an hour. Training under a goal that waits for the clock fights wild battles again. Over 1,000,000 frames of a deep Gold save the trainee gained 113,820 and 105,132 experience on two runs instead of 46,068 and 25,715, and battles with no experience fell from 103 to 3. A training map past a tree or water opens only once the party knows Cut or Surf. A Gold run that lost to the rival in Azalea Town had the Hive Badge and no Cut, planned training past the tree in Ilex Forest, and wandered until the stall check fired.
- Revive a fainted fighter in a Red, Blue or Yellow trainer battle once no other fighter stands, and switch to the partner that hurts the foe most when the one out cannot hurt it. Over 10 paired postgame runs, Blue won 10 League attempts instead of 6, and blacked out holding a Revive in 1 of 10 losses instead of 13 of 14. Over 10 paired runs of 1,000,000 frames, Yellow won the League 20 times instead of 13, and party members fainted to Agatha's Gengar 97 times instead of 165.
- Pick up a TM still lying in a ball on the map after the Hall of Fame when its move would help a party member, in all six games, before buying one. Over 30 paired Red, Blue and Yellow runs, League wins rose from 17 to 20 and new Pokédex entries from 232 to 302, and Earthquake was taught on all 10 Yellow runs. The S.S. Anne's balls count as gone once the ship sails. Silver taught Earthquake and Rest on all 10 runs and Crystal taught Rest and Swift, though the fetch comes out of training, so Silver's party ended 8.0 levels lower in the window. Gold, Silver and Crystal wait out an ice slide before the next press, so the fetch through Silver's Ice Path took 30.8k frames instead of 72.6k.
- Score Night Shade as the level damage it deals, and save for a better TM for the same partner and move slot when one more League win would pay for it. A Red, Blue or Yellow League win pays 29,799. A TM bought for 10,000 had taught Psywave over Confuse Ray to a Haunter in Yellow. Yellow's Pikachu, which refuses the Thunder Stone, now trains as if fully evolved instead of waiting for a Raichu that never comes, and the dashboard no longer offers Raichu for it.
- Fly in the Red, Blue and Yellow postgame. After the League the run fetches HM02 from the Route 16 house and teaches it to a member for whom Fly costs no battle move, never to a League battler. It flies to a visited town when the walk from there is shorter by more than a flight costs, priced at 24 steps. On two deep Red saves a League win after the first took 75,876 and 76,022 frames on average instead of 154,822 and 144,407, since each one flies from Pallet Town to Indigo Plateau and walks no Victory Road.
- Keep Red, Blue and Yellow money for the League. The Indigo Plateau lobby stocks the League kit only for a walk into the League, not for a PC or heal visit, and buys the kit before any ball. Over 30 paired runs, balls bought at the lobby fell from 74 to 0, and the money carried to Lorelei's door rose from 2,950 to 6,481 on average. Porygon's coin purchase no longer takes the purse under the rematch floor, and over 30 paired runs new Pokédex entries rose from 232 to 275 and lobby restocks fell from 27 to 16. Gold, Silver and Crystal rank the League kit ahead of Ultra Balls before the first Hall of Fame, and Silver bought 85 Ultra Balls instead of 120.
- Plan a Red, Blue or Yellow restock only to a shop a walk reaches, and never cross Victory Road to shop. A Blue run held a restock for 50 game minutes on its way south through Victory Road, whose boulder puzzles open only from the south. A restock with no medicine or no balls ends at an ordinary mart, and a full bag sells its cheapest entry to make room. Every trip south takes Victory Road's ladders, since a trip to the Celadon counter dropped through the third floor's hole and found no way on from the second.
- Store a spent key item in the PC when a wanted item or a gift meets a full Red, Blue or Yellow bag: the S.S. Ticket, the Lift Key, the Secret Key, the Card Key once Lapras is owned, and the Poké Flute once no Snorlax can walk back. Nothing is tossed. The Fishing Gurus' rods, the Museum's Old Amber, the Coin Case and the fossil return now come with a full bag.
- Open field moves with any party nickname. A nickname with the 'l tile stopped every field move with "POKéMON did not open the expected menu" in all six games, and the player tried the same move for hours. In Red, Blue and Yellow, a wild battle no longer writes into a stored Pokémon's nickname. After a catch or gift with a full party the game leaves a box level in the wild enemy's party slot, and an enemy Metronome or Mirror Move, or a thaw, wrote through it into the current box. A damaged party nickname is now repaired whenever the party changes, not only at a load.
- Keep Red, Blue and Yellow projects going when a route closes for a moment. An empty plan is drawn again once a blocked move is free, where a postgame Red run walked in and out of dead ends on Route 13 for hours. A project is kept when only a short timed block closes its route, where a League rematch was given up from the Game Corner prize room. A project's route starts over at a blackout, and a Red replay that loses to Agatha now reaches the Champion on 20 of 20 starts instead of 8 of 20. A detour no longer steps back to the tile it just left, which on a Route 22 ledge had given a League rematch up. After a story loss the run also trains on the last won boss's ground, where a Red run that lost to Giovanni in the Rocket Hideout trained only toward Koga's Route 15, which no route reached. A story step after a loss now trains for that loss too, so a Red run's back and forth on the Rocket Hideout lift fell from 51,206 to 9,806 frames.
- Fix smaller Red, Blue and Yellow stalls. The run gets the Coin Case from the Celadon diner man who gives it, where it spent about 10,000 frames at the wrong one. A door square is entered only while facing its carpet, as the game does. The link cable help in the Celadon Mansion roof house and the Viridian school blackboard close with B, where a Red run pressed A for hours. A hunt throws a ball at a capture it keeps when every move would knock it out, where a level 100 Vileplume knocked out all 26 Geodude it meant to catch on Mt. Moon B2F in 35 game minutes. The League lead is picked against the next Elite Four member, a party with no attacking move is never sent to heal for PP, a partner trains in the grass of Route 23 and Viridian Forest but not in the Safari Zone, and the stronger of two twins that differ only in level goes in front.
- Fix Gold, Silver and Crystal stalls and wasted steps. A legendary that walks back after it was caught waits behind open work instead of leading upkeep as a new entry, and on a deep Gold save legendary trips fell from 4 to 0 in 3 game hours. The Exp. Share fetch takes the boxed copy that holds it, where a Silver run went back to the Cherrygrove PC for three days. Hunts use the grass the bot stands in. The Friday Lapras, contest-only species and Unown count as available. The slot the Move Deleter frees goes to Waterfall. False Swipe is never used on a Ghost, a transformed Ditto gets no Master Ball, and Guillotine no longer scores 0. The Rainbow Wing waits until the player holds the beasts. Restocking skips medicine a full Items pocket cannot take. A gift or the GS Ball no longer crashes when the autosave refuses.
- Tell twin Pokémon apart further. Twins with the same nickname but different stats get a key each and can be traded. A release request releases only the copy it names, where every copy in the family used to answer it. Gold, Silver and Crystal also check species and family wherever they find a Pokémon by trainer and DVs. A Crystal party's Rhydon and Electrode shared both, a lead swap repeated without end, and the player wandered Route 29 for hours. It now flies to Olivine City.
- Do work for a linked adventure only when it pays off. A stone evolution a linked adventure asks for goes only to a copy that could travel once evolved. On a deep Crystal save 13 of the 22 offered were of veterans that automatic trading keeps. A hunt for a linked adventure's copy opens only while its battles would keep the catch, where a deep Gold save fished Route 34 and ran from 26 of the 27 it met. A party copy a linked adventure's stone needs is no longer boxed and withdrawn in a loop. Gold, Silver and Crystal in-game trades never give away a copy set to Never trade, one a plan relies on, a shiny or a perfect-DV copy.
- Page the shiny log on Stats. It shows the newest 10 entries and a line per species with its seen and acquired counts, and "Older shinies" loads 50 more at a time. Every receipt is kept. On a deep Red save with 135 shiny receipts, the shiny part of each refresh fell from 10,521 to 2,052 bytes, and the Stats page from 13,568 to 7,659 pixels tall.
- Keep what each step reads from the Library database until the database changes, in all six games. On a deep Red save, 1,000,000 frames took 135.9 s instead of 140.2 s, 7,360 frames a second instead of 7,134, and reading the return claims once a step made it another 1.03% faster. Both ended on the same game state.
- Turn battle animations off for each adventure, in its settings or on the new adventure form, running or stopped. Off, battles skip move animations and play faster. The `BATTLE_ANIMATIONS` setting never reached a Library adventure, so every adventure played with animations on. It is now what new adventures start with. Turning animations back on in a running Red, Blue or Yellow game did nothing and now applies at once.
- Keep the save and screenshot of only the newest 1,000 repeat milestones, set by `EVENT_MILESTONE_SAVE_KEEP` and `EVENT_MILESTONE_SHOT_KEEP`, where 0 keeps all. The first of each kind stays forever: each badge, each new Pokédex entry, the first win over each trainer and the first League victory. A repeat past the cap keeps its text, and the journal shows it with no screen. Autosaves and other named saves are never touched. The deepest adventure measured held 8,279 milestone saves in 230 MB, about 180 MB of it past the cap. A long Red journal held 46,119 screenshots in 232.3 MB, and the trim cuts 32,836 of them, 136.1 MB. Each autosave clears at most 500, so a deep journal's 35,830 past the cap cleared over 72 autosaves, the longest in 98 ms, where clearing them in one autosave held the game for about 4 seconds. Expired journal entries also lose their save manifests, finished trade folders are trimmed after each release or abort, and an open journal tab no longer shows a gap after it misses more than a page.
- Count postgame training and collecting as progress, so long training no longer raises "made no progress for 60 minutes of play". Each party member's experience, a catch kept as a better copy, and a Gold, Silver or Crystal evolution that makes a copy a linked adventure wants now count. A party swap loop still alerts. At a stall's first quiet stretch, 2 game hours, the run saves the game and loads it back once, which runs the load repairs and clears stale plans and menus. A Red, Blue or Yellow stall that the last stand-down left in place now reloads an earlier save, as Gold, Silver and Crystal already did.
- Keep the library working during a backup. A page asking for a stopped adventure's view during a backup could wedge every start, stop, trade and page. Health checks now answer during a backup, where one longer than about 90 seconds marked the container unhealthy, and readiness no longer fails after 180 seconds while a backup, a migration or an import runs. A 5 GB library of 224,000 files took 146 seconds to back up, and 8 workers took 84 seconds to start. The readiness check no longer reports the adventure count. A shutdown waits for a running backup, and a failed backup leaves no partial file behind. A restore is bounded by size instead of by 100,000 entries, counting each entry as at least 4 KiB, so the default 16 GiB bound allows about 4 million entries. Creating a backup past that bound is refused before the archive is written.
- Restart a worker that is not ready at startup on the usual restart schedule: 10 seconds, then twice as long each time, up to 30 minutes. Before, it got one retry and then stayed failed until its owner pressed Start, and after a reboot a deep Red save missed the 45 second wait twice in a row. Each restart now records its reason. `docker compose exec pokesim pokesim adventures create` and the other commands inside the container failed with "[Errno 111] Connection refused" and now connect to the server's own address.
- Close access gaps in a shared library. A user the trusted proxy stops naming is signed out. Removing a grant checks ownership again. A member's watchdog list shows only adventures they can watch. A manager can change an adventure's speed, as the sharing guide says. A watcher's feed links stay under the view link. Stop sharing after two quick choices in the sharing panel no longer hits the wrong adventure. A forged ROM ZIP of 0.49 MB took 1,019 MB of memory at peak and now takes 24 MB. An invite accepted twice at once no longer leaves a second account, and an expired or revoked invite creates none. A failed write no longer deletes the previous named save.
- Trade faster in a library. A trading pass asks all adventures at once, so a pass over 8 adventures took 2.60 s instead of 7.07 s with the same picks. A refused species now waits 6 hours for the adventure that refused it, whoever the partner, and in an 8-adventure library 22 of 25 passes picked a trade instead of 0. Gold, Silver and Crystal leave an open menu before the Cable Club walk, so 60 of 60 saved states got ready instead of 55, and a preparation that stands still for 3,600 frames gives up. At 50 adventures the broker's proposals took 4,576 ms instead of 22,922 ms. Rating an offer builds only that species' line, which cut a scoring pass at 8 adventures from 112.0 ms to 43.9 ms. Two new indexes read the newest 1,000 interactions at 200 adventures in 20.64 ms instead of 350.32 ms. The managed trading page answers in 1.2 to 1.3 ms instead of 22.3 to 23.0 ms, and the PC page no longer redraws the open box when only the party changes.
- For contributors, headless runs buy and teach TMs and keep their own store rows as the application does, the ladder gate adds deep postgame rungs for all six games, CI fails on a failed pokecore test, the paired gate stage judges stalls, errors and milestones and counts a missing rung save as a problem, a scenario can set `idle_frames` before its first decision, the gate records restock, heal and PC shares and proposes paired runs for a rung that fails on waste, replays rate the PC with the cartridge they booted, and a deploy step that fails after the stop starts the old image again.

## 0.7.5

- Play Red, Blue, Yellow, Gold, Silver and Crystal faster on deep postgame saves, with the same decisions. Gen II keeps each answer it derives from the game, such as the PC rating, training projects, hunt helpers and in-game trade counts, until the memory it reads changes. Gen II rung builds copy and replace only what they change. Red, Blue and Yellow decode only the party, box and Pokédex regions that changed, as Gen II already did. On one game hour of deep saves, seed 7, on PyBoy RS 0.1.7 with the compiled route search, a game hour took 37.9 s before and 32.8 s after in Red at 17,136 hours, 54.5 s and 39.7 s in Gold at 6,873 hours, and 65.9 s and 46.9 s in Crystal at 6,680 hours. Every replay made the same decisions on the same frames.
- Move to PyBoy RS 0.1.9. On one game hour of the same deep saves it made the same decisions on the same frames as 0.1.7, and a game hour took 31.0 s against 32.9 s in Red, 38.5 s against 39.7 s in Gold and 45.5 s against 46.8 s in Crystal. pokecore moves to 0.12.4, which asks for PyBoy RS 0.1.7 or later and below 0.2.
- Light the dark caves of Gold, Silver and Crystal with Flash, so viewers see them. After the Zephyr Badge a run picks up HM05 at the top of Sprout Tower, teaches it to a partner and never to the ace, and uses Flash once on entering Dark Cave, Rock Tunnel, Silver Cave, Whirl Island or, in Gold and Silver, Mount Mortar. A game already past Violet City walks dark caves as before.
- Light Rock Tunnel with Flash in Red, Blue and Yellow. A run at three badges with a partner that can learn Flash fetches HM05 from Oak's aide in the Route 2 gate and uses Flash once in the cave. The Pokémon Center swap keeps the party's only Flash user until the run reaches Lavender Town. In fresh games a partner taught Flash was swapped out on the way, so the run walked the cave dark.
- Carry on after losing the first rival fight in Oak's Lab in Red, Blue and Yellow. The game lets the player lose it and the story goes on, but the run counted it as a loss and went to train for Brock behind the old man who blocks the road north. A fresh Red game stood in Viridian City for four game hours.
- Do not count a step tried while a Red, Blue or Yellow scene ignores the D-pad as a wall. In Yellow, Pikachu walks up to Bill each time the player enters his house, and the steps tried then blocked all four sides of the door. Three of five fresh Yellow games did not get past Rock Tunnel in 10 game hours, and now all five do.
- Fight a Gold, Silver or Crystal wild battle that a map script started instead of running from it. A Gold run kept running from the third Electrode in Team Rocket Base, which left the Electrode in place, and stayed in that room for 300 game minutes and 9 reloads. A Pokémon the run wants is still caught.
- Walk a straight run of plain tiles in Gold, Silver and Crystal as one held press instead of one press per tile. Paired runs from 16 ladder saves, new game through the first Champion, reached the same story milestones in about 5% fewer frames.
- Buy Ultra Balls past ten in Gold, Silver and Crystal only when a legendary is the current goal. A Crystal run with 17 Ultra Balls on Route 10 left for Saffron Mart, four maps away, to buy 3 more.
- Trade twin Pokémon, two with the same trainer, DVs and family, by telling them apart by nickname. Every twin was blocked from trading. Across 15 local Red, Blue and Yellow saves 70 of 2,775 Pokémon were blocked and now none are. Across 17 Gold, Silver and Crystal saves 24 of 4,624 were and now 8 are, four pairs with the same nickname. Keep, lock and withdraw settings follow the nickname, and settings saved by 0.7.4 still apply.
- For contributors, the ladder gate plays every rung on goal seeds 7, 8 and 9 and judges the three runs, a scenario plays the Gen I Flash trip to Oak's aide, `docs/architecture.md` is the runtime map, and the two emulators share their journal, PC, stall, autosave and status code in `EmulatorBase`.

## 0.7.4

- Play Red, Blue and Yellow faster. Each step now decodes the game's memory once and reads work RAM from one copy taken after the frame, instead of decoding again for each question and asking the emulator for every byte. A Red run plays about 23% more frames a second. Every Gen I replay makes the same decisions on the same frames as before.
- Play Gold, Silver and Crystal faster. The collection planner reuses its copy of the planner state while that state is unchanged, instead of copying it for every draft, which made a Gold run about 13% faster. The team key now reads only the trainer ID and DVs it needs instead of rating each Pokémon in full, and the top wild level of each map is kept until the wild table changes, which made a Gold run about 10% faster. Every Gen II replay makes the same decisions on the same frames as before.
- Move to PyBoy RS 0.1.7, whose emulator runs Red about 17% and Gold about 10% faster. Its save states and audio match 0.1.6, so adventures continue from their saves. pokecore 0.12.3 asks for PyBoy RS 0.1.7.
- Play faster at Max speed with Sound on. Above 4.5x the page is muted and no sound is sent, but the app still made sound for every frame and threw it away. It now makes none above that speed, as with Sound off.
- Keep a run's progress rows when the Library database is busy. A hosted Red, Blue or Yellow run failed a play pass with "database is locked" while a trade pass held a read and the disk was slow. The run now logs one warning and plays on, and the goal and encounter rows it could not write wait for the next pass. Any other database error still fails the pass.
- For contributors, `profile-simulation` times and stops a Gen II run and runs in audio mode again, and the unpublished native Gen I decoder is gone, so pokecore has one snapshot decoder.

## 0.7.3

- Switch a full party's PC box before the active box runs out, so a shiny or a missing entry has a slot. With six in the party a catch goes to the active box only. A postgame Gold run met a shiny Oddish with four free slots across its boxes and ran from it as "no storage space", because the switch waited until the active box was full and then went to the first box with any room. The switch now goes to the roomiest other box, and with the active box down to its last slot the run switches early when another box has two free slots or more. Until then a better copy of an owned species is not thrown at, so the last slot stays free. A shiny, a missing entry, a required catch and a legendary are still thrown at. Red, Blue and Yellow get the same rule. Gold, Silver and Crystal switch early only in the postgame collection.
- Release a trained Pokémon when a more trained copy of its species is kept. A postgame Red run with 12 full boxes caught nothing for a day, because every boxed Pokémon was kept as a floor and its PC visits had nothing to release. 85 of its 240 boxed Pokémon were kept only for being trained, 21 of them Kabutops. Such a copy now goes after every spare, and in Gold, Silver and Crystal only while the boxes are below their reserve. The most trained copy of each species, a trained shiny and a trained legendary or event copy are still never released automatically. The "PC full" alert now clears only when a box slot is free, so a Red, Blue or Yellow League loop no longer logs it after every win.
- Take the waiting Day Care egg before the Odd Egg. While a bred egg waits, the game moves the Day Care man outside on Route 34, and the gift sent the run to his empty spot inside. A Crystal run pressed A there for hours and reloaded three times. The run now takes the waiting egg first, which brings him back in. Every Gold, Silver and Crystal gift, item gifts included, now stands down after 24 presses at its spot without the gift and comes back later, so a full Items pocket can no longer hold a run at an item gift.
- Keep a free Items pocket entry for a Champion shop purchase in Gold, Silver and Crystal. A Champion on its way to buy a Max Elixir passed a mart and bought an Antidote, because the bag held no cure. The Elixir then no longer fit in the pocket, and the trip was dropped. The cure now waits while a planned purchase still needs a new entry and the cure would take it. A plan already bought, a TM and a pocket with room for both still let the cure in.
- Count a hatch, a better copy and a catch for a linked adventure as Gold, Silver or Crystal progress. A finished run raised the stall alert about once an hour between League wins while it was still catching, hatching and trading, because none of these was a new best. Red, Blue and Yellow already count any rise in the Pokémon held. A better copy is one the PC rates at least one rarity step above the rarest held copy of its species. Other catches still count nothing.
- For contributors, the stuck-scenario replay judge counts a hatch, a better copy and a catch for a linked adventure the same way, and counts each egg cycle walked, as the live check already does.

## 0.7.2

- Resume an adventure whose emulator clock passed 2^48 cycles. PyBoy RS 0.1.5 refused such a save on load as an invalid emulator state, so a run that played long enough at high speed kept writing autosaves it could not load and stopped resuming after a restart. PyBoy RS 0.1.6 moves every absolute clock back by a multiple of 2^40 at the end of any frame past 2^47 cycles, and loads an older save past 2^48 with all progress kept. A Red save moved an hour of play past the cap now opens with the same party, badges, money, Pokédex, place and play clock, plays in step with the original for 36000 frames and saves below the cap. Saves at or below 2^48 load byte for byte as before. pokecore 0.12.2 asks for PyBoy RS 0.1.6.
- Open the pages of a stopped adventure last run by 0.4. A stopped adventure's pages open its store read-only, and that path skipped the step that fills rows an older release never stored, so the pages failed with a TypeError until the adventure was started. Both paths now fill the missing rows, and the read-only open leaves the file on disk unchanged.
- For contributors, `tests/test_save_compat.py` resumes the saves of stopped adventures written by 0.4.16, 0.5.3, 0.6.2 and 0.7.0 in Red and by 0.5.3, 0.6.2 and 0.7.0 in Crystal, plus a Red save moved past the clock cap. The saves come from private cartridges, so these cases run in the local full suite and skip in CI.

## 0.7.1

- Release only spares and the owner's requests on a Gold, Silver or Crystal PC visit that starts past the box reserve. A Crystal run with a full Pokédex and 112 species wanted by linked adventures caught 196 and released 193 in about seven hours, and the app asked for help. A kept copy now goes only while the boxes are below the reserve, and a spare in any box goes before it.
- Hunt a Gold, Silver or Crystal copy that only a linked adventure needs only while the catch would not push out another kept copy. A postgame Crystal run caught and released Slowpoke, Weedle, Goldeen, Pidgeotto and Machoke twice each within an hour, and each release started the next hunt. Missing entries, plan prerequisites, Unown letters and item carriers are hunted as before.
- Let a full Gold, Silver or Crystal party release a spare holding a wanted item before a copy kept for trade. With six in the party the holder could never be withdrawn to take its item off, so each storage visit released kept commons instead and the Pokédex hunt caught them again. A Gold run with spare Snorlax holding Leftovers spent two hours at a Pokémon Center this way. The spare now goes with its item while the bag or another Pokémon keeps a copy.
- Count the room for a Gold, Silver or Crystal copy another adventure needs after the hunt's trip boxes the trainee. A Gold run with 5 free box slots switched goals about 190 times per game hour for nearly three hours, boxing a Kakuna and taking it out again.
- Keep a Gold, Silver or Crystal shiny spare until every plain spare is gone, including spares that hold items. A Crystal run released a duplicate shiny Golbat because every plain spare held an item that raised its release price above the shiny's.
- Skip a hunt target the catch battle would only run from, in all six games. A Gold hunt on Route 36 fished 17 minutes for a Lv 40 Kingler the battle left at once. Before it travels, the hunt now asks the battle's own question with the balls held and the party healed, and picks another target when the answer is to run. The answer is worked out again each time, so a better ball, a new member or a new move brings the target back. One-time encounters, Snorlax, the legendaries and the Power Plant's Electrodes are never skipped.
- Run from other wild battles on a Gold, Silver or Crystal trip to Lugia, Ho-Oh or Suicune, as Red, Blue and Yellow legendary trips already do. A Crystal trip back to Lugia spent its lead's strong attacks on Route 41 and the Whirl Islands, walked back to the Cianwood Pokémon Center and never reached Lugia. The legendary is still caught, a battle with no escape is still fought, and a declined Lugia return is now fled instead of knocked out.
- Leave better copies of owned species for later on a Gold, Silver or Crystal legendary trip. A better copy caught on the Whirl Islands sent the run back to the Cianwood PC to store it, through the same wild battles. Missing entries, field-move partners, shinies, Unown letters, item carriers and returned legendaries keep their own rules, and a full box or an empty ball pocket still comes first.
- Set out on a Red, Blue or Yellow legendary trip once the bag holds 10 Ultra Balls, as Gold, Silver and Crystal do. A Red run that caught Mewtwo walked from Cerulean Cave to Cinnabar to buy 1 Ultra Ball while it held 19. A prepared trip still restocks below 5, and a miss still reopens the encounter.
- Price a Gold, Silver or Crystal wait by the phone for a stone trainer's call at the 25 game minutes a call takes. It was priced as a short errand, so it won over open training and storage work and stood by a PC for most of a game hour at a time. The call rings on any walk with phone service, and the run still gets the stone.
- Never pick a move the wild Pokémon has disabled to weaken a Gold, Silver or Crystal catch. When a wild Psyduck disabled Stun Spore, the catch picked it on every turn, the game answered "Disabled!" and the battle never ended. A Crystal save that was still in that battle two and a half game hours later now catches the Psyduck 72 seconds in.
- Close a start menu left open before a Gold, Silver or Crystal trade walks to the Cable Club. Preparation pressed A on the open menu, opened the party screen, backed out and repeated until the 30 game minute deadline. A Silver adventure failed three trades in two hours this way.
- Leave a stalled game out of automatic trades once one of its trades runs out its travel deadline. A game stuck in a battle that never ended was picked for three automatic trades in under an hour, and each partner paused for nothing. Such a game now fails one automatic trade and is then left out until it makes progress again or two hours pass, and the Trading page says it looks stuck. A trade the owner chooses still runs, and a stalled game that has not missed a deadline keeps trading.
- Stop asking linked games to collect for a game that cannot trade. A game whose every offer waits in trade backoff no longer adds to the species the others hunt for, and no longer counts as a supplier when another game decides whether a store purchase can wait for a trade. A postgame Gold run hunted the same species for two game hours for a Red whose trades all timed out.
- Cap the Red, Blue and Yellow hunts for a copy another adventure needs at three searches per species, as DV hunts already are. With the boxes nearly full, the catch rule refused nearly every wild copy, so the hunt moved from place to place and came back with no end. A hunt that catches its copy counts nothing.
- Stop the Route 22 rival battle from freezing in a randomized Red or Blue with random starters. The starters option wrote the new species into Oak's Lab only, so the rival's party lookup on Route 22 ran past its table and opened a battle with an empty enemy party. Both Route 22 tables now hold the new starters, and the rival fights with the party that matches the rival's starter. pokecore 0.12.1 carries the table addresses.
- Try once more when an adventure's worker is not ready in time at app startup. After a power cut a slow host failed a start with "Worker was not ready after 45 seconds", and the adventure stayed stopped until someone started it by hand. The retry starts from a clean worker.
- End the old view link's replacement when the days field says. With accounts on, **Make a link** for an adventure made before accounts ignored the days field, and the link never expired. Both link buttons now read it, and the note under the old link says how long it stays open.
- For contributors, fail a stuck-scenario replay whose goal changes more than 120 times in any 60 game minutes. The busiest passing replay changed 84 times, and the Kakuna loop above 160 to 195 times.
- For contributors, let a Gold, Silver or Crystal scenario name its returned legendaries with a `returned` edit, and let `until` wait for a static legendary battle as `legend:<dex>`. Red, Blue and Yellow scenarios take `returned_events` and `peer_demand` edits, and `until` can wait for `event_return:<activity>` and `demand:<dex>`. The preflight summary says how many replays name an `until`.
- For contributors, key the Gen II trade evolution cache by the loaded data instead of the game name, so a test's stand-in data no longer answers for the real game later in the same worker, and add `docs/qa/multi-user-ui-checklist.md`, the browser checklist for a multi-user release pass.

## 0.7.0

- Deploy and watch a hosted app safely. `tools/deploy_host.sh` deploys only a commit with green gate checks that contains the running commit, unless `--rollback-to` is given, and never one with an older data schema than the live data. The image carries its schema as a label. It tests its cold backup with `gzip -t`, rolls back to the old image when the new one fails its health or smoke check, and keeps the 5 newest backups and their images. The alert watch hands over one "app down" alert when the host, the container or the alerts file cannot be read, and waits while a deploy holds its lock. The nightly watch runs the private-save tests at the deployed commit and checks the app with the smoke check, which works under accounts. Its systemd units live in `deploy/systemd`, run from the watch's own clone, post a failed run to ntfy and install with `tools/install_watch.sh`. The watchdog also warns when the data folder has under 10 GB free.
- Rerun the failed jobs of a failed push run on `main` once, so one flaky job does not leave a commit without green checks. `tools/flake_rate.py` reports how many runs passed only on that rerun.
- Name development builds from `main` as such. `main` is now 0.7.0.dev0, and `tools/release_version.py` accepts an `X.Y.Z.devN` version. It moves only the package version, so the installers and Compose files keep installing the published release.
- Require green checks before a change lands on `main` or a `feature/` branch. CI and the Python install workflow each end in one gate job, `ci gate` and `install gate`, that passes only when every other job passed. The branch ruleset requires both, so `feature/` branches now take changes through a pull request. Pushes to `feature/` branches run both workflows, so each commit there has its own evidence, and a documentation-only pull request runs the install checks too. The release gate requires both gates.
- Stop two linked games trading the same species back and forth. Each copy scored a small gain, and the receiver's PC released it at the next visit. Before an automatic trade, each receiver now rates the incoming Pokémon with its own PC rules, and a trade one of them would release is skipped. A Pokémon that completes a Pokédex entry is always sent. After a trade or a refusal, the same two games leave that species pair alone for 6 hours.
- Send a Gold, Silver or Crystal Pokémon to heal once its strong attacks run out, even when a weak one has PP left. A level 84 Typhlosion carried Kanto with Flamethrower and Strength, and when both were spent, 30 PP of Cut kept it from the Pokémon Center. It met Misty and Brock with Cut and Swift alone, fainted, and the weak rest of the party could not finish the battle. The heal walk now counts only attacks that hit at least half as hard as the Pokémon's strongest.

- Skip a Gold, Silver or Crystal event return or gift the PC would release. Gold caught the returning Sudowoodo and released it 11 seconds later, and took the Eevee gift only to release it. A due return or gift the PC would rate as a spare now waits for the next walking milestone, and the journal says so once. The loop guard counts a caught return or completed gift as progress only once it has stayed in the PC for a check.

- Stop League reward gifts from looping through the PC. Since PC values, a reward copy counts as a spare, so a gift that went into a box was released at the next PC visit, which made room for the next gift. A Silver run spent hours receiving and releasing Lv 5 starters. A gift the PC would release, or a copy short of the best while the boxes are nearly full, is now settled as skipped, with no gift and no save. Shiny Gen II gifts are always sent. The check rates the gift as the League reward it is. Until it was counted delivered, it rated as a traded copy, the best of its species, so most gifts were still sent. A shiny Red, Blue or Yellow gift is now always sent too. The staged gift's mark goes straight to the rating, so the PC tab never sees it.

- Let the loop guard catch Red, Blue and Yellow gift loops. A Gen I gift names the species in capitals and a release does not, so the two never paired. A reload that replays the same maps, trainers and levels no longer counts as progress, so the same save cannot be reloaded forever. The guard reads only new journal entries and is safe to ask from the web page and the game at once.

- Stop a waiting Gold, Silver or Crystal run from showing as stalled while the loop guard is tripped.

- Stop the overnight watch from marking main-page alerts as seen. Without an alert command, `tools/alert_watch.py` now only prints them, so the timer still hands each one over.

- Ask for help when a run loops. The same Pokémon received and released 6 times, or the same save reloaded 6 times, since the last real progress (a badge, catch, evolution, League win, trainer, level or new map) now shows "The run is caught in a loop" on the main page, and the run stops gifts and reloads until it makes progress.

- Back off the whole game after a trade times out on the way to the Cable Club, as a full PC already does. A stuck run used to be picked for trade after trade, once per Pokémon it offered.

- Repair a Red, Blue or Yellow party nickname that holds a text command byte, when a save loads and when a trade ends. A traded name with a damaged ending drew differently from its bytes, so the party menu never matched and the run could not heal, use Surf or switch.

- Write the problems the main page shows to `watchdog-problems.json` in the data directory, so a host can watch them. `tools/alert_watch.sh` runs a command once per new problem.

- Stop Red, Blue and Yellow runs from reloading forever when reloads do not help. After 12 reloads in a row without progress, the watchdog gives up the stuck collection project for a while, journals "Gave up on" that goal and lets the next goal run, as Gold, Silver and Crystal already do. A story goal has no project to give up, so the run stops reloading, says so once in the log and shows as stalled.

- Give every stored Pokémon a PC value and release the cheapest first, in all six games. A Pokémon's popup on the PC page shows its value, what it is made of and whether it is a spare, kept for a plan or never released. The next five to go carry a mark on their cards. A legendary or one-time event Pokémon, such as a second Mew or Ho-Oh, counts 200, as much as a trained Lv 100 spare, and still goes before any shiny. Ordinary gifts count 80. Keep-locked Pokémon, the best or only copy of a species, the party and eggs are never released automatically. **Release at next PC visit** puts a Pokémon first in the queue, and an only copy asks for its name first. The **Release order** select can favor shiny or DV copies. Visits take the cheapest box by box, so a visit can run longer but costs less per freed slot. The journal names the value of each released Pokémon, and a PC with nothing left to release says so once on the PC page and in the journal. The API is `POST /api/pc/release` and `POST /api/pc/favor`.

- Stop Gold, Silver and Crystal runs from walking to a PC forever for room that does not exist. With a full party and every box full of Pokémon a release may not take, such as League rewards from other trainers, a gift sent the run to a PC to deposit a partner. The PC had no room, so the run turned it off and walked back, through every reload, for days. Gifts and the Game Corner prize partner now wait until a slot is free. The watchdog also escalates now: after 12 reloads that did not help, it blocks the stuck collection goal for a while, journals "Gave up on" that goal, and lets the next goal run.

- Say why an adventure could not start when none of its autosaves restores. The error now names each reason a save was refused, how many saves it covered and the first one, instead of only how many were tried. A worker that fails before it is ready now sends that reason to the Library, which used to show only "Worker exited before becoming ready" ([#321](https://github.com/afk-sapien/PokeSim/issues/321)).

- Add a Nicknames switch to each adventure's settings, in all six games. Off, the bot answers NO at every nickname prompt, so caught, gift and reward Pokémon keep their species names. Player and rival naming is unchanged. The switch applies at once, including while the adventure runs, through the new `PATCH /api/v1/adventures/{aid}/play` route. A saved nickname pool that leaves no names now also means no nicknames, where before the Library refused to save it. A Library that never saved a pool still uses the built-in names.

- Stop Red, Blue and Yellow DV hunts from catching Pokémon only to release them. A hunt took every species on its map, so a postgame Yellow hunting Tauros caught about 1500 owned Nidoran, Exeggcute and Cubone a day in the Safari Zone and released nearly all of them at the next Pokémon Center. A hunt now reads the wild Pokémon's DVs and catches it only when they beat every copy already held, for the target and for other species alike. Missing and shiny Pokémon are still always caught.

- Heal before a boss battle when the party is not ready, in all six games. Before a gym leader, an Elite Four member, the Champion, the Gen I rival in the League or Red, a Pokémon under half its HP, or under half the PP of the attacks it fights with, sends the party to a Pokémon Center first. Each attack's PP counts by how hard it hits, so a spent Flamethrower is not hidden by a full Strength. One approach takes at most three such trips. With no Center in reach, or the trips used, the party goes in as it stands and the journal says "Went in unready".

- Keep the image that can restore each host backup, and keep fixes on `main` from sitting outside production. `tools/deploy_host.sh` named each backup after the commit it deployed and kept that image, but the data was written by the image before it, so a backup could outlive the only image that could open it. Each backup now has a json file naming its writer image, and that image is kept. The script also lists the `main` commits a candidate lacks and refuses when one is over a day old, unless `--behind-main` is passed.

- Hold every deploy to a live soak. `tools/live_soak.py` plays a candidate and the deployed commit for two game hours each on copies of the live adventures and of post-game saves with a full PC and a League gift backlog, and fails the candidate when it releases, reloads, repeats itself or grows its journal faster than the deployed commit, makes less progress, or keeps catching for a goal without a better copy. `tools/deploy_host.sh` now refuses a commit, a rollback included, without a passing soak report. Red, Blue and Yellow League gifts are now spaced in game time, so a fast run gets the same gift rate per game hour as a slow one. The loop guard keeps its reload counts in the adventure, so a worker restart no longer forgets a save it keeps reloading, and it now pairs gifts and releases of Nidoran♀, Nidoran♂ and Mr. Mime. Stage ladder gate reports record their attempt.

- Stop DV hunts from catching a Pokémon and releasing it at the next Pokémon Center, in all six games. A hunt kept a copy whose DVs beat the best one held, but the PC valued copies by level and training, so the new Lv 5 copy was often the first to go. Copies are now judged by one rule in both places. A copy scores as its best final form would fight at Lv 100 with full stat experience, and Attack counts fully when its best physical attack beats its best special one by a quarter, not at all when the special one wins by a quarter, and half otherwise. Attacks are rated by power, accuracy and the same-type bonus, from the family's level-up moves plus the one-time TMs and the HMs the bot teaches that the form can learn, Explosion and Self-Destruct left out. Its rarity is the share of all DV combinations that score as well. A hunt catches a copy only when it is at least twice as rare as the rarest copy held, and still always catches missing and shiny Pokémon. With the boxes nearly full, a catch, a gift or a trade is also skipped when the PC visit it brings would release it or a copy rarer than it, of any species. The Gold, Silver and Crystal post-game hunt for better DVs now picks, catches and ends by this rarity instead of the DV total, and Red, Blue and Yellow value their hunts, protect rare finds from automatic trades and judge a trade's DV gain by it too. The PC releases the most common copies first, and level no longer adds to a copy's value. The party, trained Pokémon, the rarest copy, Keep-locked Pokémon, eggs and plan roles stay. A Red, Blue and Yellow PC visit now plans for every owner release request, as Gold, Silver and Crystal do. The live soak now fails a candidate that releases a new catch at its first PC visit, or releases a copy rarer than every newer copy that pushed it out. When a Red, Blue or Yellow cartridge is set but its TMs cannot be read, the PC now rates and releases nothing and the main page says why, instead of rating with the HMs alone. The live soak report now shows how many Pokémon each adventure releases at its first PC visit, and how many it catches and releases over the whole run.
- Let a Red, Blue or Yellow party of field-move holders make room for a trade. A postgame Yellow party held its strongest Pokémon, Pikachu and four Pokémon that were each the only one with Cut, Strength, Surf or Fly, so every trade that needed a boxed Pokémon failed with "No safe unprotected reserve". When no one else may go, the trade now stores the only holder of Cut, then Strength, then Surf, since the game withdraws a partner with that move from the PC when it needs one. The only holder of Fly or Flash still stays. Once the trade is released, the same PC visit deposits the received Pokémon and puts the stored holder back in the party, unless the received Pokémon is locked in the party.
- Let a Gold, Silver or Crystal party of field-move holders make room for a trade the same way. When no one else may go, the trade stores the only holder of Whirlpool, then Surf, then Waterfall, the moves the game withdraws a PC partner for. The only holder of Cut, Strength, Fly or Flash stays.
- Give each leg of a boss approach its own heal trips, in all six games. Red spent its three trips in Victory Road and went into Lorelei unready in 10 of about 25 League entries over 2 hours, though the Indigo Plateau Center is on the way. A leg now runs from the last Pokémon Center the party stepped into, so a new Center brings three fresh trips, while trips back to the same Center still stop at three. The journal now writes quiet "Healed before" and "PP heal at" rows that stay off the feed.
- Keep CI green through a GitHub release-asset outage. The pyboy-rs and pokecore wheels are release assets, and uv checked every one of those links on each sync, so a run failed even with every wheel in its cache. CI now keeps a uv cache per job, keyed on the pyboy-rs and pokecore versions and the lock file, and syncs and exports offline from it first, and goes online with 10 retries only when the cache misses. Later steps skip the sync. The Docker build retries those downloads 10 times.
- Let the live soak survive a failed download. When building a commit's environment fails on the network, as on a GitHub 504, it now tries once more offline from uv's cache and says so in its log. The lock still checks every wheel's hash.
- Stop catching Pokémon the PC lets go at its next visit, in all six games. Red caught a higher-level Tentacool with ordinary DVs over a better one it held, and Yellow a Nidorina, because a catch of an owned species still counted a higher level or a new type for the team. Now every catch of a species already owned, on the way, in the Safari Zone, on a hunt or for a returning legendary, is made only when the PC would keep it. Missing Pokémon, shinies and field-move partners are still always caught. The PC now releases only spare stored copies, never a Pokémon deposited from the party at the same visit, so Red no longer released its Lv 43 Weezing while keeping four rarer Lv 5 ones. The live soak now fails a candidate that catches a Pokémon it releases at the next visit, or releases a species' best or only copy, a Keep-locked one or a team member.
- Stop a returned legendary from coming back again and again once the PC would not keep it, in all six games. The battle refused the catch, but the return stayed open, so the plan sent the bot back and the retry timer reopened the encounter. A refused return now closes until the next walking milestone, as a caught one does.
- Stop Gold, Silver and Crystal from counting a spare as a team member when it joins the party only to give up its held item, and check every Gen II release against the PC values before it starts. A soak of Crystal withdrew five boxed spares, Kabutops, Kingler, Shellder, Goldeen and Seadra, to take their items, then released them. The PC visit counted each one as a team member for the rest of the visit, and the item release skipped the PC values. A spare the item route withdraws only to take its item is now no team member at that visit. The trainee, the League partner and any Pokémon with a role stay team members whatever their box history. Every Gen II release, from the item route, a release visit, a team change, a training partner, a trade or a Link prep, now asks the same release rule before its first press and waits when the rule refuses. The live soak judges a withdrawn spare the same way. Its obtains limit now leaves out catches kept as their species' best copy, so a full box no longer fails a long soak, and the report shows how many there were. The report also gives each catch's rarity and the rarest copy of its species held before it.
- Warn when a game goes too long without real progress, in all six games. Every few minutes the watchdog reads each running adventure's progress table and journal. In the story, a badge, a new area, a new Pokédex entry or a League win is progress, and a game is stalled after twice the slowest gap the original six games took at the same badge count, never under 3 hours. In the postgame, a League win, any Pokédex change or a level up is progress, so a trainee in Silver Cave keeps a game going, and a game is stalled after 24 hours. Experience, repeat catches and other journal entries never count, and time stopped, paused, in manual play or in a trade is left out. A stall shows on the main page and sends one ntfy alert, and the alert watch hands it over too.
- Judge each live soak catch by its own rarity. A catch now improves the PC when it is a new Pokédex entry or at least twice as rare as the rarest copy of its species held when it arrived, as the catch rule keeps it, and counts as kept while the PC holds it or a rarer copy at the end. Red's second Seel, 1 in 4 against a 1 in 2 new entry, was scored as not kept because the first catch took the credit.
- Keep the overnight watch's Gen II quality hunt check working with accounts on. It read the app's pages, so every night since accounts it got a login error and then a traceback. It now reads each adventure's files inside the container, as the alert watch does, so it needs no login in any auth mode. Empty or broken input now fails with a plain line.
- Train before another try at a boss that won, in all six games, and warn at once when a game keeps getting stuck in one place. Gold lost to Falkner again and again with a Lv 12 Chikorita and five Pokémon under Lv 6. Once Chikorita fainted, a Metapod that knows only Harden was left, Gold called the battle one that could not end, and the reload went back into it. Now a Pokémon with no damaging move, or an egg, never counts toward a readiness bar or level cap. Falkner waits for a Lv 14 fighter. A loss to a gym leader, the Elite Four, the Champion or Red raises the bar to 2 above the best fighter level that lost, up to 10 above the boss's ace, and the bar is kept across reloads. The Elite Four rooms share one bar. In Gold, Silver and Crystal a battle counts as one that cannot end only when the last Pokémon standing can heal itself, as in Red, Blue and Yellow, so a lost battle plays out to a black out. The watchdog now raises a problem as soon as a game logs 2 stall entries at one place within an hour, in all six games, where it used to wait at least 3 hours. It also raises one when every box is full and nothing has been caught for 24 hours.
- `replay_audit.py run --reseed-goals` now keys its goal seeds by `--seed` as well as the save, so two seeds on one save play different rolls. Before, every seed replayed the same game. Seed 7, the default, keeps its old seeds.
- Hold the live soak's release counts to the deployed commit on the same copy. A release check, such as a copy rarer than the newer one that pushed it out, now fails only when the candidate does it more often than the deployed commit did in the same soak, or when the deployed run failed. A problem the deployed build already had no longer blocks a deploy.
- Send Gold, Silver and Crystal training and hunting walks only to encounter tiles they can reach on a map with wild Pokémon in the cartridge's table. A walk aimed at Victory Road floor outside its walls, found no route and stood in Mr. Pokémon's House while each trainee gained nothing. A training stint that gains no experience, or ends in a reload before it gains any, now marks its map as failed, so the next trainee trains somewhere else. In all six games, a run that blacks out to a gym leader or in the League no longer counts its experience, levels and trainer wins as progress, so the stall alert and the loop guard now fire on a team that keeps losing.
- Count a stall reload inside a boss battle as a loss to that boss, in all six games. Gold at Azalea Gym had only two Metapod with Harden left after Bayleef fainted. The battle ran long, the guard reloaded it, and with no loss noted the run went straight back into the same fight. Now any reload during a trainer battle in a boss's room or the League raises that boss's bar, so the team trains first. The trainer, not the room, now names a boss, so rival battles, Giovanni and the Team Rocket executives count too. Crystal at Burned Tower lost its Quilava to the rival and was left with a Togepi that knew only Growl and Charm. A reload there now raises the bar for the story goal under way, and the team trains on the route before the next gym.
- Keep the last free PC slot for a better copy, in all six games. Silver filled all 14 boxes with only copies, so no release could free a slot and its quality hunts never started. Now the last slot, counting free party places, takes only a copy the PC rule keeps as a strictly better copy of a species it holds. The release goal runs before anything else whenever slots are wanted, so the replaced copy goes at the next PC visit and the slot is free again. A missing Pokédex entry may take the last slot only when a spare can be released after it. Otherwise the game leaves the encounter and asks for help with Boxes full.
- Stop the live soak from flagging a release as pushed out by a newer copy that no release may take. Yellow released a Grimer while holding a rarer gift Mew, the only copy of a new entry. The judge now compares only against newer copies that are not their species' rarest or only copy, not in the party and not set to Keep.
- Carry a League kit and heal between rooms from the bag, in all six games. Gold and Crystal reached Lance with the ace's strong attacks spent and no way to heal. At the Indigo Plateau mart the party now buys restores for five rooms and two Revives, the cheapest strong restore first, and keeps half its money for another run. It buys the same kit between tries. Between rooms it revives a fainted fighter, gives a fighter under the boss check's bar the smallest restore that lifts it past, and uses any Ether or Elixir in the bag on its spent strong attacks. A bag that can heal the party counts as a heal for the boss check, so no trip is spent. Over Gold and Crystal on two seeds, each run still reached the Hall of Fame, in 31 League tries in all against 34 without the kit.
- Release the lowest-value spare first at a PC visit, of any species and in any box, in all six games. A visit counted scores within 50 points as equal and then took the open box first, to save a box change. Yellow released a Grimer at 1 in 1.4 while a commoner copy at 1 in 1.3 stayed in another box, and a Bellsprout at 1 in 1.6 while a spare Bulbasaur at 1 in 1.4 stayed. Now only an exact score tie chooses by box. A trade's, a partner's or trade demand's points still keep a commoner copy. The live soak now judges a release by the same PC score, so it fails only when a released copy outscores a copy kept.
- Take a walked step through a cut tree again only while a partner knows Cut, in Red, Blue and Yellow. Trees grow back, but the walk kept every step it had seen and trusted it later. Yellow on its way to Celadon paced Route 2 for two game hours between two trees it had cut before, after no partner knew Cut. Now it takes the way through Viridian Forest.
- Run every command under `tools/load_gate.sh` at nice 10 or lower priority. Agents had to add `nice -n 10` by hand, and a full suite once ran at full priority. A command already at a lower priority keeps it.
- Accept a passing live soak for a commit with the same git tree when deploying. A merge commit that changed nothing from its soaked head needed a second 10 minute soak. The tree is read from git, never from the report, so a commit with any change still needs its own soak.
- Train before each Johto gym after Falkner and before the League in Gold, Silver and Crystal until the team matches up, as Red, Blue and Yellow do. Gold went into Azalea Gym with a Lv 13 Cyndaquil and a Metapod that knows only Harden, and blacked out to Bugsy's Scyther four times. Each boss's ace now comes from the cartridge's trainer tables, so a randomized run meets its own. The score is the one Red, Blue and Yellow use, and Gen II reads both sides' damage from the battle's own estimate. Before Bugsy and each later Johto gym the team trains on the gym's route while its best score against the ace is under 75 and its best fighter is under 10 levels above the ace. Before the League it trains on Victory Road while a room scores under 60 and the best fighter is under the top ace's level, Lv 50 on a clean cartridge. Without the trainer tables the old level bars stand. In all six games an HM now goes to another member before the ace, so the ace keeps its four attacks.
- Count no release in the live soak for a copy missing at one poll and back at a later one. A poll can read the party and the PC while a copy moves between them, and Soak red once failed for a gift Eevee the game never released.
- End the turn when a walk finds no route, in all six games, and record a failed attempt on its goal with the map and the target tile. Gold, Silver and Crystal explored for 60 turns with no route and then failed a task, and every third failure reloaded the save. The reload replayed the same missing route after a full stall timeout. Red, Blue and Yellow explored and then ran the stall recovery. Now no reload and no stall event follow. The goal picker passes the target over for a while, and the wait doubles each time the same target fails again. Gold, Silver and Crystal also send a person's errand, a contest search with no grass in reach and a roaming beast's next route only to tiles the map regions join.
- Run the overnight watch's private-save tests and Gen II quality hunt check on the local dev instance, and only the health and smoke checks on the hosted app. The quality hunt check failed with HTTP 401 on a hosted app that uses accounts. The watch now reads the dev instance's commit, Python and data folder from its systemd unit, and tests origin/main when it is not running. The main-page alerts stay with the alert timer.
- Test that Red, Blue and Yellow do the same thing as Gold, Silver and Crystal in five scripted situations: a gift with a full PC, a stall, a marathon checkpoint, a duplicate catch and a DV hunt. Gifts and hunts already match. The stall ladders differ, and neither generation writes a progress row for a checkpoint or a catch yet. Each gap is marked with the goal system v2 change that fixes it.
- Keep a quiet log of progress in all six games: each catch, received Pokémon, release, marathon checkpoint and finished goal, with the game time it happened. Only a checkpoint counts as progress, so catching the same Pokémon again or trading one in counts as nothing. Nothing acts on the log yet, so a stall is still judged the way it was.
- Add `tools/replay_progress.py`, which replays a copy of each adventure's journal through today's stall checks and the new progress model side by side, and reports the stalls each one caught, missed and raised in error. The first run on two weeks of play did not meet the bar, so stalls are still judged the old way.
- Keep a lasting record of each stall bundle, help request and restart in the adventure's database, for the progress replay. The row for a stall bundle stays after its folder is pruned, and a new game keeps every row. A restart says whether the owner, the supervisor or the app's start caused it. Nothing reads the rows during play.
- Tidy the play page. What happens after someone plays by hand is now chosen in the adventure's Settings, and the box under the screen shows only while someone holds control or waits for it. The empty party no longer stretches down the page, and Next says Finish the plan first instead of Still on this one.
- Polish the play page row by row. The screen shows one play status, without a Live tag or a Running note in the top bar while the page is connected. The speed select says Speed beside it, and the view link key reads View link.
- Add accounts. With `AUTH=accounts` everyone logs in with a password, an OpenID Connect provider or a trusted proxy header. Admins manage the Library and members see only their own adventures and the ones shared with them. The first admin comes from a one-time setup code in the log or from `POKESIM_ADMIN_USER` and `POKESIM_ADMIN_PASSWORD`, and owns every earlier adventure. Admins invite people with one-time links, owners let other people watch or make expiring watch links, trades run only between adventures one person owns, and `pokesim admin reset-password` recovers a locked-out account. With `AUTH` unset a Library stays open until it uses accounts, and an open Library that listens on more than its own machine says once that anyone who reaches it controls PokeSim. `compose.yaml` and `compose.quickstart.yaml` pass `AUTH`, `AUTH_TRUSTED_PROXIES` and the first admin pair from `.env`, and the store templates offer `AUTH`. See [Users and sharing](docs/users-and-sharing.md) and [Authentication](docs/authentication.md).
- Add trade offers between people. An owner switches on Open to offers, and people the adventure is shared with send offers from Make a trade, with or without a Pokémon they ask for. Only the owner accepts or declines, a changed Pokémon asks for a second confirm, and unanswered offers expire after 24 hours. Auto trading with other people lets automatic trading pair two owners' adventures when both switch it on. See [Trade offers](docs/trading.md#trade-offers).
- Add running limits. An admin sets a server-wide limit on running adventures and an optional per-member limit in Settings. A start over a limit is refused with the numbers, and running adventures are never stopped. Settings suggests 2 per member on an ARM machine with 4 GB of memory or less, otherwise 4. See [Running limits](docs/users-and-sharing.md#running-limits).
- Add giving an adventure away and deleting a user. An owner gives an adventure to another person from Sharing. An admin deletes a user after choosing, for each adventure they own, a new owner or Archive, so no adventure is deleted with the account. Either way the old owner's open offers, queued trades and control lease end. See [Delete a user](docs/users-and-sharing.md#delete-a-user).
- Keep one Library cartridge shelf that only admins manage. Members get no upload or remove controls and no Game cartridges panel. Everyone who can create adventures sees every Library cartridge and can start an adventure from it. Removing a cartridge is refused while any adventure, of anyone, plays it, and deleting a user leaves every cartridge. The per-user shelves of earlier builds of this branch go on the first start, and every ROM and file stays. See [Cartridges](docs/users-and-sharing.md#cartridges).
- Add `pokesim smoke`, a check of a running server through its HTTP API with throwaway users it deletes again, and an API reference at `/docs` for admins. See [API reference and smoke check](docs/authentication.md#api-reference-and-smoke-check).
- Fix account and sharing problems from review. Behind a proxy listed in `AUTH_TRUSTED_PROXIES`, logins see the client's own address from `X-Forwarded-For`, so one person's wrong passwords no longer slow everyone. Wrong passwords from strangers slow an account by a minute at most, so nobody can lock someone else out. Sharing refuses an unknown or disabled person, an offer starts at once only for someone who manages both adventures, and losing a share keeps offers sent to it from your own adventure. Archiving a deleted user's adventure stops its game, Resume and Pause keep the control lease when the game never got them, a slow game holds up only its own control lease, and a queued page that closed leaves the line. Stylesheets and health checks skip the account lookups. See [Client addresses behind a proxy](docs/authentication.md#client-addresses-behind-a-proxy).
- Fix more account and control problems from a second review. A backup during a control change no longer hangs. Pause and Resume end only the lease they were sent for. A queued page that was hidden too long leaves the line and says so. Forwarded addresses with a port, brackets or an IPv4 address in IPv6 form are read correctly. Only a browser that logged in to an account before skips its slowdown, not any browser at the same address. Losing manage of an adventure ends offers sent from it. Deleting a user checks for the last admin and the new owners in the same step that deletes them, so a refusal leaves nothing half done. A flood of failed logins no longer wipes the counts of other addresses.
- Fix more account and control problems from a third review. A forwarded address from the default gateway never counts, so a direct client cannot pick its own address. Nobody can take control while Resume or Pause reaches the game, or while a trade is being set up. Ending control tells the people waiting in line. Changing a share, demoting a user or disabling them never holds up other pages, and ends their offers and their place in line where the new role no longer allows them. Nothing new can belong to a user while they are deleted. The last-admin check counts admins at the moment of the change. A browser counts as known for 30 days at most, and no longer after a password change or the end of that person's sessions. Control stays closed after a backup until every game is back, and background work queued at shutdown still runs.
- Fix more account and control problems from a fourth review. A lower role from the identity provider or the proxy now ends offers and places in line the old role allowed, as an admin's change does. Deleting an adventure ends its control and tells the people waiting in line. A role change right after an adventure was deleted no longer fails. A failed cleanup step while deleting a user no longer skips the steps after it.
- Fix more account and control problems from a fifth review. An offer that ends while it is being accepted never queues its trade, so no Pokémon moves without both sides agreeing. A page in line whose person can no longer play hears why when control passes on. A press from someone who just lost control never reaches the game after the next person takes over.
- Fix more account and control problems from a sixth review. A held button against a slow game no longer ties up the library, presses reach the game in the order they were pressed, and a slow press waits as long as before. A press sent just before control changed hands is dropped by the game. Accepting an offer no longer holds up other offers while both games answer. A page in line whose person can no longer play now says so, instead of saying they were turned down.
- Fix more trade and control problems from a seventh review. An offer made while its adventure is given away is refused, so it can never trade the new owner's Pokémon. Accepting an offer whose Pokémon just left in another trade is refused instead of queueing a trade for a Pokémon that is gone. A game that falls behind keeps at most 8 presses waiting, and drops a press that waited over 2 seconds or whose page closed. A Take Control or Resume the game refused no longer turns the player's presses away. Resume and Pause wait behind the presses sent before them, so a late press no longer takes control back without accounts.
- Fix more trade and control problems from an eighth review. Someone who cannot press never takes a place in the line. A full line still takes Take Control, Resume and Pause, in order. A Take Control or Resume the game never answered leaves the player's presses working. Resume and Pause without control wait for a Take Control under way. A trade that finished before Accept no longer blocks it. Deleting a user hands each adventure on in one step, as giving it away does.
- Fix more control problems from a ninth review. When the game does not answer a Take Control, Resume or Pause, PokeSim asks the game what it did and makes control match. A game that cannot say gets its autopilot back once it answers. Take Control, Resume and Pause no longer fill the press line, and they are dropped after waiting too long. A queued Resume or Pause reads who holds control when its turn comes.
- Fix more control problems from a tenth review. PokeSim keeps one wanted state per adventure, so the newest Take Control, Resume or Pause always wins, and a pass of control keeps the owner's choice to resume or pause. A change the game never answered is sent again until it does. Presses from someone who does not hold control are refused before they take a place in the line, and each person has one Take Control in line at a time. A Resume the game made without answering now reports success. A game that hangs no longer slows the other adventures.
- Fix more control problems from an eleventh review. When a game refuses Take Control, Resume or Pause, for example during an exchange, control goes back to how it was and the page shows the game's reason. A game that is busy getting ready for an exchange runs the change later instead of losing it. A game that restarted hears its control state again. Losing access and starting a hand-picked trade now tell the game at once, and a backup tells every game at the same time and brings a paused adventure back paused.
- Fix more control problems from a twelfth review. A Take Control the game was slow to run no longer runs twice and drops the new player's presses. A refused Resume or Pause keeps the line for control open, and one refused during a backup gives no control back. A stopped adventure starts again on its autopilot instead of pausing itself. A hand-picked trade waits for the game to leave manual control before it prepares. The previous player hears that control was taken only once it was. A change the game keeps refusing is retried less often and logged once. The game page now says when a Pause or Resume will happen once the game can, and shows it as pending until it does.
- Fix more trade and control problems from a thirteenth review. Cancelling a hand-picked trade, or shutting down, no longer waits up to 15 minutes for a game that has not left manual control. An adventure stopped during a trade starts again on its autopilot, not paused. A page whose Pause or Resume another person replaced stops saying it is on its way.
- Fix two trade problems from a fourteenth review. When stopping one adventure fails after a trade, the trade stays finished and the other adventure still stops. An owner's Start just before the stop after a trade keeps the adventure running.
- Fix a control problem from a fifteenth review. When stopping an adventure fails, its next Start still runs on its autopilot and no longer hears an old Pause.
- Fix an account problem from a seventeenth review. Deleting the first admin makes the admin who deleted them the Library's owner, so adventures imported from the command line go to a real account. On startup, a Library whose owner was deleted gets its oldest admin as owner, with the adventures that went nowhere.
- Fix three more problems from the seventeenth review. The login page goes back only to a page on this site, even when the address it was given has a tab or line break in it.
- The first start after upgrading from 0.6.x keeps a copy of the older Library database as `app.sqlite.pre-schema-2-<time>` and logs where it is. 0.6.x cannot open the upgraded database, so going back means restoring that copy, or a backup from before the upgrade. See [Update and roll back](docs/operations.md#update-and-roll-back).
- Fix three problems from an eighteenth review. Disabling or demoting the Library's owner hands it to the admin who did it, or else the oldest admin, so `pokesim` commands keep working. An adventure given to someone else has its trading switches back at their defaults, so it takes no offers and trades with no one else's adventures until its new owner turns that on. The copy kept before an upgrade appears under its name only once it is whole.
- Tell both sides in their inboxes when an offer ends because an adventure changed hands or was deleted, or its sender lost their share or was deleted. Inbox items about a deleted adventure no longer link to it.
- Fix Take Control showing control as granted when the game refused it faster than the page could look.
- Stop a busy server from turning a right password into "Wrong username or password". The password check needs 64 MiB and its own threads, and when it could not get them, the error counted as a wrong password. It now tries 3 times, and then the login says the server is busy and to try again. At most 4 checks run at once, about 256 MiB, and a login that waits over 10 seconds for its turn gets the same busy answer.
- Move to PyBoy RS 0.1.5. The window's line counter now starts again at the top of every frame, so the first frame after loading a save in a new process draws menus and text boxes on the right line instead of one line low. The save format is unchanged. The wheels, the lock and the image's emulator source archive all point at the 0.1.5 release.
- Stop the main page from raising "an unexpected error" when a game is too busy to list its Pokémon for trading within 30 seconds. Its worker now answers busy, and trading skips that game for the round as before.
- Cap all local PokeSim work on a developer machine at 12 cores and 22G with systemd user slices in `deploy/systemd`. `sh tools/local_sims.sh install` installs them, and `sh tools/local_sims.sh start` runs a local app in the sims slice (12G). `tools/load_gate.sh` runs test jobs in the tests slice (10G), whose CPU weight beats the sims, and a heavy job may now use `pytest -n 12`.
- Test pull requests on Python 3.12 and Linux x86 only. Tags, a nightly run and manual runs test every Python and platform, which the release gate still requires for the tagged commit. A new push to a pull request cancels its older run, and push, tag and nightly runs always finish. The browser and Windows shards split by recorded module times in `tests/durations.json`, which `tools/record_durations.py` rewrites from the JUnit reports CI uploads. Local pytest runs on 12 workers.
- Gate a deploy on a boot and load smoke instead of the two game hour soak. `tools/live_soak.py smoke` starts every soak save with the candidate, plays 5 game minutes, stops so it saves, starts it again and checks that the newest save loaded. It fails on a stop that does not save, a reload older than its save, or an error or traceback in the worker log, with no comparison to the deployed commit, in about 3 minutes. `tools/deploy_host.sh` now needs a passing smoke report, and `tools/live_soak.py check` prints the soak comparison as advice when one exists.
- Mark an adventure failed within one monitor pass when the Library shows it running but its game is not. It used to stay running with nothing behind it until PokeSim restarted. Each state change now logs one line saying what the adventure went from and to and why, and a change the lifecycle does not expect logs an error.
- Keep restarting a game that crashes or freezes, with a doubling wait, instead of failing it for good after three restarts in five minutes. PokeSim waits 10 seconds before the first restart and twice as long before each one after it, up to 30 minutes, and goes back to 10 seconds once the game has run well for ten minutes. The Library card says when it will try again, and stopping the adventure cancels the restart. A game whose page still answers but whose frame count has not moved for a minute, outside a pause, manual play or a trade, is now marked failed with "Adventure game stopped moving for 60 seconds" and restarted the same way.
- Build the map facts the route planners trust from the pret disassemblies, and audit them. `tools/gen1_map_facts.py` and `tools/gen2_map_facts.py` read the map scripts and write the blocks a script redraws on an event flag, the squares it shuts until then and the Gen II warp carpets, in place of hand tables, and the Seafoam, Mansion, Victory Road and lift rows that stay by hand name their script label. Tests regenerate the facts from fixed disassembly commits and fail on drift or on a script swap with no fact. `tools/map_audit.py` checks that every Gold, Silver and Crystal map link joins ground a player reaches, every warp lands on ground and every carpet can be crossed, against an allow list with reasons. The generated facts fixed two doors: Bruno's and Agatha's exits now read as shut until each is beaten, and the Goldenrod Underground basement door as shut until the Basement Key is used.
- Rank Gold, Silver and Crystal places by the walk there, not by the map links. The heal, storage, shop, roamer, postgame and Pokédex hunt choices counted every map link as one step, but Route 44 and Blackthorn City meet only through Ice Path, Route 10 North and South through Rock Tunnel, and Azalea Town and Route 34 through Ilex Forest. So the far side ranked as next door, and a healing trip walked into Ice Path and stalled. The walk now also skips a map the party cannot cross without Cut or Surf, so before Surf the walk from Ecruteak City to Mahogany Town goes through Mt. Mortar, and before Cut there is no walk from Azalea Town to Route 34.
- Skip the GS Ball activation in Crystal when the save already has it. After a restart, a save with the GS Ball waiting in Goldenrod ran the activation again, with an autosave, a reward and a reload, only to set a flag that was already set.
- Stop Gold, Silver and Crystal from giving up on a goal in the middle of a ledge jump. While the player is in the air, the game reads the wall tile being jumped, which no map region holds, so a walk recorded a missing route and put its goal off, the training site picker and the hunt dropped a site they could reach, and a shop trip dropped its chosen shop. A new Gold game wandered on Route 29 on the way to Mr. Pokémon, a Silver run paced in the Olivine Mart doorway until the watchdog called a retry loop, and a Crystal postgame run outside Silver Cave gave up one trainee after another. Each now waits for the jump to land before it judges the route.
- Stop Red, Blue and Yellow walks from taking a trainer's approach for a wall. A trainer who spots the player holds them still until the battle starts, and each step tried then counted as a failed step, so two of them blocked that side for 10 seconds. On Route 25 every side of the player was blocked while a trainer walked up, and the walk to Bill found no route four times in a row and stalled. A step tried while a trainer engages now counts as interrupted, as one tried in a battle does.
- Pick up an item ball four steps away or closer before a heal the last battle called for, in Red, Blue and Yellow. Giovanni's battle in the Rocket Hideout ends one step from the Silph Scope and leaves the party hurt, so the run walked to Celadon City to heal and came all the way back down the hideout for the Scope. Farther off, the heal still goes first.
- Cure a status from the bag outside the League, in all six games. Any status left the walk no HP to spare, so a poisoned Pokémon at 164 of 169 HP sent the party to a Pokémon Center, and the run carried and used no cure outside the League. Yellow walked back to Fuchsia City four times from Route 15. The run now uses the cheapest matching cure in the field, judges the walk on the party as the bag could cure it, and buys two cures at a mart when the bag holds none.
- Train no Red, Blue or Yellow partner on a map where its next level takes more than ten wild battles. A training trip ended only on a level or after a while with no experience, so a Lv 41 partner on Route 11's Lv 15 grass, which gained a little from every battle, trained there for about 15 game minutes and held the run back from the Safari Zone and Surf. A partner that needs more than ten battles at the map's top wild level now waits for a map on the way that can raise it.
- Weaken a hard catch first, and leave one nobody can weaken, in all six games. Gold threw every ball at a full HP Tangela its lead could not weaken, which a Poké Ball catches less than 1 time in 10, and then walked off to buy more. When a throw has under a 1 in 10 chance, the battle now weakens the target first, if need be by switching in a member whose best hit leaves it standing and who outlasts its best hit. When nobody can weaken an untouched target, the run leaves, and the Pokédex hunt skips that species until a new move, member or ball arrives. A shiny, a legendary, a roamer, a one-time encounter such as Snorlax, a battle with no escape and, in Gold, Silver and Crystal, a battle a map script started, such as the Electrode in the Mahogany hideout, always get throws.
- Call a Gold, Silver or Crystal boss battle one that cannot end only when the last Pokémon heals more each turn than the foe's best hit takes. A Silver run's last Pokémon, a Lv 5 Hoppip with Synthesis, could not outlast Chuck's Poliwrath, but the guards reloaded the battle again and again and the run never trained. Now such a battle plays out to a black out, the loss is noted and the team trains before the next try. Rest counts a third of max HP, Recover and its kind a half, other healing moves a quarter and Leech Seed an eighth of the foe's max HP.
- Judge every boss by one readiness rule, in all six games. A team trains until its best fighter reaches the level a loss set, then until it matches up with the boss's ace. Brock now trains like every other gym leader, on Route 2 and in Viridian Forest until the best fighter is Lv 23, his ace plus 10, or matches up with Onix. In Gold, Silver and Crystal the postgame League run also waits for the loss level and the League matchup, from the cartridge's own lineup, so a randomized League is judged by its own teams. An adventure saved while training for Brock keeps its loss.
- Cap each Gold, Silver and Crystal PP Up at 7 PP, as the cartridge does. A 40 PP move with one or two PP Ups read 48 or 56 PP where the game has 47 or 54, so the boss check counted PP a move never had and the League kit could see a full move as 1 or 2 PP short. The party's move details now show the cartridge's numbers.
- Keep League gifts and legendary, event and Mew returns as owed rows that a reload can reopen, in all six games. Loading a save from before a gift or a return opens it again, so a reload can no longer lose it, and one that is still in the party or the boxes is settled with no second copy and no second "has returned!" notice. After a restart, the last game's caught or declined returns and open visits no longer hide the new game's legendaries or send it to an event early, and each event return waits for the new game's own story. A gift the PC would release at once is declined with its reason, and the adventure status counts declined gifts. Gifts in both generations now go through one delivery path, so a Gold, Silver or Crystal gift interrupted by a crash recovers as a Red, Blue or Yellow one does. An adventure from an earlier PokeSim moves its gifts, returns and Mew count into the new rows once.
- Climb one reload ladder for a stuck run, in all six games. A run reloads a save from before the trouble, reports "Stuck? The adventure had to reload three times" at the third reload in a row, restarts a League attempt from its entry save and gives up on the stuck goal at the twelfth, where Gold, Silver and Crystal used to report at the second reload and Red, Blue and Yellow never did. Only a new best counts as progress, such as a badge, a Pokédex entry, an egg closer to hatching or experience above a Pokémon's own best, so trainers and levels a reload replays no longer start the count over, and a reload out of a boss battle counts as a loss, so Crystal no longer reloads six times at Chuck's gym without a word. The counts survive a worker restart, the "no progress" alert runs on play time, which a reload never takes back, and the loop guard now watches only gifts and releases.
- Rate trades in all six games, and Gold, Silver and Crystal hatches, by the PC's own keep rules. A trade is worth it for a new Pokédex entry, the only copy, a copy an evolution still needs, or a rarer, shiny or trained copy. A higher level alone no longer counts, since any copy can be trained. When a linked adventure lacks a species, the PC keeps one copy for it beyond its own, marks it For trade and offers that one, and a copy a later evolution still needs is no longer offered as a spare. A Gen II egg is fetched and hatched only when the PC would keep what hatches, and trade reasons now read like "New Pokédex entry for Red: Zubat" or "A rarer Magikarp for Red". A Gold, Silver or Crystal walk also no longer takes the presses a ringing phone call swallows for walls, which left the player wandering, sometimes up a Pokémon Center's stairs.
- Keep the bot's waits through a reload, in all six games. A reload used to take a wait back with the save, so a run could walk straight back into a hunt, training trip, expedition, Tower level cap or walk with no route it had just given up on, or set off at once on a new partner training trip or chat. Waits now count on play time, which a reload never takes back, and the frames or decisions a project spent stay spent. That covers a refused shortcut's one game minute, marathon cooldowns, including the Johto Marathon's six hours, pickup retries, Red, Blue and Yellow League gift spacing and a missed legendary's return, whose wait now counts time in battle too. Stand-downs and spent budgets also survive a worker restart, and an adventure saved before this change keeps the wait it had left. A Gold, Silver or Crystal walk with no route now waits one game minute, doubled up to four times, where it waited 150 decisions.
- Trial a trade pass before a deploy. `tools/live_soak.py smoke` now ends with a trade pass over every copied adventure with auto trading on, and fails when rating raises, rates no offer, an adventure stops playing or a worker logs an error after it. In the container image, where `ROM_PATH` names no file, the Library reads the TMs for trade ratings from its own Red or Blue cartridge, or rates by the HMs alone without one.
- Pick every overworld goal in one decision step, in all six games, and let only the picked goal change anything. A goal that lost to another one could still leave its writes behind. In Red, Blue and Yellow a release that loses to a heal no longer marks its spare and a box change that loses no longer ends a swap under way, and in Gold, Silver and Crystal a shop trip a heal overrides no longer makes the next restock prefer a shop the run never reached. A Gold, Silver or Crystal postgame run with eggs in the PC now brings them to the party before a Day Care pair, a hunt or a first Tower challenge, since a new entry from an egg is the best value per frame. Otherwise the same goals run at the same times.
- Count a level gain toward the next boss as progress in the quiet progress log, in all six games, so a team training for a gym, the League or Red at Mt. Silver no longer reads as stalled there. A gain counts the first time a Pokémon reaches a level, up to the next boss's readiness target: a gym's ace plus the margin, the League's top ace, or in Gold, Silver and Crystal Lv 91 for Red, ten over his Pikachu. A loss never moves the target, so a loop of losses still goes quiet. Nothing acts on the log yet.
- Set a stalled Gold, Silver or Crystal collection goal aside in place of the first reload. A hunt, a training project or a postgame activity that stops moving, makes no progress or keeps failing a menu task now waits about 4.6 game hours while other goals run, the journal says "Set aside" with the goal and why, and the run keeps everything since the last save. A second stall before new progress reloads as before, and a story goal, a battle or the League still reloads. In all six games a stall now sets aside only the goal that was running, so a run stuck on a visit to the PC box goes on to other goals, where it used to drop a hunt it was not doing and walk back into the same trouble.
- Skip an automatic trade quietly when it stops being useful just before the exchange. When an adventure caught the species or traded it in the seconds between the pick and the exchange, the exchange refused the trade, the whole pass failed and the main page showed "PokeSim logged an unexpected error". The pass now logs the skip at info level and the next one picks again from fresh inventories. A trade picked by hand still shows the refusal.
- Finish a won League rematch and count a better-copy hunt's searches per species, in Red, Blue and Yellow. After the Champion fell, the walk looked for a route to the Hall of Fame, found none and recorded the won rematch as a failed walk, so each rematch waited longer than the last, up to about 130 game minutes, past the stall watchdog's limit. The run now presses on through the ceremony, so the rematch finishes as done. A species gets three searches for a better copy before its held copy is trained instead, and those were counted per place, so a Super Rod hunt for a better Dratini went from one Safari Zone area to the next. They now count for the species wherever it is found, as in Gold, Silver and Crystal.
- Push the Slowpoke Well boulder clear when it shuts the way out, in Gold, Silver and Crystal. The boulder on B1F goes back to its place on every visit and the walk did not know it was there, so a goal that left B1F by the exit or the ladder could bounce between B1F and B2F for hours.
- Offer a returning Route 12 Snorlax in Red, Blue and Yellow only when the PC would keep another copy. The bot walked to Route 12, met a Snorlax with ordinary DVs that the PC would release, knocked it out, and set out on the same walk about every 2 game hours. An owned Snorlax the PC would release is now skipped until the next walking milestone, and the journal says "Skipped the returning Snorlax" once, as Gold, Silver and Crystal already skip their Snorlax and Sudowoodo. A missing entry or a copy a family or a plan needs still opens the return.
- Heal at the Indigo Plateau Center before a League rematch, in all six games. A rematch's first goal skipped the boss check, so a Lv 100 Red, Blue or Yellow party with its strong attacks spent walked into the Elite Four, fell back to Struggle, which cannot touch Agatha's Ghosts, and reloaded until it asked for help. The Gen I goal now reads "Challenge Lorelei in a League rematch" and is checked from the lobby, where a nurse is in reach. In Gold, Silver and Crystal the boss check now guards a postgame League run too, and before a rematch the party heals in full, not only until no Pokémon is under half, since nothing restores PP inside the League. The journal says why.
- Call off a Red, Blue or Yellow League attempt that keeps restarting, as Gold, Silver and Crystal do, and in all six games call it off before the stall report asks for help. A Red run beat Lorelei and Bruno, then Agatha's battle never ended, and each reload restarted the attempt from the entry save and replayed the same loss until the twelfth reload freed it. A call-off is now due on the third restart without a new Hall of Fame entry, or on a restart the ladder would report as stalled. Red, Blue and Yellow give up in place, so the battle ends in a black out and the team trains, and a call-off sends no "Stuck?" report and raises no help flag. A first League run still reports at the third reload, as before.
- Stop a Gold, Silver or Crystal battle check from raising an error while a trainer sends out the next Pokémon. In that moment the foe's slot holds no species, and the check whether the battle can still be won failed on it. The game loop logged the error and went on, but a few in a row would stop the run. The check now waits for the next foe.
- Restart the hung-battle clock on each ball thrown in a wild battle, in all six games. A Silver run met Lugia with Ultra Balls, about one in eighty of which lands on an awake Lugia, and the battle ran past the 15 game minute timeout while it was still throwing, so the run reloaded and threw the first try away. A battle with no throw keeps its timeout, and the Gold, Silver and Crystal guard that reloads after 30 game minutes with no progress still applies. In Gold, Silver and Crystal a static legendary catch also sends in a sleeper only when it can land sleep before it faints, and the odds count the turns the legendary's Safeguard is up.
- Stop a League run that restarts from its entry save from looping. A Gold run for prize money with a Lv 100 Typhlosion and weak partners ran out of attacks at Karen and reloaded the entry save again and again with no stall. In both generations a worker start counted the Elite Four wins a reload took back as new progress, which started the stall ladder over, and they now count once. In Gold, Silver and Crystal, after a League run fails, a trainee below the lowest level the League fields stands down from League runs, through reloads, a run for prize money asks the readiness check once a run lost, and a restart from the entry save with such a trainee calls the run off at once.
- Skip a Gold, Silver or Crystal Pokédex hunt whose catch the battle would not throw at. The battle keeps the last 3 balls for a Pokémon met only once, so a postgame Gold run with a Master Ball, two Poké Balls and too little money met Natu over 30 times in 25 game minutes and fled each one. A hunt for any other species now waits until the bag holds more balls or the money to buy them back, so training and the League earn that money first. Red, Blue and Yellow keep no balls back and play as before.
- Throw at a Gold, Silver or Crystal Pokémon met only once only with a ball in the bag or the money to buy one. A Gold run fished for Gyarados with an empty bag and no money, met it dozens of times and fled each one, since every Gyarados counted as met only once and that skipped the ball check. Only the red Gyarados at the Lake of Rage counts so now, and wild and fished Gyarados leave the kept-back balls alone like any other species.
- Hand over a Red, Blue or Yellow battler that cannot hurt the foe instead of healing it. A Red run kept a Venusaur with only Struggle and Poisonpowder left in against Agatha's Gengar and Haunter, and healed it again and again until the run reloaded, twice within an hour. When the battler has a move out of PP and nothing left that can hurt the foe, a partner that can hurt it and survive its next hit now comes in, and with no such partner no item is spent on the battler.
- Stop a Red, Blue or Yellow legendary trip from buying and selling Super Repels. A Red run back for Zapdos stood in the Fuchsia City Mart for over an hour, buying Super Repels for its legendary kit, since Fuchsia sells no Max Repel, and selling them again as weaker than the Max Repel it held, until most of its money was gone. The kit now buys no repel weaker than the best one held.
- Wait for a phone call in Crystal without tripping the stall guards. A Crystal run waiting by a Pokémon Center PC for Schoolboy Alan to call with a Fire Stone had its wait taken for a frozen screen, with recovery presses every 30 seconds, a reload after 30 game minutes and a stall report at two game hours. Each reload also rewound the cartridge's call timer and started the wait over, so it never ended. Standing at the PC for a call now counts as a wait, its budget holds through reloads, rematches and heals, and when it runs out the wait stands down for a while.
- Judge every new copy by one rule, in all six games. Catches, gifts, walking returns, League gifts and trade arrivals are now kept only when the PC would keep them. The PC keeps one earlier stage copy for each later stage still missing, shown as "Family" on the PC tab, but before the Champion nothing is caught for family alone. A DV hunt locks only its best candidate, shown as "Hunt best". A PC full of locked Pokémon says so once in the journal, for example "12 boxes hold 240 Pokémon. Waiting for room: …", and the goals that bring in new Pokémon wait. A League gift is skipped unless it is at least twice as rare as the copy held.
- Keep a Blue or Yellow new game playing as Blue or Yellow after a restart from the page. A Red, Blue or Yellow new game lost the cartridge version, the encounter odds and the map setting, so Blue and Yellow played as Red until the server restarted. Both generations now run on one runtime, which brings more changes. Red, Blue and Yellow reloads skip saves behind a trade or a custom reward, as Gold, Silver and Crystal do, and a run with every save barred plays on without a reload. A rewind to a damaged Red, Blue or Yellow save is refused as a rewind, not a loop error. Gold, Silver and Crystal manual presses are held 6 frames and wait 2, with a queue of 2, where a burst used to keep playing for up to 4 s, and Gen II now stops mid-press on stop, clears stale audio and words its messages as Gen I does.
- Save the Gold, Silver and Crystal policy as version 2. Rolling back to an earlier PokeSim resets the Gen II policy's memory, such as goals under way, errands and collection plans, but not the game.
- Stop a Gold, Silver or Crystal PC decision from holding the game when a box holds eggs. It held the game for about half a second every few thousand frames. Trade settings and League marks are now also cached until the database changes, which took a test run from 720 to 2,356 fps. `POKESIM_EXPERIMENT_READ_CACHE=0` turns the cache off.
- Restart an adventure in one transaction, in all six games. An owner restart now writes its changes in one durable transaction, so a crash part way leaves either the old game whole or the new one. A Red, Blue or Yellow restart now also resets the League partner origins, the Mew markers, the loop guard's reload counts and the goal time, so an armed Mew return does not carry into the new game.
- Count stuck waits and autosaves in game time, in all six games. Red, Blue and Yellow now time the stuck reload, the battle timeout, the invalid state grace and the quiet minute after a reload in game time, as Gold, Silver and Crystal already did, so at **Max** speed a stuck game waits 10 game minutes, not 10 real ones. Both generations autosave every 300 game seconds instead of every 60 real seconds. `AUTOSAVE_SECONDS` is now in game seconds with a default of 300, and the 20 kept saves cover 100 game minutes. A reload picks its save by the save's frame, and `stuck_seconds` counts game seconds. The random policies push harder to leave a tile after 90 and 60 game seconds, and a partner's trade request lasts 3 game minutes and survives a pause.
- Make a replay of a save make the same choices, in all six games. Each adventure draws one seed on its first boot and every choice the bot makes comes from it, so replaying a save plays the same way. An owner restart draws a new seed, `SEED` still overrides it, and a Gold, Silver or Crystal adventure picks the same name after an app restart. Both generations now run one game loop, so Red, Blue and Yellow get fast text during the intro too, and the guards run every 60 game frames.
- Keep a trace of every adventure, in all six games. Each adventure now writes `states/trace/`, one segment per autosave with the presses, ticks, memory writes, loads and decisions, and owner commands and trade demands as input records, so a run can be replayed exactly. It takes about 7 MB per adventure and is pruned with the autosaves. `TRACE=0` turns it off, a disk error ends the segment and never stops the game, and backups leave it out. `pokecore trace verify SEGMENT --rom ROM` replays a segment. Segments are written at gzip level 1, which cut the autosave hold from about 0.5 s to 0.1 s and took a long Red game from 5,235 to 6,066 fps, and older segments still verify.
- Keep a stall bundle whenever a run stalls, in all six games. A bundle is now kept when a quiet stretch passes the limit in game time, though the alert still waits for real time, when the run gives up, when the loop guard trips and when a ladder rung stalls. Gold, Silver and Crystal keep bundles for the first time. A bundle holds the trace segments since its save, up to 30. `python -m pokesim.replay capture BUNDLE --name NAME [--issue N]` adds a row to the tracked `scenarios/index.toml` that expects `stuck`, and the preflight counts it as a known failure. `tools/stuck_scenarios.py add` is gone.
- Alert when an adventure stops playing, and time the no-progress alert in play. The "has made no progress" alert now waits for 60 minutes of play, not of real time. A new alert, "has stopped playing. Its game clock has not moved for 15 minutes. Restart it.", fires when the game clock stands still for 15 real minutes or the worker stops answering, and clears with "is playing again". A pause, manual play and trades do not count. `POKESIM_WATCHDOG_NOT_LIVE` sets the wait in minutes.
- Say what a run is doing on the live page's progress line. Gold, Silver and Crystal now say "Exploring" after two minutes without an achievement and "Recovering" while the screen reads as glitched. Red, Blue and Yellow show "Stuck?" while the run is caught in a loop, and manual play never shows "Stuck?". A stall bundle counts its quiet minutes on the play clock, so one kept after a reload no longer says 0.
- Stream the live screen. The page now takes frames over one `/stream` request at the game's 15 fps instead of polling 10 times a second, which cut the serving CPU per viewer from about 6.1% to 1.7% of a core. Frames go out the moment they are published, and a paused game resends its frame every 10 s. If no frame arrives within 2 s, as behind a proxy that buffers, the page falls back to polling `/frame.jpg`. Gold, Silver and Crystal now show their transition flashes. Under manual control a press is picked up in about 8 ms at the median instead of 33 ms.
- Lighten the live page. It asks `/api/state?view=live` for only the plan fields it draws, which cut a state read from 43 KB to 10 KB and the traffic from 1.3 MB to 0.3 MB a minute. Redraws write only what changed, about 100 page writes a minute instead of over 1,000.
- Keep Library card pictures current and load Settings in one round trip. A running adventure's card picture now updates about every 5 s while it is on screen, swapped in once the new picture is decoded. Before, it stayed on its first frame. The shelf and the artwork are read only when they may have changed, so the Library makes 20 requests a minute instead of 40 and Settings 20 instead of 80. Settings loads in one round trip, 571 ms instead of 1,153 ms at 100 ms latency, and a tab that comes back into view refreshes at once.
- Show that a control button is working. While its request runs, the button reads "Taking control…", "Handing back…", "Pausing…", "Resuming…" or "Saving…" in full color with a progress cursor and a pulse, instead of greying out as if it were refused. The pulse is off with reduced motion. A refusal puts the old label back.
- Keep pages steady while they load. The badge, Pokédex and money counters show a dash until their value arrives, instead of made-up zeros. Stats and Trading draw their final shape first, so they no longer jump.
- Open the PC and Trading faster. The PC draws its boxes before the PC values arrive, through `/api/pokedex/status?view=pc&values=0`, which took a Red PC from 363 ms to 77 ms at the median. Trading asks for its PC records alongside its Pokémon and without values, 924 ms to 253 ms for Red.
- Stop a slow Settings load from hiding Sharing and the **Inbox** button for good.
- Show an adventure set **Open to offers** only to people it is shared with. Any member could read its name, version and Pokémon through `trade-offers/pokemon`, and managers saw it among offer targets and could send it offers. That route now answers 404 unless the person can watch the adventure.
- Keep the Library's background jobs running when one pass fails. The supervisor, the cable scheduler, the watchdog, the offer sweep and the lease sweep now log the traceback and carry on, and a repeating failure is logged once a minute with a count. Each adventure's check runs on its own, so one bad adventure no longer stops the others. `/health/ready` answers 503 and names the job when one has stopped, or when the supervisor has made no progress for 3 minutes. A **Resume** or **Pause** overtaken by another person's **Take control** now answers 409 "Control changed hands. Look again and retry." instead of 200.
- Answer an unexpected error with a logged 500. A bug in a request handler used to answer 409 or 404, so it looked like a refusal and left nothing in the log. It now answers 500 "PokeSim hit an unexpected error. The log has the details." and logs the method, the path and the traceback at ERROR, which raises the watchdog's unexpected error alert. Refused values, such as a trainer name that is too long, an unknown starter, palette or speed, a bad randomizer code or a ZIP without a cartridge, and refused sign-in, invite, inbox and cable trade requests still answer 404 or 409 with their own message.
- Keep one stuck adventure from slowing the Library. Health checks now run up to 4 adventures at once with 30 s each, so one that does not answer no longer delays the rest. Starting an adventure no longer holds up the Library while its game data downloads. A backup, a trade or another start goes ahead, and a **Stop** during the download wins. The Library database now saves an adventure's summary only when something it shows changes.
- Record a schema version in each adventure's database. A database is stamped version 1 the first time it starts, and one saved by a newer PokeSim is refused with "This adventure was saved by a newer PokeSim version" when it opens, when it is imported and when a backup is restored. A backup restore now checks every adventure database and names a damaged one. The pages of a stopped adventure read an older file in memory and leave it unchanged.
- Hold every deploy to a 30 minute image trial. `tools/image_trial.py run --candidate <sha> --backup <cold backup> --work <folder>` runs the deploy image on a copy of a fresh cold backup, with the host's `compose.yaml` on an internal network with no route out, and never extracts `.env`, `auth.sqlite`, `cli.token` or the admin password. Probes every minute check that the adventures run, the container has not restarted and the health check passes. To pass, the log must be clean, no adventure may restart, and it must show at least 3 Gen I and 3 Gen II offer passes. `tools/deploy_host.sh` now refuses an image without a passing trial under a day old, ships the tried image without rebuilding it, and refuses when `compose.yaml` has changed since the trial. A rollback needs no trial. The cable coordinator now logs a line of counts every 5 minutes.
- Write the changelog at release time. Pull requests no longer edit `CHANGELOG.md`, since parallel branches kept conflicting at the end of the Unreleased section. Each pull request description now says what a player, a host or a contributor will notice, and the release pull request writes the section from those descriptions with the `gh pr list` command in `docs/publishing.md`.
- Check behaviour changes locally before they merge. `uv run --locked --extra dev python tools/preflight.py <roms folder>` plays the stage ladder gate and every private replay on HEAD, writes `data/preflight/<commit>.json` and posts a `preflight` commit status, or only prints with `--no-post`. It reads `known-failures.txt` and refuses a checkout with tracked changes. Pull requests that change the bot, the planner, the policies or the game loop run it before merge.
- Track the ladder gate baseline and judge each rung by its story progress first. The baseline now lives in `tools/ladder/gate-baseline.json`, was rewritten on current `main`, and moves only in a pull request that names the behaviour change behind it. The rungs that got worse since the old baseline are on a dated list in `tools/ladder`. A rung that earns fewer story milestones than its baseline now fails and names the milestone it stopped before. One level with its baseline keeps the 2 point waste rule, and one that earns more passes with up to 10 points more waste, listed under `past_baseline`. A new stall or more errors always fails.
- Count useful errands as progress in the ladder gate's waste audit. A PC visit that changes the current box, a sale to restock, a Gold, Silver or Crystal sale for ball money, a deposit that makes room for a gift, a taught move and an errand that runs through a battle on the way no longer count as waste. The baselines of the affected rungs went down with it, for example `yellow/badges_6` from 26.55 to 18.96.
- Speed up the slowest tests and run the full suite every night. A new `slow` pytest marker skips a test unless `POKESIM_SLOW_TESTS=1` is set. The lease tests went from 12 s to 2 s and the Gen II menu word tests from 157 s to 36 s. `tools/nightly_tests.sh run|install|notify` runs the whole suite at 02:00 on a fresh checkout of `origin/main`, in the tests slice, with the private replays and the slow tests, and writes a one line verdict. A failure outside the known failures hands that line to `POKESIM_NIGHTLY_NOTIFY_COMMAND` through `pokesim-nightly-failed.service`. `systemctl --user disable --now pokesim-nightly.timer` turns it off.
- Gather the replay tools under `python -m pokesim.replay`. `record --rung --at [--twice]` plays one ladder rung at any commit and keeps its trace, `diverge A B --rung` names the first record, action and goal change where two runs part, and `bisect --good --bad --suspects --rung` tests the suspect pull requests in merge order and names the first bad one. Reports go under `data/ladder/replay`, and the self check passes when only wall clock readings differ. The subcommands `find-stalls`, `stuck-scenarios`, `audit` (was `tools/replay_audit.py`), `check-endurance`, `validate-progress`, `progress` (was `tools/replay_progress.py`), `play-gen2`, `profile-simulation`, `soak-release` and `summarize-soak` replace their old tools with the same options and output, and `tools/benchmark_decisions.py` stays. Two `play-gen2` runs of one seed now end in the same state, with a `.clock.json` beside each state, and `--help` works without game data.
- Write more progress rows in shadow, in all six games. Pokédex, badge, League, area, item and event rows, encounter counts per goal and hour, plan rows on a reload and a cable trade's frame are now recorded. The shadow model counts a level gain only inside the boss team's band and calls six losses to one boss within 120 game minutes a loss loop. `python -m pokesim.replay progress run` replays the stored rows when there are any, chosen with `--rows stored|rebuilt|reclassified`. Nothing acts on them yet.
- Keep every read and write of an adventure's database in `pokesim/state`. The SQL for trackers, the trade and reward ledger, the journal, progress, guards, trade settings, returns and pair trades moved there, and tools open an adventure database through it too. `tests/test_state_owner.py` fails when other code in `pokesim/` or `tools/` opens `pokesim.sqlite` with `sqlite3` or uses a store's `db` or `lock`. Every kv key and table is declared in `pokesim/state/domains.py` with its owner and what a reload and a restart do to it, and `tests/test_state_domains.py` fails on a key that is not declared.
- Read game memory through pokecore names. `tests/test_ram_literals.py` fails when a PokeSim module gains a raw RAM address or symbol read, and the count is now zero across the Gen I modules and the Gen II policy. Gen I boxes are read through `pokecore.storage`. Story places are data in `pokesim/story/gen1.json` and `gen2.json`, and check E of `tools/map_audit.py` walks every story step for all six games.
- Build pokecore from this repository. The pokecore package is now the uv workspace member `packages/pokecore`, so a checkout and the container image run the code in the repository, while pip and the installers take the pinned release wheel. It is released from here as `pokecore-v<version>` by `.github/workflows/pokecore-release.yml`, and `tools/release.py pin-pokecore` moves the pin. Pull request install and installer checks use `--workspace-pokecore`, and `release.yml` checks the pinned release. PokeSim 0.7.0 pins pokecore 0.12.0, which adds `pokecore.state`, one `GameState` with the battle, the screen, the boxes and the event flags for all six games, `pokecore.trace` and the Gen I box readers.
- Regroup the tools. Twenty unused tools are gone, and `tests/test_tool_paths.py` fails when docs, workflows or code name a `tools/` path that does not exist. Install checks are now `tools/check_install.py package|installer|python-install|runtime|installed-wheel|smoke|prepare-data`, and container checks are `tools/check_container.py compose|quickstart|first-run`. Cartridge checks are `tools/verify_cartridge.py managed-app|managed-cable|cable-session|cable-fixtures|gen2-probe|gen2-clock|gen2-save|gen2-trading`, and `tools/maintain.py compress-backups` replaces `compress_release_backups.py`. The ten release tools are now `tools/release.py check-pins|finalize-pins|pin-pokecore|check-pokecore|version|floating-tags|check-gates|assemble|check-image`, and the release workflow falls back to the old tools for older tags. `tools/README.md` lists every tool.
- Install Chromium for the CI browser tests without apt. `playwright install chromium` no longer goes through the Ubuntu mirrors, so a mirror outage cannot fail the browser shards.

## 0.6.2

- Publish the container image for linux/arm64 as well as linux/amd64, so it runs on a Raspberry Pi 4 or 5, an ARM NAS or an Apple silicon Mac without emulation. The release workflow builds and tests each architecture on its own native runner, pushes each as `<version>-linux-<arch>` and joins them into one multi-platform tag, then checks anonymously that the tag serves both and that each pulls the tested image ([#269](https://github.com/afk-sapien/PokeSim/issues/269)).

- Add app store templates for Unraid Community Applications, CasaOS, Umbrel and TrueNAS community apps in `deploy/stores/`. Each runs the release image with one data folder, drops every capability and takes the same `PUBLIC_URL` and ntfy settings as the quickstart. None has been submitted to its store yet ([#273](https://github.com/afk-sapien/PokeSim/issues/273)).

- Add `tools/release_version.py`, which moves every pinned version in the Compose files, installers, docs and store templates with one command, and whose `--check` lists any pin that differs from the package version. CI and the release workflow fail on such a pin, so a release can no longer ship a quickstart that installs the previous version ([#271](https://github.com/afk-sapien/PokeSim/issues/271)).

- Start the README with a three command quickstart, the note that ROMs are not included, and what the app needs: at 4x speed, 5 to 20% of a core and about 300 MB of memory for a Red, Blue or Yellow adventure, about 150 MB for Gold, Silver or Crystal, and about 170 MB for the Library ([#275](https://github.com/afk-sapien/PokeSim/issues/275)).

- Keep Red, Blue and Yellow runs out of the Rocket Hideout B1F door before its Rocket is beaten. The map data draws the door to the elevator open, but the map script keeps it shut until that Rocket is beaten, so a run walked back and forth between B1F and B2F. Routes to the elevator now take the B2F spin maze while the door is shut, and the lift leaves for B2F on the way out ([#263](https://github.com/afk-sapien/PokeSim/issues/263), [#267](https://github.com/afk-sapien/PokeSim/issues/267)).

- Keep the heal goal in front on every step while a heal is under way, in all six games. Before, a battle or nurse dialogue on the way to a Pokémon Center ran under the story goal, so the run could turn back mid trip. An errand under way, a heal or a shop trip, now also stays the goal through warps and menus until the next errand decision ends it ([#258](https://github.com/afk-sapien/PokeSim/issues/258), [#261](https://github.com/afk-sapien/PokeSim/issues/261), [#265](https://github.com/afk-sapien/PokeSim/issues/265)).

- Stop Red, Blue and Yellow leaving the Safari Zone or a dungeon to sell. Inside the Safari Zone, a pickup or detour keeps bag room for HM03 and the Gold Teeth, and a crowded bag starts a selling trip only once those no longer fit. Caves and Team Rocket buildings keep two bag entries free for story items, and a restock starts there only for a full bag or no balls ([#256](https://github.com/afk-sapien/PokeSim/issues/256)).

- Stop Gold, Silver and Crystal choosing Blackthorn City's Pokémon Center through Ice Path. Healing stands down inside the cave, so the trip stepped in, handed back to the main goal, stepped out and chose Blackthorn again. A center whose known walk passes through Ice Path is no longer a healing choice ([#254](https://github.com/afk-sapien/PokeSim/issues/254)).

- Count battle experience as progress for every goal in the replay audit, and a heal that restores HP, status or PP as support. Wild battles on a training detour ran under the goal the detour came from, and every heal counted as waste. Play is unchanged.

- Require PokeSim Core 0.11.0. Add `tools/stage_ladder.py check`, which reads each rung's save with Core's save summary and fails when the stage it reads as is not the stage its folder names. For Gold, Silver and Crystal the rung before Red reads as Kanto entered, and the post-game rung reads as Red beaten. Play is unchanged.

- Let headless Red, Blue and Yellow runs play Fair wild DVs. `tools/replay_audit.py run` and `tools/find_stalls.py` take `--fair-wild-dvs`, which rerolls every wild encounter's DVs as an adventure with the setting on does. Before, batches and replays always kept the cartridge's correlated DVs, so they played differently from such an adventure. The rerolls are keyed by the seed, or by an adventure's own key, which replays that adventure's encounters exactly. Adventures play as before.

- Count a PC visit that brings a trainee into the party as progress in the replay audit. Preparing a Pokémon for training swaps it in from a box, which keeps the number of Pokémon held, so the audit counted every such visit as wasted. Randomized Gold has more trainees to evolve, such as Mankey, which is most of why its wasted share looked higher. Play is unchanged.

- Add `tools/stage_ladder.py gate`, which plays 30 game minutes from every rung of every ladder, ten at once under the load gate, and compares each rung's stalls, errors and wasted share with a stored baseline. It exits 1 on a new stall, more errors, or a wasted share more than two points higher, and keeps a bundle for each stall. Every release now runs it before the release soak. Play is unchanged.

## 0.6.1

- Add `tools/stage_ladder.py`, which keeps a ladder of saves, one for each stage of a game, so every stage can be replayed after a change. `snapshot` plays a fresh game headless and keeps a save the first time it reaches a rung: a new game, 2, 4, 6 and 8 badges, the first Elite Four room before any Hall of Fame, and post-game. Gold, Silver and Crystal also keep the first return as Champion, the arrival in Kanto and the first visit to Mt. Silver before Red, and their post-game rung follows Red. A randomized ladder keeps a new game, 4 and 8 badges and the first Elite Four room. Each rung is a stuck scenario folder written compressed. A stall on the way keeps a bundle and the run goes back to the save before it. `adopt` keeps an existing save as a rung. Headless runs in all six games now boot the patched cartridge when `RANDOMIZER` is set, as the managed worker does. Before, they booted the clean cartridge with randomized policy tables, so the replay audit's `--randomizer` option played a clean game. Gold, Silver and Crystal headless runs can now start a new game and write a checkpoint, and Red, Blue and Yellow ones can write it compressed. Play is unchanged.

- Keep every stall bundle in `tools/stage_ladder.py snapshot`. A second stall noticed in the same game minute after a reload wrote over the first bundle, and now gets its own folder with a `-2` or later suffix. Dropping an old rolling save now removes its manifest too.

- Stop Gold, Silver and Crystal restocking at Mahogany Mart's pharmacist during the Rocket hideout. Once the player agrees to help Lance he only talks about Lance and sells nothing, so the restock and the hideout passwords took turns at his counter forever. His counter now counts as closed from then on, and the run restocks elsewhere. Red, Blue and Yellow play as before.

- Let Gold, Silver and Crystal walk the Olivine Port pier to the S.S. Aqua. A carpet tile at the top of the gangway has no warp on it, but navigation treated stepping off it as a warp and avoided it, so the pier looked cut off and the run walked in and out of the port entrance until it gave up. Only a carpet with a warp on it is avoided now. Red, Blue and Yellow play as before.

- Name the real cause when a managed worker is not ready in time. The supervisor read the worker log while another thread was still adding lines to it, so a line arriving at that moment raised "deque mutated during iteration" and hid the start failure. It now reads a copy.

## 0.6.0

- Stop Gold, Silver and Crystal swapping their first two Pokémon back and forth at a PC during the Lugia or Ho-Oh quest. The quest puts its sleeping move user in front, then a visit to free box room took over the goal and the level reorder put the strongest Pokémon back, so each step only swapped the lead and the visit never went on. The sleeper now keeps the lead while a box release or box change runs and on any step the quest made. Red, Blue and Yellow play as before.

- Count a Kanto Marathon checkpoint as progress in Red, Blue and Yellow stuck scenarios, as a Johto Marathon checkpoint already is in Gold, Silver and Crystal. A race earns nothing else and runs longer than a scenario's 20 minute quiet window, so a Red dojo return and a Yellow marathon save failed while the player was racing and then walking to Saffron. Play is unchanged. Local test runs now use up to 10 workers, and `tools/load_gate.sh` has five test slots.

- Stop journal attachments from growing without a limit. Routine journal entries now keep their screenshot, save and save manifest only for the newest 500 in each adventure, set by the new `EVENT_ATTACHMENT_KEEP` (`0` keeps all). Older ones lose them oldest first at each autosave, in Red, Blue, Yellow, Gold, Silver and Crystal. Milestones, the notable entries of priority 4 or 5 such as badges, League wins, the Elite Four, new Pokédex entries, evolutions and hatches, keep theirs forever, and every entry keeps its text. Gold, Silver and Crystal journal save manifests are now written compressed, about a third of their 28 KB, and the startup pass compresses the ones already on disk. A release older than this one cannot read a compressed manifest, so after a rollback those entries cannot be rewound to. Custom rewards and Champion counter purchases also kept a 167 KB save each in `custom-rewards/` after they were delivered, and nothing read it again. Finished ones are now removed at each autosave. `EVENT_RETENTION_DAYS` still defaults to `0`.

- Move to PyBoy RS 0.1.4. A save made with sound off could not be loaded again once the game had written the divider register, and the load failed with "Invalid scheduler state". Yellow writes that register often, so a checkpoint made a few frames later was lost. Saves made now load again. A file that 0.1.2 already wrote this way stays broken and still fails to load. The wheels, the lock and the image's emulator source archive all point at the 0.1.4 release.

- Fix three flaky checks. A stuck scenario replay whose worker process dies, as one did with a segfault inside the interpreter, broke the whole process pool, and every scenario still in it failed with a bare BrokenProcessPool. `tools/stuck_scenarios.py run` and the scenario tests now play those scenarios once more in a fresh pool, and a scenario that dies twice fails by name. A scenario that raises now fails alone in the tool too, instead of ending the run. The planner step budget test timed steps against fixed milliseconds, so slow or busy CI runners failed it at 6 to 16 ms. Each step is now timed next to a fixed piece of reference work, and the 5 ms median and 50 ms slowest step budgets grow by how much slower that work ran than on a workstation. The supervisor readiness test gave its worker 1.5 seconds to start and print, which a loaded macOS Intel runner missed. It now times out only once the worker's last line has arrived.

- Stop counting long Red, Blue and Yellow battle turns as screen recoveries. A battle decision had 900 frames to complete from the moment it was made, and the clock kept running after the game had taken the move. A knockout with a forced switch, a League move animation, a level up or the text at the end of a battle ran past it, so the run pressed B and dropped its decision in the middle of a turn that was going fine. These made up almost every Gen I recovery. The clock now stops once a shortcut hands the decision to the game, and a decision the game never took is still recovered after 900 frames. Gold, Silver and Crystal play as before.

- Plan the Victory Road boulders in Red, Blue and Yellow from the cartridge's own switch squares. The five switches and their flags are now read from the game scripts into the gate table, and any loose boulder on a floor is planned against any switch still open, in any order, with the shortest plan kept. A floor where no boulder can reach a switch from here pushes one aside first, and a corridor walled off from every ladder that leads on pushes its boulder out of the way. The hand list of boulders, switches and clearing squares is gone, and so are the coordinate boxes that sent a run north of the passage to the east corridor ladder. A run on the League side now heads for the southern entrance whenever no open route reaches it. Gold, Silver and Crystal play as before.

- Retire the last Red, Blue and Yellow goal timers in the overworld. Teaching Surf or Strength from the bag is now a candidate worth the move it gives, its share of a level 100 credit by the battle power it adds, so it goes when that is worth more per frame than the goal under way, and it pays its frames again to cut into a project. The 3600 frame teach timer is gone. A teach is tried once for a partner and its moves, and the best teach is scored again only when the party or its HMs change. A partner's training detour in nearby grass now lasts until the partner gains a level, instead of a fixed 2400 frames. It still ends after 2400 frames without any experience, or when the partner leaves the party. Gold, Silver and Crystal play as before.

- Take the wait before a missed legendary returns from the planner's shared backoff in all six games. It is still 36000 frames for each miss in a row, at most 180000, and older saves keep their waits. The Red, Blue and Yellow retreat from a legendary with no balls left, or after 50 throws, is now a rule of the resource ledger. Both play as before.

- Give the hunt's run from wild battles real scenario coverage in all six games. Red, Blue and Yellow stuck scenarios can now take a species out of the Pokédex, hold the first badges and set story events by name. A scenario can wait for a Pokédex entry by number (owned:46), which counts once two reads in a row show it, and can ask for a least number of run attempts (min_flees). Three new private scenarios use this. A weak Red party with Cut hunts Paras on Route 2 for a Cut carrier, a Yellow Hall of Fame save hunts Paras again, and a Gold postgame save hunts Mareep on Route 42. Each one runs from most of the other wild battles on its way.

- Let the goal under way decide whether Red, Blue and Yellow fight, run from or catch a wild Pokémon, through the same battle stance as Gold, Silver and Crystal. Pokédex, partner, repeat and high DV hunts, searches for a Cut, Surf or Strength partner and legendary expeditions run from every wild battle they cannot catch from, and the walk to the Cable Club runs too. Gym and partner training fights. Any other goal fights until its party falls under the Gen I heal line, which is now the battle stance's HP and PP budget, then runs on its way to heal. A Pokémon the collection wants is still caught and a shiny the run cannot catch is still run from, whatever the goal. A battle where running failed twice is fought out, a shiny too. The legendary expedition's own rule for running from other Pokémon is gone, and so is the shiny half of the legendary retreat. The replay audit now counts Red, Blue and Yellow run attempts and failed runs for each goal row.

- Let the goal under way decide whether Gold, Silver and Crystal fight, run from or catch a wild Pokémon. Travel runs from plain wild battles, training fights them, and every hunt catches its target and runs from the rest, so Pokédex, carrier, better-copy and shiny searches meet their next encounter sooner. Any other goal fights until its party falls under the heal line or runs out of attack PP, then runs on its way to heal. A wanted Pokémon is still caught and a shiny the run cannot catch is still run from, whatever the goal. A battle where running failed twice is fought out. The check for the walk to Olivine before a Battle Tower challenge and the shiny session's own flee rule are gone, replaced by these goal kinds. Red, Blue and Yellow play as before. The replay audit now counts run attempts and failed runs for each goal row.

- Let Gold, Silver and Crystal stuck scenarios edit their save. The party and money edits work as in Red, Blue and Yellow. A Gen II scenario can also take species out of the Pokédex, run the cartridge clock forward to an hour or a weekday, fill every free box slot with copies of one stored Pokémon and offer the Battle Tower again with no level cap resting. A scenario can now wait for what the planner does as well as what the player achieves: a ladder pick, a timed hunt or a stand-down, by name. It can keep playing for a while after that, wait for a later event and fail on a retry loop, the same goal standing down more than three times in a row. Two new private Crystal scenarios use this. One hunts Sunkern by day, the other has a Battle Tower team with no box room. The Crystal Tower no longer raises once its room stand-down ends. The next team choice read the room key as a level cap.

- Let the utility arbiter climb the Gold, Silver and Crystal collection ladder. Each rung, from the Super Rod and move tutors through gifts, trades, the contest, breeding, training, legendaries and Pokédex hunts to the postgame, now offers a candidate with its value and expected frames, and the arbiter keeps the best of them. A rung that loses leaves no trace, so its plan is made again next time. The Day-Care walk and the wait for the clock are passive candidates, so they run only when nothing else is offered and never win over real work. A rung that cuts into the one under way pays for the walk back to it. The 18000 frame hunt retry, the 50000 frame Battle Tower retry and the rules that held a hunt or a League run back while a timed catch was coming are gone. A hunt with no tile to stand on and a Tower with no room now stand down on the planner's own backoff, and a timed catch counts as a passive candidate worth its new entry. The shop trip no longer skips a fixed list of maps. It weighs its walk against how much the bag needs it and never breaks off an ice or boulder puzzle, a story dungeon or the League, which the map data now names. Red, Blue and Yellow play as before.

- Require pokecore 0.10.2.

- Take the open way south from Route 23 in Red, Blue and Yellow. The route search counts Victory Road boulder switches that are still unsolved as solvable, so a detour or a new goal on Route 23 could route through Victory Road to the Indigo Plateau, and inside Victory Road only open gates count, which sent the player straight back out. A Red postgame save walked in and out of Victory Road for 90 minutes. Route 23 now tries the route through open gates first and falls back to the full search when there is none.

- Sell from a full bag at the Indigo Plateau shop in Red, Blue and Yellow. Outside, a full bag planned a trip to the nearest shop, and inside the lobby only the League supplies counted, so a player with enough balls and medicine turned around at the door. A Red postgame save walked in and out of the lobby for 90 minutes.

- Count each Johto Marathon checkpoint as progress in Gold, Silver and Crystal scenario replays. A race takes about 40 game minutes and earns nothing else on its way, so a scenario with a 15 minute quiet window called a running race a stall. The runtime stall watch already counted it as progress. A scenario replay that raises now fails on its own with the traceback, and the others still run.

- Let the utility arbiter weigh the Red, Blue and Yellow overworld goals. The story, the collection plan, the project under way, ground pickups, party swaps, HM and TM teaching and Champion counter trips are now candidates, and the arbiter keeps the best of them. The lists of goal keys that each source skipped are gone, replaced by one table of goal kinds. An errand under way, such as a restock, a heal or a TM trip, is not cut into by anything but a step of the same errand. A failed precondition, such as a hurt party or a full box, still puts its fix first. A TM trip is now worth the move it gives, its share of a level 100 credit by the battle power it adds, and it cuts into training only when that is worth more per frame. The 18000 frame check and 3600 frame teach timers for TMs are gone. Options are scored again only when the party, bag, purse or Champion offers change, a bought TM is taught at once, and a trip that stalls stands down on the planner's own backoff, so the next best purchase can go. Gold, Silver and Crystal play as before.

- Free a box slot in Gold, Silver and Crystal when six are in the party and every box is full, as Red, Blue and Yellow do. A boxed spare holding an item a plan wants was only offered with the item taken off first, which needs a free party slot, so it could never go. It may now go with its item while the bag or another Pokémon keeps a copy. The last copy of a wanted item still never leaves, and stranger copies, gifts, legendaries and the party stay as before. A live Silver adventure had 280 of 280 slots full with 23 spare Snorlax each holding Leftovers, so it could not start a better-copy hunt and ran the League again and again.

- Keep training the trainee in the party before a boxed one comes out, in all six games. In Red, Blue and Yellow a boxed trainee is now offered only when it sits in a higher tier than every party trainee, such as one still short of its level 100 credit. In Gold, Silver and Crystal a party copy within 2% of its species' best potential is trained instead of a boxed best copy. Each switch took a PC trip of about 10000 frames that the walk price did not show. Silver hatched Cyndaquils one after another and trained each to a level 20 Quilava while a boxed Quilava 0.3% stronger kept the party one from training. On a seeded batch PC trips fell from 32 to 12 in Red, 45 to 9 in Yellow and 15 to 6 in Silver, and wasted frames fell in every game but Blue, which played the same.

- Let the utility arbiter decide the Gold, Silver and Crystal postgame. The random rotation, its weights and its recent list are gone. Training now goes ahead of better-copy hunts, as in Red, Blue and Yellow, through the same hunt tier. A better-copy hunt is worth each catch's expected drop in the best DV tail, for the catches it takes to find one better copy, and it ends at that first better copy, so the arbiter weighs the next one afresh. The three catch cap is gone. A shiny search is filler and still runs ahead of a League run, which stays the last fallback. Its 100 encounter cap, its hour limit and its two activity break are gone. It now runs until it meets a shiny or stalls, each wild battle met counts as its progress, so it stands down only when its map stops giving battles, and the arbiter is asked again after each of its battles. A due marathon now has a tier of its own in all six games: once eligible and past its six hour cooldown, it outranks better-copy hunts and training, while missing Pokédex entries and urgent supply projects still go first. In Red, Blue and Yellow that also puts every new Pokédex entry ahead of training, since the race sits between them. Older saves load and drop the rotation's state.

- Require pokecore 0.10.1. Core now refuses a cartridge that is not a Pokémon game before reading it, and the planner catches that refusal for its unpriced catch costs instead of any error. A Pokémon game whose tables fail to read still stops the plan.

- Let the utility arbiter decide Red, Blue and Yellow side projects after the Champion. Each candidate now carries its value from the approved weights and its expected frames, the walk plus the catch, and the arbiter picks the most value per frame. The fixed priorities, the new entry and last rematch filters, the rematch weight, the per-project cooldowns and the 600 frame gap between projects are gone. A plan that finds nothing is not drawn again until the Pokédex, bag, boxes, party, flags, map or purse change. A legendary counts as a new entry only while the Pokédex lacks it. Training for a family that already has its level 100 credit is now filler. Training toward a credit goes before any hunt for another copy of a registered species, quality or plain, since at the approved weights a quality catch earns about ten times what a training step earns per frame and Red's training share fell from 57% to 2%. A training step is priced by the experience its trainee's growth rate needs, not by a flat price per level, since Red trained a level 50 Dragonair on Route 23 ahead of level 25 partners and walked to the Pokémon Center every few battles. A partner whose attacking moves hold fewer than 20 uses between heals is no longer trained. A Red Chansey whose only attack was Double Slap trained for 600000 frames and walked to the Pokémon Center a hundred times. Catch costs come from the cartridge's own grass, water and fishing tables, read once per adventure through pokecore 0.10.0, so a randomized cartridge prices its own slots. Each catch also pays a fixed 30000 frames for the battle, the throws and the walk between encounters, which matches what postgame hunts took on three Red and three Yellow saves. A hunt now buys up to 30 balls while the purse stays above what the ledger still needs, since Red hunts threw about five Ultra Balls a catch and walked to a mart after every catch with 15. A hunt whose purse cannot buy its balls no longer walks to a mart for one or two, and it ends once fewer than five are left, so a rematch can refill the purse. A Yellow hunt for Growlithe in the Pokémon Mansion spent its money at Cinnabar, then searched with no balls. The committed Gen 1 wild table and `tools/gen1_wild.py` are removed. Gold, Silver and Crystal read their wild rows through the same module and play as before. Older randomized adventures load, replay and accept their share codes as before.

- Show what the bot is working on in all six games, in a new panel on the Stats page: the current goal, the share of game time each goal took and the most recent stand-downs, each named after the goal that was running. Counting starts when this version first runs an adventure and is saved once a minute. `/api/statistics` adds a `goal_time` object in both generations.

- Add the Johto Marathon to Gold, Silver and Crystal. The course runs from New Bark Town to Ecruteak City and back through Cherrygrove, Violet, Azalea and Goldenrod, with 10 checkpoints, each on the tile below a Pokémon Center door or Elm's Lab door. Every leg is on land and walks both ways, so no leg needs Surf and no ledge blocks the way back, and the runner never flies or surfs once past the starting line. The way to New Bark Town is not timed, so the player may fly or surf there, which a player in Kanto needs. It becomes eligible once the player is Champion, has finished four postgame activities, has Cut in the party and has Sudowoodo off Route 36. It keeps the Kanto Marathon's six hour cooldown, 50 minute budget and two minute idle limit. Both courses now run on one engine, which takes a course's checkpoints and name, so Red, Blue and Yellow play exactly as before. Gold, Silver and Crystal get every part the Kanto Marathon has: the objective with the next checkpoint and race clock, journal entries with screenshots at the start and finish, the finish report, personal best and record announcements, and the marathon panel and Marathons completed count on the Stats page. The panel is named for the course. `/api/statistics` now sends a `marathon` object and a `marathons` count in both generations.

- Count money earned and spent in all six games, in a new Money earned and spent panel on the Stats page. Each change in the purse is counted once, by source: prize money is any rise during a battle, Pay Day included, other income is any other rise, the blackout penalty is a drop within 30 seconds of the whole party fainting, and shops and fees are any other drop. Counting starts when this version first runs an adventure, and the panel says from when. `/api/statistics` adds a `money_flow` object in both generations.

- Answer a page asked for in the moment an adventure starts with a short "starting" reply, status 503 and a retry hint of two seconds, and log one line. The library still listed the adventure as stopped while its worker came up, so the page tried to open a read only view, failed because the adventure was running, and logged a full traceback.

- Show how fast each adventure catches, in all six games. Collection details on the Stats page now give catches per hour of simulated playtime and wild encounters per catch, and the Pokémon page gives wild encounters per catch for each species. When catches were only counted from part way through, the pace says it is set against all of the playtime. The Collection and League history chart now starts with badges, out of 8 in Red, Blue and Yellow and 16 in Gold, Silver and Crystal. A new Shiny log lists each shiny seen or acquired by species and date. Shiny receipts now keep their date, and receipts from before this change show Date unknown. `/api/statistics` adds `collection_records.rates` and `collection_records.shiny.log`, and each species on `/api/statistics/activity` adds `per_catch`, in both generations.

- Run the utility arbiter in shadow mode in all six games. Where the planner already picks a goal (the Red, Blue and Yellow collection pick and overworld chain, and the Gold, Silver and Crystal journey ladder, hunt pick and postgame rotation), it now also builds the arbiter's candidates and records what the arbiter would have picked, while the current order still decides. The approved weights live in one place: a new Pokédex entry is one unit, a first level 100 credit and a first perfect copy half a unit each, a better copy half the expected drop in its best DV tail, and a rematch its prize while the purse is short and a small constant otherwise. The comparison goes only to the log and to `tools/replay_audit.py`, which now reports per game how often the two agree, the share of frames by the kind of goal the arbiter would have chosen and the kinds of disagreement. Shadow code runs only at those picks, draws no random number, is never saved and logs a failure once without stopping the run. Nothing acts on it yet, so no game plays differently.

- Bring the Gold, Silver and Crystal Stats page in line with Red, Blue and Yellow. Their history no longer records a Kanto Marathon count of 0, since the race is Red, Blue and Yellow only. Their steps chart is now named Steps walked, since it charts every step the cartridge counts, not a sample. Their history now thins out after 30 days to one row a day, as Red, Blue and Yellow history does, so it stops growing by one row an hour. Their collection charts wait for two matching reads, so a box read in the middle of a PC transfer is not charted. A spare that a release visit, training or a team change lets go now gets a journal entry, as it does in Red, Blue and Yellow. Only releases for link preparation had one before.

- Keep lifetime tallies of faints, blackouts, trainers defeated, evolutions and releases in all six games, with a trainer win rate, in a new Battles and moments panel on the Stats page. Each one is counted as its journal entry is written, so pruning old entries no longer loses it. An adventure from before this change starts from the entries its journal still holds, once, and the panel says from when if older ones were already pruned. A blackout counts as a trainer loss unless its entry names the wild Pokémon it was fighting, which both generations write in a wild battle. `/api/statistics` now sends a `tallies` object in both generations.

- Add a shared cost model to the planner. The cost of a search, the walk to its map plus the battles it takes to meet what it wants, now lives in one place for all six games, and Gold, Silver and Crystal get exactly the costs they had. Nothing else reads it yet, so no game plays differently.

- Add a utility arbiter to the planner, shared by all six games. It takes candidate goals in four tiers (story, upkeep, progress and filler), picks the highest tier first and then the most value per frame, counts the frames lost by cutting into a running goal, never picks a passive wait such as Day Care steps, and breaks ties on the goal key. It can also report how its pick differs from the goal the current planner chose. Nothing uses it yet, so no game plays differently.

- Stop counting the heals, restocks and box changes a Red, Blue or Yellow project needs, and the walk back from them, against its two minutes without progress or its expedition budget. A hunt in Seafoam Islands walked to Cinnabar for a box change, a Route 23 fishing trip went back to Viridian three times to heal, and a hunt in Mt. Moon walked back from a restock in Saffron. Each stood down on the walk back. A Yellow hunt on Route 21 ran out of its expedition budget after three box changes. Maps first reached on such a trip no longer count as a new route either. The walk back ends on the map the trip left from, and a walk back longer than the trip, or than two minutes, counts again. Gold, Silver and Crystal already spend a hunt's or training trip's budget only while that goal is active.

- Stop counting wild battles on the way to a Gold, Silver or Crystal hunt's map against its search budget. A Gold hunt fishing for a better Goldeen in Silver Cave Room 2 walked back through Room 1 after each trip to the PC, and the cave battles there spent the whole budget, so the hunt stood down on all three seeded replays while Goldeen bit at 70%. Battles on the hunt's own map still count.

- Weigh what a Gold, Silver or Crystal hunt for a better copy is worth against what it costs. A catch is worth half the expected drop in the species' best DV tail, and a hunt now runs only while its next catch earns at least as much per decision as a species met in every battle earns down to the top 5%. A rare species therefore ends its hunt at the first good copy, and a species whose next catch would not pay is never hunted, so its best copy goes to training at once. A 5% Larvitar on Mt. Silver used to take three catches every time, and its run of luck moved Silver's wasted frames by more than ten points between two seeded replays. Hunts now also pick the species whose next catch earns the most per decision, not the one with the worst best copy. The rate counts what the hunts for each species have actually met: a dry run stretches the expected decisions per catch, so a hunt that is not finding its species ends cleanly before its stand-down budget runs out, and later hunts pass it over. The postgame shiny search is now filler and runs only once no better-DV hunt or training is left. Each 100-battle outing took about 150,000 frames and almost never found a shiny. A wild shiny met at any time is still caught.

- Give each hunt its own row in the `tools/replay_audit.py` report. One goal key covers every hunt, and the row took the first description it saw, so a Silver row named for a Girafarig on Route 43 also held a Larvitar hunt on Mt. Silver, the other quality hunts and every shiny session. Runs now record a row per hunt kind and target, such as `collection_hunt quality Larvitar`, with all shiny sessions in one row, and a row per trainee for training. Red, Blue and Yellow rows now show their goal titles too. Run files from before this change keep each hunt or training goal in one row marked `(all)`, since they hold no split.

- Stop counting the catch against a Gold, Silver or Crystal hunt's search budget. A hunt gets three times the decisions its encounter rate predicts, but the battle with the Pokémon it wants counted too, and a dozen balls at a Golduck at full health took more decisions than the whole search was expected to take. Two Gold hunts for better copies stood down in the middle of that battle. Battles with an item carrier still count, since most carriers hold no item.

- Keep a Red, Blue or Yellow Kanto Marathon going through a release visit. The marathon still runs its race clock while another goal's PC visit holds it, but that visit also counted as two minutes without progress, so a long one deferred the marathon before it resumed. Now that releases reach every slot, one Red adventure started a release visit right at the start line and lost its marathon that way.

- Take the chosen Hitmon at the Fighting Dojo in Red, Blue and Yellow. The gift walk goes from the Karate Master to a ball under one goal, and the stall timer from the battle kept running, so it ran out beside the ball. The recovery step then walked and pressed A at random and could take the other Hitmon. The project then waited for a ball that was gone until it stood down. Any goal whose targets change now restarts the stall timer, a ball is no longer approached from the tile under the other ball, and a gift or static Pokémon that leaves before it joins ends its project at once.

- Add `--reseed-goals` to `tools/replay_audit.py` for comparing two code versions. A small timing change early in a replay used to shift the game's random numbers, so a later hunt caught or missed by luck, and one Silver comparison moved the wasted hunting frames by 87,000 for that reason alone. With the option each goal start on a save gets the same encounter rolls in both versions, seeded from the save, the goal and how often it started before. The audit also reads linked trainer ids from `AUDIT_PARTNERS` and lists each Pokémon a Gold, Silver or Crystal release visit let go. The application never reseeds a game.

- Require pokecore 0.9.5. A nickname received in a trade can hold a text command such as <CONT>, which stops Bill's PC list as it draws. Core now presses through all nine such commands once it can read the stack, so releases, withdrawals and trades reach every Pokémon stored after such a name in all six games. Red, Blue and Yellow used to skip those Pokémon, and Red's live adventure kept every spare stored after WETFUND in Box 11. Every game now passes the stack pointer to Core's PC menus. Gold, Silver and Crystal never passed it, and Yellow's PC did not open without it. When the stack pointer is missing, PokeSim still keeps away from the slots Core cannot reach: in Red and Blue the name and every slot after it, in Yellow its whole box, and in Gold, Silver and Crystal any box holding such a name.

- Release only the player's own Pokémon and copies from linked adventures in all six games. A Pokémon from any other trainer stays in the box, as do legendaries and the player's own gifts and fossils. A trainer id counts as linked once a Pokémon from that trainer arrives in a completed trade, or when the coordinator lists it with its collection requests. Releases also take spares from the open box first, so fewer visits change boxes. Gold and Silver do not record where a gift or event Pokémon came from, so those games cannot tell them apart and only Crystal keeps them. A wanted held item never leaves with its holder, and a cheap one still may. Gold, Silver and Crystal now count free party slots as room when deciding to start a release visit, so depositing a training partner no longer starts another one. The internal inventory now reports the player's trainer id and collection requests accept a `partners` list. Gold, Silver and Crystal can still stall on a nickname that ends in a text command in Bill's PC list, which Red, Blue and Yellow already avoid. A later change fixes that in all six games.

- Require pokecore 0.9.3. Core now names the title screen and the main menu, which it used to read as the overworld. A Gold, Silver or Crystal menu task that finds either screen ends at once and presses nothing. Core 0.9.2 also read Bill's PC, battles and dialogue in Gold and Silver as the title screen, so box changes stalled and the PC release visits repeated. 0.9.3 reads them correctly.

- Let Gold, Silver and Crystal replays buy at the Champion shop. The headless runner never added the planned TM or supply to the clerk's list, so each visit ended "This mart does not sell that item" and stood down, and the replay audit counted those stand-downs against the planner.

- Count a Pokémon let go at the PC as progress in the planning monitor and the replay audit. A release visit frees the slot the next catch needs, but the audit counted Gold and Silver release visits as wasted frames.

- Stop Gold, Silver and Crystal planning during the start of a wild battle. The battle transition draws over the map the plan reads, so a postgame hunt saw no grass and switched to "Wait for the encounter map to finish loading", and a Pokédex hunt dropped its target as if it had no route. The wait then lasted the whole battle, so most postgame hunting showed as waiting. The hunt that met the Pokémon now carries on through the battle.

- Count more Gold, Silver and Crystal purchases, catches and trades. Drinks from the Goldenrod and Celadon vending machines, Moomoo Milk and the Mahogany RageCandyBar now count as purchases with their item, as the Goldenrod Underground bargain shop already did. The Pokémon kept at the end of a Bug-Catching Contest now counts as caught on the Pokémon page and in Total caught. A cable session that trades more than one Pokémon now counts every one of them in traded in and traded out, where before only the first exchange counted.

- Show how long ago the last achievement was on the Gold, Silver and Crystal Live page. It always read "just now" before. Stats → Items now names the Red, Blue and Yellow Champion shop counter at the Celadon Dept. Store, as it already did for Goldenrod. A new test compares what both generations send to the Live, Statistics and Items pages, so a field one generation fills and the other leaves empty fails unless it is listed with a reason.

- Require pokecore 0.9.1. Gold, Silver and Crystal randomized adventures that shuffle trainers now give each new Pokémon a fitting move set, where before it kept the moves of the Pokémon it replaced. A share code still gives the same Pokémon as before.

- Count Gold, Silver and Crystal custom gifts in Total caught and Pokémon caught, as Red, Blue and Yellow do. A new level 100 species or perfect find now reaches the progress history and the day and week level 100 counts right away, instead of waiting for the next journal entry. The Marathons completed chart, which stayed at zero, is hidden for these games since the Kanto Marathon is a Red, Blue and Yellow race.

- Let the strongest Pokémon lead again in Gold, Silver and Crystal once every roaming beast is caught. The beast search kept its sleeper on record after the last catch, so a Crystal team led with a level 20 Charmeleon on each return to Sudowoodo, lost in Victory Road and walked back to heal over and over.

- Keep Gold, Silver and Crystal walking to the same Pokémon Center when two are equally near. At Rock Tunnel the choice swapped each time the player crossed the warp to Route 10, so a trip to make room in storage walked in and out of the tunnel forever.

- Stop Red, Blue and Yellow jumping a ledge on a short detour from the route. On Route 22 a detour over a ledge sent the League return around the whole route, again and again, until the rematch gave up and the adventure waited for its next try.

- Add one resource ledger for bag entries, box and party slots and money in all six games. Gold, Silver and Crystal now use it to pick the item put in the PC when a held item has no free bag entry to come back to, with the same choice as before. Red, Blue and Yellow read it beside the fund check and log where it would sell a different item. Later changes move the separate bag, box and money rules onto it.

- Keep the field moves Gold, Silver and Crystal never replace in one place on the resource ledger, shared by taught machines, level-up moves, the Champion shop TMs, training, trades and the Battle Tower. The moves kept are unchanged. A Move Deleter visit now names the field move it makes room for, where it always said Waterfall.

- Move the Red, Blue and Yellow shop onto the resource ledger. What a crowded bag sells for room, what sells to raise the Safari Zone fee, and the cash the shop leaves alone now come from the ledger, with the Safari fee held back as a reservation until Surf and the Gold Teeth are both in. The shop makes the same choices as before.

- Add one precondition check for goals in all six games. A goal can now say which items, badges, event flags, places and room on the resource ledger it needs before it starts, and the check answers with what is missing and the errands that would fix it. Nothing uses it yet. Later changes move the gate lists in navigation and the full box and ball checks in collection onto it.

- Generate the Red, Blue and Yellow gate table from the game scripts. The Cycling Road, Saffron, Route 23 and Cinnabar Gym gates now come from tools/gen1_gates.py, and a test regenerates the table from the pinned disassembly and fails when it drifts. The table matches the lists navigation uses today, so play is unchanged. A later change moves navigation onto it.

- Move Red, Blue and Yellow navigation onto the generated gate table and the precondition check. Each Cycling Road, Saffron, Route 23, Silph Co and Cinnabar Gym gate is now one condition on its tiles, and the separate hand-written lists are gone. Navigation closes the same gates as before, except that the Earth Badge guard on Route 23 now leaves the tiles east of him open, as the game does.

- Let Red, Blue and Yellow collection sources say what they need through the precondition check. Room to catch, a ball, Surf, the rod, the Safari fee, room to take a gift or fossil and five balls for a repeat hunt are now one requirement list per source, in place of the separate checks in the project chooser. The chooser picks the same projects as before.

- Let a Gold, Silver or Crystal clock wait ask the resource ledger for room to catch. A wait that ends in a catch now needs a free party slot, a free box slot or a spare the ledger can let go, through the precondition check, in place of its own full storage check. It waits for the same things as before.

- Free a box slot in Gold, Silver and Crystal when the party and every box are full of trained Pokémon or Pokémon holding items. Replays of one Silver and one Gold run stood still because the only spares left were trained or held an item, and those were never released. The resource ledger now ranks every spare by what it would cost to lose. A plain duplicate goes first, then a trained one or one holding an item no plan uses. When the party has a free slot, the held item is taken off and kept before the Pokémon goes, and an item a plan uses is always kept that way. A visit to the PC in all six games now frees slots until ten are open, so a run that keeps catching no longer goes back to the PC for one slot after each catch. In Red, Blue and Yellow the time spent on that visit no longer counts against the hunt it interrupted. In Crystal a spare withdrawn to take its item off now closes the PC text first, and a spare whose item cannot be taken goes back to its box instead of staying in the party. The visit also stops at ten open slots once a spare whose item is coming off is gone, where a Crystal replay kept starting the next one and released until 34 slots were open.

- Base money decisions in all six games on what the money is for. Gold, Silver and Crystal used fixed amounts for when to sell, when to keep balls, when to win League prize money and when to fund Red, and Red, Blue and Yellow ran the League for money below a fixed 10,000. The resource ledger now holds the cash reserve and any Day Care fees, and each decision asks whether the money past them pays for what it needs. A League run funds Red when the money cannot buy the Hyper Potions the bag is short of, which is 14,800 with none left, and it pays for ball money when there are fewer than four balls and the money cannot buy four of the best ball. A shop visit for balls may now spend the cash reserve. An ordinary catch now keeps the last three balls after the eighth badge too, unless the money can buy four Poké Balls back, and Sudowoodo, Snorlax, the red Gyarados and the legendaries always get a throw. Selling for ball money now keeps the TMs the Battle Tower team learns, such as Shadow Ball. Red, Blue and Yellow now run the League for money while the money cannot cover the cash reserve and ten Ultra Balls, which is about 12,300.

- Give Gold, Silver and Crystal the journal entries Red, Blue and Yellow already write. The journal now lists first sightings, faints, blackouts, trainer wins, key items and HMs, money and play time milestones and the rival's name, so the Elite Four, trainer, exploration and blackout notifications now fire for these games too. A wild Raikou, Entei, Suicune, Lugia, Ho-Oh or Celebi caught in battle now reads "Caught the legendary Suicune!" and goes out as a Legendary Pokémon notification. Faints, sightings and other timeline-only entries keep a picture but no save, and they do not count as progress for the stall watch.

- Bring Gold, Silver and Crystal settings in line with Red, Blue and Yellow. The Goldenrod Champion shop now opens to every Champion, as in Gen I, instead of only with Extra store items on. Steps between gift, trade, Sudowoodo and Snorlax returns now also reopen Bill's Eevee, Kiyo's Tyrogue, Crystal's Odd Egg and Dratini, and Kim's Aerodactyl trade, the only trade whose Pokémon has no other source. Each return shows on the Statistics page and in the journal. Red, Blue and Yellow now ask for help when a run stops making game progress, as Gen II already did, so the watchdog can show it. Gen II adventures refuse a policy other than strategic, which is the only one they play.

- Bring the Gold, Silver and Crystal Pokédex up to Red's. Each entry now has the Bulbapedia, Serebii and Wikipedia links under Read more. Where to look also lists gifts, standing encounters, in-game trades and Game Corner prizes with their coin price, and fishing spots show a Fishing tag with the rod. The optional item icon download in Settings now covers Gold, Silver and Crystal items too, so Stats → Items shows them. If you installed icons before, choose Download icons for all games to add the new ones. The trade board also shows portraits up to Celebi.

- Give every hunt, training trip and errand a time allowance that grows back when it makes progress. A project used to stop after a fixed time even while it was catching Pokémon or gaining experience, and in Gold, Silver and Crystal a hunt stopped after a fixed time whatever its odds. Now the time allowed is three times what the work is expected to take, and a catch, a new Pokédex entry, experience or a story event gives the full time back. The time spent carries over a reload. Gold, Silver and Crystal base it on the encounter rate and the maps on the way, and a training trip that gains no experience for a while is set aside too. Red, Blue and Yellow keep the time each kind of project had before. TM shopping trips count only the time spent on the trip.

- Count battles, catches, gifts, trades, purchases and item use in Gold, Silver and Crystal. The Pokémon and Items stats pages used to show "Not counted" for every Gen 2 count and only listed what was held. They now count wild and trainer Pokémon met, opponents defeated, catches, custom gifts, cable, Time Capsule and in-game trades, shop purchases, and items used up, and every item is listed. Counting starts the first time an adventure runs on this version. An adventure that was already under way says "Counting since" that date at the top of each count, and catches and earlier cable trades are counted from their own records. A blank count now says why. "Not tracked yet" means the adventure has not run since counting began, and "Not counted" is kept for reusable items, which are never used up.

- Keep Crystal's Battle Tower waits through a reload. A level the team kept losing at waited longer after each loss, but a reload while the Tower team was being put together forgot the wait and tried the same level again. Gold, Silver and Crystal now keep every stood down hunt, training, activity team and Tower level in one place that a reload carries over, and older saves keep the waits they had.

- Stop Gold and Silver hunting a wild King's Rock or Dragon Scale without end. Only 2% of wild Poliwhirl, Slowpoke and Seadra hold one, and replays of one Silver run spent about a third of their frames hunting carriers that held nothing. A carrier hunt now sets itself aside for a while once its time runs out, and other work comes first. The time allowed is three times the battles the item is expected to take on that spot, and at most two game hours. A carrier met with the item is still caught at any time.

- Run the League again only once every other postgame project is done. Blue spent 46% of its frames on rematches with its money at the 999,999 cap, and Gold spent 28% even with Pokédex, shiny and training work left. Pokédex entries, legendaries, shiny hunts, better-DV hunts and training now come first in all six games. A rematch runs when money is short or nothing else is left, so a finished run still keeps playing.

- Stop Crystal turning back to a Pokémon Center again and again on the walk to the Battle Tower. Plain wild battles on the way to Olivine were fought, so the team kept needing to heal, and replays of one Crystal run spent about a third of their frames on that walk. The walk now runs from plain wild battles the way a shiny search does. A shiny or a wanted Pokémon is still caught.
- Offer Fair wild DVs on the New adventure form for Red, Blue and Yellow. It is off by default and can now be turned on or off in adventure Settings while the adventure runs, from the next wild encounter. The randomizer is still chosen only when creating an adventure, and Settings now lists what it shuffles and its seed.

- Keep Gold, Silver and Crystal running after an unexpected error. One error anywhere in the loop used to stop the adventure until it was restarted. The error is now logged and the next step goes ahead, the same way Red, Blue and Yellow recover. The adventure stops only after ten errors in a row, or when a committed gift needs a restart to recover.

- Stop Gold, Silver and Crystal pacing Route 29 "while Lapras waits for Friday" when every box is full and nothing can be released. The Lapras, the Bug-Catching Contest and the timed wild Pokémon all end in a catch that could not be kept, and naming the wait also held back the postgame League run. Replays of one Gold run spent 98% of their frames on that walk. Those waits now count only while a catch has somewhere to go.

- Stop Gold, Silver and Crystal retrying "Give Exp. Share" without end when the bag is full. The partner in training held a Pearl, and the game refuses the swap when the items pocket has no free entry for it, so replays of one Gold run spent over half their frames on that retry. The run now stores the cheapest item no plan uses in the PC, or tosses it if the PC is full, and then makes the swap. Medicine, evolution items and held items for training stay, and Nuggets and Pearls go last since they sell for money. The same applies to taking back an Everstone or a held item before a time-of-day evolution. When nothing can go, the partner trains in the lead as it does without an Exp. Share. An item task the game refuses three times also sets the training aside for a while.

- Fix Red, Blue and Yellow giving up on Articuno, Zapdos and Moltres with "Need money or bag space for legendary capture supplies" while holding plenty of money. A bag of 20 key items and supplies left no slot for Ultra Balls and nothing the shop would sell. When the bag is nearly full the shop now also sells repels weaker than the best one held, and keeps the best one.

- Show a stopped adventure read only instead of the "not running" page. Every panel loads from the newest save, and the screen shows the last frame greyed out under a Stopped label. Nothing runs or is written, controls are hidden, and the view closes after five idle minutes or when the adventure starts.

- Stop Gold, Silver and Crystal pacing Goldenrod City while the Day Care makes an egg. One Gold run spent about a fifth of each day there while it bred spare copies. The Day Care counts the steps of any walk, so the run now trains, hunts, collects stones or does postgame work in that time and goes back only to collect the egg or swap a parent. The Goldenrod walk is left only for when nothing else is useful.

- Fix saving on Windows failing with "Access is denied" when another process was reading the same file. Windows refuses to replace an open file, so the save now retries for up to about a second before giving up.

- Stop Red, Blue and Yellow walking into the Cycling Road gates without a Bicycle. The guards at the Route 16 and Route 18 gates turn back anyone who has no Bicycle in the bag, but the route planner did not know, so a run without one paced the Route 18 gate on its way to Route 16 Gate 2F until the explore project gave up. Without a Bicycle the run now treats those tiles as closed and goes another way or explores something else.

- Add randomized adventures for all six games. New adventure can shuffle wild Pokémon and starters, and trainer parties if chosen, from a seed. Each run gets a share code such as `PSR1-RED-WS-12345` that recreates the same world, shown on the Live page with a copy button. The cartridge is patched in memory only, and the planner follows the shuffled tables. Fishing, gifts, in-game trades and fixed encounters are not shuffled.
- Require Core 0.9.0, which adds the randomizer and is now published as `pokecore`. The installers and `uv sync` remove the old `pokesim-core` package. With pip, run `pip uninstall pokesim-core` before upgrading.

- Pick the sound buffer automatically and remove the Audio mode select. Watching keeps about one second of sound and delays the live screen by the same amount. Take Control drops to about 0.1 seconds with no screen delay, and handing back grows the buffer again without a silence.

- Fix live sound going quiet for a second or more. Gold, Silver and Crystal still told the page the measured speed, so a catch-up burst read above 4.5x and its sound was cut, and the page then cleared its queue and waited a full second. They now report the speed setting like Red, Blue and Yellow, and a hole in the audio no longer clears what is queued. After a dropout sound now resumes after 0.4 seconds instead of a full second and the buffer refills by playing up to 4% slow.

## 0.5.3

- Fix Red, Blue and Yellow workers still growing after many Time Capsule trades ([#111](https://github.com/afk-sapien/PokeSim/issues/111)). Each trade with Gold, Silver or Crystal loads a fresh copy of the Gen II data, and two lookups cached their results by that copy, so every copy stayed in memory. Red held about 24 copies, about 1.8 million lists, after a day of trading. The lookups now keep their results on the copy itself, and Red's worker stays near 19,000 lists.

- Fix browser sound jumping in pitch or cutting out. The page was told the speed measured over the last second, so after a short stall the catch-up burst read as 7x and the next second as 2x. The page now hears the speed setting, or 1x when playing by hand, and smooths the bursts itself. Sound cut because the speed is too fast to hear now counts as dropped audio.

- Fix a Gold, Silver or Crystal adventure stuck for hours with "no route" to every goal after its cartridge reset. The title menu had read the save, so the game looked started on its last map, but no map was loaded and every tile read as a wall. A started game with no loaded map now presses through to Continue. Repeated failures of one goal now also add up toward a reload, which they did not before.

- Fix Red, Blue and Yellow trades failing with "The selected Pokémon cannot be identified uniquely". The trade offered the spare the game was about to release at the PC, so the Pokémon was gone a few seconds later. That spare is no longer offered.

- Fix automatic trades failing over and over when a game's party cannot make room. Each attempt picked a different boxed Pokémon and failed with "No safe unprotected reserve", or "The party has no safe reserve to deposit" in Gold, Silver and Crystal. Like a full PC, that failure now pauses automatic trades for the whole game.

- Add floating image tags ([#115](https://github.com/afk-sapien/PokeSim/issues/115)). Each release moves `latest` to the newest stable release and `0.5` to the newest release of the 0.5 line, so automatic updaters can follow releases.

## 0.5.2

- Update Pillow to 13.0.0 for its security fixes, through Core 0.7.1, which allows it. Nothing else in Core changes.

- Fix Red, Blue and Yellow workers growing to about 900 MiB over a day of play ([#111](https://github.com/afk-sapien/PokeSim/issues/111)). Every autosave rebuilt the learned map as about 300,000 small lists, twice, and each trade and reward check parsed it again, which fragmented memory faster than it was returned. The map is now saved as two flat lists of numbers, which cuts the peak during a save from about 31 MiB to 6 MiB. Older saves still load. A save written by this version starts a fresh map if it is opened by an older one.

- Fix automatic trades failing over and over when one game's PC is full. The wait after repeated failures counted each Pokémon separately, and Blue offered a different Pokémon each time, so new trades kept being planned and kept failing. A repeated full-PC failure now pauses automatic trades for that whole game until it completes a trade.

- Add `POKESIM_MEMORY_REPORT_MINUTES`, off by default. When set, each adventure writes a memory summary to its worker log at that interval.

- Fix Gold, Silver and Crystal adventures stuck in the Route 36 National Park Gate with "no route" to every goal. The officer's corner behind the counter opens only onto the warp carpets by the National Park door, and route planning treated those carpets as walls, so a trainer who stepped into the corner after a Bug-Catching Contest found no way out, and trades failed with "No reachable Pokémon Center for this offer". Route planning now walks over warp carpets and only warps from one when walking off it the warp's way, and in the stuck save the trainer walked out and went back to training.

- Fix Gold, Silver and Crystal League runs reloading the League entry save again and again at Koga. When only a level 100 Ditto was left standing, the trainer saw a battle that could never end because Transform does no damage, so it restarted the attempt before Ditto could copy the foe. A Ditto with Transform left, or one already Transformed, now plays the battle out, and in the stuck save it beat Koga. After three restarts of the same attempt without a new League win, the run is now treated as lost, so the team leaves to train before trying again.

- Add **Fair wild DVs**, an optional Red, Blue and Yellow adventure setting that is off by default. The cartridge never gives a grass or cave Pokémon shiny or perfect DVs. With the setting on, each wild encounter gets fully random DVs, while trainer, cable and Transform battles keep theirs. With it off, Statistics notes the cartridge limit.

- Bring the Route 12 Snorlax back in Red, Blue and Yellow. After becoming Champion and battling the original Snorlax, every 100,000 steps it blocks the road again, set by the same setting as gift and trade returns. The trainer walks to it with the Poké Flute, wakes it and battles it. A battle that ends without a catch waits for the trainer to leave Route 12 before Snorlax returns, so the road stays clear in the meantime. A missing Snorlax is a new Pokédex entry and goes before repeat work.

- Fix Gold, Silver and Crystal Time Capsule trades stalling at the Pokémon Center PC until "The trainer did not reach the Cable Club before the preparation deadline". When the lead had fainted and the only other party member could not enter the Time Capsule, the game refused to deposit that last Pokémon able to battle, so the PC opened and closed for the whole preparation while the partner waited at the Cable Club. The trainer now walks to the nurse first, then deposits it at the nearest PC from there. A full party also skips a reserve whose deposit the game would refuse.

- Fix the Live page totals overlapping between phone and desktop widths. From 641 to 1099 pixels the badges, registered count, areas, League wins, money and play hours were squeezed into one row, so Gen II's sixteen badges ran into the registered count and play hours were cut off. The badges now take their own row with the five readings beneath.

- Fix Red, Blue and Yellow trades failing with "The PC could not withdraw for this trade: Menu did not respond". A nickname received in a cable trade carried a text command, so the PC box list stalled on that name while scrolling and never reached the Pokémon stored after it. Red offered Muk, Kabutops and others from behind such a name in Box 11, and each trade travelled to the PC only to fail. Those Pokémon are no longer offered, and a trade that picks one stops before travelling with a reason.

- Fix trade failures that did not say which game held them up. When one side never reached the Cable Club, the reason now names that adventure. A Gold, Silver or Crystal trainer that missed its preparation deadline now reads as taking too long to reach the Cable Club, and a paused or manually controlled adventure is named as the reason, instead of both reading "could not finish safely".

## 0.5.1

- Keep counting Gold, Silver and Crystal League wins past 200. The cartridge stops recording Hall of Fame entries at 200, so a finished run kept challenging the League for a victory that never arrived, earned no rewards and raised "Stuck? N game hours without progress" every six hours. A win from Lance's Room into the Hall of Fame now counts once the cartridge stops, and each League win counts as progress.

- Let a Pikachu traded into Yellow go to the PC. Only the starter, a Pikachu with the player's own trainer ID, stays in the party, as on the cartridge. A party of field-move holders with a traded Pikachu had no one to deposit, so every trade into Yellow failed with "could not safely make room in its party".

## 0.5.0

- Remove the generic "Stuck? No progress for a while" warning from Library cards.

- Let encounter maps finish loading before abandoning a Gen II postgame hunt. An outing no longer ends immediately when a map transition briefly leaves its encounter tiles unavailable.

- Train a Gen II partner to level 12 before challenging Falkner, so an underlevelled team does not repeatedly lose without earning experience. Respect scripted escape restrictions when an uncatchable shiny appears, including red Gyarados, instead of choosing Run forever.

- Fix finished Gold, Silver and Crystal adventures walking the Route 29 grass forever with "Walk the grass until a trade or a return brings new collection work". A Gen II run only went back to the League when it was short of money or stock, so once every Pokémon was registered and the party reached level 100 nothing else was left. With no collection, training or clock-gated work and the Champion beaten, it now challenges the Elite Four again and records another Hall of Fame entry, then starts the next run, the way a finished Red, Blue or Yellow adventure loops the League. A League run that has started finishes before new work. Carried eggs and a clock wait such as Lapras's Friday still keep the walk.

- Give finished Gold, Silver and Crystal adventures the postgame of Red, Blue and Yellow. Once the collection work runs out, the adventure rotates between four activities instead of only looping the League. It hunts better-DV copies of an owned species whose best copy has ordinary DVs, catching up to three copies per hunt and at most three hunts per species, and the boxes keep the best copy. It trains the best copy of a species ten levels at a time at Mt. Silver, skipping a species whose level 100 copy is already as strong. Each shiny-hunting outing checks up to 100 wild encounters on one grass map, running from ordinary battles. It finishes the current battle, then gives two other activities a turn before another outing. An hour of simulated gameplay, including travel, is a fallback limit when encounters are scarce. Pausing or changing playback speed does not change these limits. A stronger boxed copy stays safe even when a weaker copy of its species is in the party, and both Special stats count when comparing copies. And it challenges the Elite Four again. Better-DV hunts and training weigh most and the League least, and no activity is picked three times in a row. Pokédex, trade, breeding and clock-gated work still go first, and a wild shiny met at any time is still caught.

- Show shiny Pokémon in their shiny colours in Gold, Silver and Crystal. The Live party, the PC, a Pokédex copy's popup, the Trading pages and view links now draw a shiny partner with the cartridge's own shiny palette, served from `sprites/shiny/<dex>.png`. Shiny portraits are extracted with the normal ones when an adventure starts, and drawn on first request for a library extracted before this version. A hand-installed image in an adventure's `sprites/shiny` folder wins. The community sprite pack has no shiny images, so a shiny partner shows the cartridge portrait. Pokédex species cards keep the normal colours. Red, Blue and Yellow have no shiny palettes and are unchanged.

- Move to hash-pinned PokeSim Core 0.7.0 and drop PokeSim's own copies of the Gen II code Core now owns: the memory map and RAM decoder, clock, snapshot and save handling, hooks and resets, ice and Ruins puzzles, breeding, portraits, screens, Battle Power, NPC trade and prize tables, the Time Capsule rules, and the Gen I and Gen II cable drivers, as well as the Gen I sprites, save export, Pokémon Center checks, text matching and DV checks. Gameplay policies, navigation and the adventure's clock memory stay in PokeSim. A failed save export now says "No save was produced" in every game.

- Move to PyBoy RS 0.1.2. A Gold, Silver or Crystal write to a clock register now sets exactly that counter, the halt bit stops the clock, and loading a save state rebuilds the clock latch from the loaded clock, so loads are deterministic. Saves and checkpoints from 0.1.1 still load. This fixes the clock of an adventure that reaches day 140, where the game takes 140 days off its clock: 0.1.1 turned that write into a clock racing ahead by minutes every frame. Adventures now remember the clock's latest reading instead of the largest one, so a restart after such a write resumes at the game's time instead of going back to the moment of the write. The wheels, the lock and the image's emulator source archive all point at the 0.1.2 release.

- Keep Never trade locks when rolling back to 0.4.20 without restoring a backup. The upgrade moved each lock to the new trade key and deleted the old one, which is the only one 0.4.20 reads, so after a rollback a locked Pokémon could be traded or released as a duplicate. The old row now stays as a copy that follows every lock and unlock, and a lock set in 0.4.20 after a rollback is kept when upgrading again.

- Catch shiny wild Pokémon in Gold, Silver and Crystal. A shiny wild opponent is always a catch, even when the species is registered or money and balls are low: the adventure weakens it without a knockout, uses status moves and its best balls, keeps a Master Ball as the last resort unless a roaming beast, Lugia, Ho-Oh or Crystal's Suicune is still to catch, and never runs from it or knocks it out. A shiny in the Bug-Catching Contest is kept over any prize, taken straight to the judges and counted as acquired. A transformed Ditto is judged by its own DVs, and trainer Pokémon are never targets. Shiny wild encounters and catches are now counted, so Stats shows shinies seen and acquired for Gen II and the First shiny acquired milestone can unlock. A shiny that hatches from an Egg, the Odd Egg included, and a shiny received in a PokeSim trade also count as acquired, once and only on the receiving side; no in-game trade in Gold, Silver or Crystal gives a shiny. The Gen II Pokédex marks species with a shiny acquired or held, as in Gen I, and adds a ★ Shiny seen marker for species seen shiny in the wild but not acquired. Counting starts when an adventure first runs this version.

- Fix Gold, Silver and Crystal knocking out a wild shiny it could not catch. With a full PC, no balls, or only a Master Ball kept for a legendary, the adventure fought the shiny as it would any other opponent. It now runs, as Red, Blue and Yellow do, and the journal and notifications record "Shiny <species> could not be caught: no storage space", "no balls" or "only the Master Ball, kept for a legendary", once per battle at low priority. A failed escape tries again next turn. Only a trap that forbids running, such as Mean Look, leaves the turn to be fought. The Bug-Catching Contest keeps its own Park Ball rules.

- Fix the party popup on the Live page missing the stats table, Stat Power with its level 100 ceiling, Battle Power and the DV rating. It drew from the Live party record, which lacked them, until the PC record arrived, and kept that record if the request was slow or failed. The Live party now carries the same fields, built by the same code as the PC, for Gen I and Gen II.

- Port the TM shop and Champion shop to Gold, Silver and Crystal under **Extra store items**. After the Hall of Fame the Goldenrod 5F clerks also sell the 34 one-time TMs (₽50,000, ₽25,000 or ₽10,000 by tier, as in Red and Blue), and the 4F clerk sells a Master Ball (₽100,000) and five Rare Candies (₽25,000), each once per 1,000,000 steps, plus Elixir, Max Elixir, Leftovers and Lucky Egg. The adventure buys a TM only for a real level-100 Battle Power gain on a level 50+ partner and teaches it at once, uses Rare Candies on the partner they were bought for, gives a held item to a partner with empty hands, keeps ₽20,000 in reserve, and uses Elixirs in the League when an attacking move is out of PP. Prices above ₽65,535 are charged in full through a hook on the cartridge subtotal; the cartridge is unchanged. Stats → Items shows the Gen II walking offers. PP Up is priced but not bought yet, because the Core item shortcut does not recognise the Gen II move list.

- Split each game's Trading page into a Make a trade tab and a History tab under the Auto trading switch. The tab is kept in the address as `#make` or `#history`; a Trade… link from the PC opens Make a trade, and a trade completed notification opens History.
- Add an **Extra store items** setting for Gold, Silver and Crystal, on by default for new adventures. The Goldenrod Dept. Store 4F clerk also sells the six evolution stones for 2100 each, and the 3F clerk sells King’s Rock, Metal Coat, Dragon Scale and Up-Grade, so a spent one-time item no longer blocks a Pokédex entry in Gold or Silver. The cartridge is unchanged: the items are added to the opened BUY list in memory. An adventure buys one only for a missing, prerequisite or requested evolution that the bag, an unused one-time item, a Crystal phone trainer or a linked peer's trade cannot cover, runs the League first when it is short of money, and stands down after a purchase that does not land. With the setting off the store keeps its normal stock.

- Give Gold, Silver and Crystal adventures repeatable evolution stones once the one-time stones are spent, so a missing Pokédex entry or a peer's request can still be evolved. In Crystal the adventure registers Picnicker Gina (Leaf Stone), Schoolboy Alan (Fire Stone), Lass Dana (Thunderstone) or Fisher Tully (Water Stone), waits by a Pokémon Center phone for the call, and collects the stone the same day. Every game also visits Mt. Moon Square on Monday night for the Moon Stone the Clefairy uncover, and enters the Bug-Catching Contest for a Sun Stone a peer needs. Gold and Silver phone trainers never give items, so those games still have no second Leaf, Fire, Water or Thunder Stone. A source that cannot progress, such as a full phone list or a call that never comes, stands down for a while instead of looping.

- Trading page trimmed to the essentials; wishlist removed.

- Make each game's Trading page one page. The Auto tab is gone: the automatic trading switch sits at the top, then Make a trade and History follow. Lock a Pokémon on the PC page instead: press it and press **Locked: never traded** in its popup. Every Pokémon can be traded automatically unless it is locked, and a locked one has a lock icon in the PC grid and the party. Locks are the old Never trade setting, so existing choices carry over. The Library loses its Trading tab and keeps Library, Notifications and Settings. `/trading` and `/trade` now redirect to the library, and a trade notification opens the first game's Trading page.

- Fix Crystal adventures stuck in Battle Tower 1F with "A conversation in Battle Tower 1F made no progress" logged every two seconds. The Tower team was chosen for level 20 at levels 16 to 18, and Silver Cave training toward level 20 took two partners to 21 in one battle, so the receptionist answered "A party POKéMON tops this level." and asked for the level again, forever. A partner that outgrows the chosen level now cancels the challenge at the level question, the adventure team is restored, and that level backs off like a lost challenge. The next challenge is chosen from the partners' current levels.

- Fix Red, Blue and Yellow adventures standing at a Pokémon Center PC on "Make room in storage" until the stall alert. A Pokémon received in a cable trade had a text command in its nickname, so the PC box list stopped drawing at that name and the release menu could never reach the spare chosen behind it. The same release failed every minute for hours. Spares stored after such a name are no longer chosen, and a release that fails lets the next spare go first. Releasing about once per new catch, League reward or trade is expected while every box is nearly full.

- Stop Gold, Silver and Crystal adventures putting duplicate eggs ahead of training. Gold kept 28 Sneasel eggs in the PC from an old breeding loop and fetched them one at a time, so Crobat waited in the PC for days of game time. A trip to the PC now brings only eggs that would add something: a species not yet registered, or a copy another adventure asks for by cable. Other eggs stay safe in the PC, and one already in the party may go back to make room for the next Pokémon in training.

- Stop Gold, Silver and Crystal adventures reporting "Stuck? 6 game hours without progress" while walking eggs from the PC to hatching. A level 100 party earns no experience and a hatchling of a registered species adds nothing new, so a box of slow eggs such as Sneasel tripped the stall alert and asked for help every few eggs. Every egg cycle walked off and every hatching now counts as progress, once each, so a reload back to an older save does not.

- Keep the original Bench Instrument look: the putty panel, near-black dark theme, rust and orange accent, uppercase pixel-face labels, tabs and keys, the plain journal list and full open party bays. A short-lived Game Boy Color restyle (grey shell, slate bezel, berry keys, bundled Inter) is gone, and sentences use the system font again, so the app bundles only its own pixel face. Newer parts, such as the Trading tabs and the lock toggle in the PC popup, use the same look. The top bar ends in one clean line that the tabs sit on. Separator dots and arrow marks on links are gone (slots read "Box 1, slot 2" and versions read "v0.5.0 (abc1234)").

- Ask before rewinding the live game. The rewind key on a journal entry now opens a question that names the play time it goes back to and how much play would be lost, with Keep playing as the default. Nothing is sent until Rewind and lose progress is chosen.

- Give each library card one main key and a settings key. Stop, Details, Download save, Archive and Delete now sit in a More menu that works from the keyboard (arrow keys move, Esc closes). The status chip says Trading, Manual control or Paused instead of Running when the game is held, and every card key and backup key names its adventure or date for screen readers.

- Fit every page on a 390 pixel phone without sideways scrolling. The adventure tabs scroll inside their own strip and keep full names, the Stats figures no longer overlap, and the toast and Pokédex detail respect the notch and home bar. Popups no longer scroll the page behind them.

- Show the Pokémon on journal entries for catches, gifts, hatches, evolutions and level-ups, using its sprite instead of a cutscene screenshot. Journal and live page labels are plain words ("Caught", "Party", "Plan", "Now", "Next"), and the live page no longer repeats the plan title under it.

- Fix the Stats page saying shinies are "Not tracked" next to a shiny in the PC. When arrivals were not counted it now shows the shinies held, with a note saying why.

- Keep keyboard focus clear of the sticky header, label the Pokédex move list for keyboard and screen reader users, show text while the fonts load, and lay out Pokédex and PC sprites in one pass.

- Fix Gold, Silver and Crystal adventures stalling on "Train … toward level 100 in the lead" with the Pokémon in training never leaving the back of the party. A roaming-beast search that was put off for later still kept its sleeper in the lead, so the trainee joined no battles, earned nothing, and the adventure reloaded every half hour. The training walk now leads with the trainee, and the sleeper leads again when the search resumes.

- Fix a Red, Blue or Yellow Pokémon being sent to Gold, Silver or Crystal every few minutes when the Time Capsule always refuses it. A Pokémon whose saved types do not match its species (the game says it "appears to be abnormal" and cancels the trade) is now left out of Time Capsule trades with that reason, a session stops as soon as the game shows the message instead of pressing on for half a minute, and automatic trading leaves out any Pokémon whose last two trades failed the same way for 30 minutes, doubling up to a day.

- Keep training Gold, Silver and Crystal Pokémon after the Exp. Share is gone. Each cartridge has only one, and Crystal and Silver lost theirs to earlier automatic trades, so Silver spent almost all its time walking the grass with nothing to do. The Pokémon in training now leads the party and switches out on the first turn of a battle it would lose, which still shares the experience with it.

- Open any Pokémon listed under "With you right now" on a Pokédex entry. Each one is now a key that shows its full record in the same popup the PC uses, on top of the Pokédex, and Esc or Close returns to the entry where it was. The popup has a Show in PC key that opens its box, or the party, with the Pokémon marked and its popup open. The PC also opens one slot from its address, such as `/pc?box=12&slot=4`.

- Make Gold, Silver and Crystal adventures wait for the cartridge clock less. Breeding, hatching and evolving now go ahead of a weekday or time-of-day wait, and labels name what is waited for ("Bring eggs from storage to hatch while Lapras waits for Friday"). A levelling plan left without the Exp. Share no longer keeps stored eggs from hatching, stone and trade evolutions run without it, breeding raises its Day Care money first, and the Exp. Share holder is never released or traded.

- Redesign the Pokémon detail popup on the PC and Trading pages. A head with the portrait, name, one line of facts and one row of same-height stamps (Healthy is no longer stamped), then one strip of equal cells for HP, XP, Stat Power and Battle Power, then Moves and Stats as two cards of equal height, stacked on a phone. Each move reads as two lines, name and type, then kind, power, accuracy and PP, with blank slots up to four, so a phone no longer shows a broken table header. The pixel face is kept for the name and the keys, numbers use tabular mono, and the footer keys stay in one row on a phone with shorter labels.

- Fix Gold, Silver and Crystal adventures standing at a Pokémon Center PC for hours on "Bring the breeding partner from storage". With a full party of field move holders and eggs brought out to hatch, the PC had nothing it could take, so the errand pressed B in front of it forever. The party now walks until an egg hatches and then swaps the new Pokémon for the parent. Fetching the Day Care man's partner while an egg waits also collects the egg first, since he stands outside on Route 34 until then.

- Run the Gold, Silver and Crystal cartridge clock on game time instead of wall time, and show the in-game day, time and period (such as TUE 08:14 MORNING) beside the place name on Live. The clock moves with emulated frames, about 5.16 million frames to an in-game day, so at Max a wait for a weekday or night passes in under an hour instead of a real day. It never runs backward across restarts, crashes, save reloads, trades and backups, each side of a trade keeps its own clock, and existing saves start from their current reading. The state API reports it as `clock` with `weekday`, `hour`, `minute` and `period`.

- Queue hand-built trades with a game that is busy trading instead of refusing them. Under Trade with, a busy game stays pickable and shows its Pokémon, from the last known PC when needed, with "Busy with a trade. Your trade will wait in line." Queued trades run in order once the game is free, and a waiting hand-built trade goes before new automatic trades for its two adventures. When its turn comes both Pokémon are checked again, and a trade whose Pokémon has gone ends with a reason such as "Cancelled: Pikachu is no longer in Red’s party or boxes" without touching either save. A waiting trade has a Cancel trade key on its adventure's Trading page, through `POST /api/v1/interactions/trade-builder/<id>/cancel`. A trade that has started can no longer be cancelled.

- Lay out every Settings panel in one full-width column. Nicknames, Backups, Import and Close PokeSim no longer sit two to a row; each shows its explanation on the left and its keys on the right, stacked on a phone, and every Settings key is the same height and size.

- Draw the first 40 cards of the PC's All Pokémon view and the Pokédex at once and the rest over the next frames, so a full PC of about 280 cards no longer holds up the first paint.

- Show grey placeholder cards on the PC and Pokédex while their first data loads, instead of a blank area under the page frame.

- Show the PC and Pokédex as last seen the moment they reload, then swap in fresh data as soon as it arrives. Each adventure keeps the last PC and Pokédex it drew in the browser's IndexedDB, the connection label reads Updating… until the server answers, and the PC's Trade… key waits for fresh data. A browser that blocks or fills its storage simply waits as before.

- Keep Pokémon portraits in the browser for a year instead of downloading about 280 of them again on every PC or Pokédex reload. Each adventure's pages stamp portrait addresses with a fingerprint of the artwork it shows, which changes when the community pack is installed or restored, cartridge portraits are extracted, or a hand-installed portrait is added or replaced, so new artwork still shows at once.

- Speed up the PC, Pokédex and Trading pages. Their live status is written with the standard JSON encoder instead of FastAPI's per-value one, which took about ten times as long on a full PC, and the PC and Trading pages no longer build the Gen II Pokédex plan they never show. The species reference behind the Pokédex is built once per adventure and carries an ETag, so a browser that already has it gets a 304 instead of 650 KB of JSON. A Gen II adventure answers it without first reading the game's status.

- Move Copy view link from under the live game controls into the top bar, as a small link key beside the connection status that shows "Copied" for a moment. The controls stay one row. The top bar now gives the tabs their own row below 1280 pixels instead of clipping them. Tidy the PC detail popup's spacing: type and status tags share one row, the head lines up with the body, every type fits the moves table, the stats table no longer wraps on a phone, and the Stats guide, Pokédex and Trade… keys share one footer row at one size. Smaller fixes: the trade builder's swap chip is level with the slots, recent trades on the library Trading page no longer break names mid-word, Settings sections have even gaps, cartridge details line up, the Hide item icons key keeps its own width, and footnotes on the Stats page no longer touch the panel above.

- Fix Crystal adventures reloading every few minutes on Route 22 with "Stuck? The adventure had to reload twice". Halfway over a ledge the game reports the player on the blocked tile it hops across, so a Tower trip from Kanto saw no walking route to Olivine for that moment, flew back to Viridian City, walked to the same ledge and flew again until 30 game minutes passed without progress. Fly is no longer chosen during a ledge hop. A Tower trip also counts the PC slots its swaps need before it sets off: a party of six with one free slot used to travel to Olivine, fill the boxes, stand down and start the same trip again after the wait. It now keeps to its other activities until the boxes have room.

- Fix Gold, Silver and Crystal adventures filling their PC with eggs that never hatch. An egg only hatches in the party, but a full party sent its lowest level member to the PC, which was the new egg, and Day Care breeding only counted eggs in the party, so it collected another one. A Gold adventure stored 54 Sneasel eggs this way. Breeding now skips any line with an unhatched egg in the party or the PC, PC errands keep eggs in the party, and once the party carries none the adventure brings up to three stored eggs into the party to hatch on the walks of its other errands. One egg at a time takes the place of a spare partner, and a trainee or Exp. Share swap that would otherwise store the only holder of a field move waits while training walks the egg to hatching.

- Simplify trading to two kinds: automatic trades, which start on their own, and trades you build by hand between your own adventures. Trade offers and manual Cable Club sessions are switched off for now, and so is the Ask me first approval from the release candidates. The Trading page has Trade, Auto and History tabs, and Trade queues the trade at once and opens History. A view-only adventure is a greyed-out choice under Trade with, with the reason. Waiting and running trades show under Current exchange on both adventures' pages. The trade builder's API is `/api/v1/interactions/trade-builder`. The `/api/v1/interactions/trade-offers` and `/api/v1/interactions/cable-sessions` routes, the `/games/<id>/cable` page and the `/api/v1/interactions/trade-requests` routes now return 404. Offers and sessions saved by an earlier build stay in the database and are ignored, as are a stored Ask me first setting and waiting suggestions, and a session left running is still rolled back at startup.

- Rename the trade settings to Can trade, Prefer to trade and Never trade, each with a one-line hint, and say everywhere that shiny and perfect DV Pokémon are always protected. Stored values are unchanged.

- Redesign the Trade tab as a trade builder. Pick a game under Trade with, then fill the You send and You get slots. Each slot opens a picker with the PC's search, filters and sort, which scrolls inside itself, closes with Escape and fills a phone screen. A picked Pokémon becomes a compact card that opens its details. Trade works only once both slots are filled and the pair is allowed, and the reason shows when it is not, such as a twin or a protected Pokémon.

- Fix hand-picked and automatic trades failing with "An adventure needs a free PC slot to prepare its Pokémon for this trade" when a Gen II game held six in the party and 280 in the PC. Preparation gave up once every box was full, and the release rules kept every duplicate holding an item, which in Gold left nothing to let go. Preparation now releases one spare duplicate at the PC through the ordinary menus, weakest first and only when nothing safer is spare, and logs "Released <name> (<species> Lv N) to make room for a trade". It never releases an egg, a shiny, perfect or rare-DV Pokémon, one set to Never trade, one hand-picked for a pending trade, a wished species or the last copy of a species. A game with a releasable spare is no longer left out of automatic trades or greyed out for hand-picked ones. When nothing is safe to release, the failure names the game, such as "Chaotic Escape (Gold) has a full PC and no spare duplicate it can safely release".

- Tidy the PC detail popup so it fits one desktop screen. It now has two columns, with HP, XP, Stat Power, Battle Power and moves on the left and the full stats on the right. Stat Power reads as now against its level 100 ceiling, such as "312 / 480", or one number marked (max). Moves line up as a compact table of type, kind, power, accuracy and PP. Original trainer, Elite Four wins, friendship, catch data and the trade block are gone, and the trade setting and Pokérus are small tags under the name. The Trading page shows the same popup. The Boxes and All Pokémon switch moves from the PC's stats row into its filter bar, where it no longer wraps on a phone.

- Fix Crystal adventures stuck inside with "no route to Travel to Olivine before preparing the Tower team from Cherrygrove Pokémon Center 1F" logged about 45 times a minute. Fly only works on town and route maps, so inside a Pokémon Center, a cave or a gate with Route 36 blocked again, the adventure saw neither a walking route nor Fly and gave up over and over. It now walks out to the nearest town or route it can reach and flies from there. A Tower trip also no longer starts, or carries on to Olivine, while six Pokémon are in the party and every PC box is full with nothing spare to release, since the team could not be put together there. The adventure keeps to its other activities and tries again later.

- Fix Crystal adventures stuck on Route 46 with "no route to Travel to Olivine before preparing the Tower team" logged about once a second. A returned Sudowoodo stood on Route 36 again, which cuts every walking route from Route 29 to Ecruteak and Olivine, and Fly was only considered as a shortcut for a route that could be walked, so the adventure wandered between Route 46 and Route 29 and gave up over and over. When no walking route exists, the adventure now flies to a visited town it can walk on from, here Olivine.

- Fix automatic trades failing over and over with "An adventure needs a free PC slot to prepare its Pokémon for this trade". A Gold and a Silver adventure each held six Pokémon in the party and 280 in the PC with nothing they could release, so preparation could not deposit anyone to withdraw the boxed offer. They were still proposed, and over 100 trades with Crystal, Yellow and Blue failed this way. An adventure whose party and every PC box are full, with no spare to release, now offers nothing for automatic trades until it has room, and its boxed Pokémon are greyed out for hand-picked trades with the reason shown. Party Pokémon can still be hand-picked. The banner now names the game that is short of space, such as "Chaotic Escape (Gold) needs a free PC slot", and says that game is left out of automatic trades until its PC has room.

- Rebuild the Trading page around the PC's Pokémon cards. The Trade tab now picks your Pokémon, then the other adventure, then their Pokémon from grids with the PC's search, DV rating, sort and order controls, plus a trade setting filter. A Pokémon the cable cannot take stays in the grid greyed out, and hovering or tapping it shows why. Tapping a card opens the PC's detail popup with a button to choose it, and a chosen Pokémon folds into one card with a Change button. Each card carries a stamp for its trade setting. The Auto tab shows the same cards and changes a setting from the detail popup. History uses the same plates, type stamps and status lamps. The old `/trading` page shares the same cards and filters. The PC page and the Trading page draw their cards from one shared script and stylesheet, and both fit a 390 pixel phone in light and dark themes.

- Fix Pokémon that could not be traded with "Another Pokémon has the same trainer and stats, so this one cannot be picked out safely". Neither generation stores a unique ID per Pokémon, and trades told Pokémon apart by trainer ID and DVs alone, so emulator reloads and Day Care breeding left different species with the same trainer and DVs blocked, such as 31 Pokémon in one Red adventure. A trade key now adds the Pokémon's evolution family, named by its lowest Pokédex number across both generations, so different species trade normally and a key stays the same through evolution and the Time Capsule. Only two Pokémon of the same family with the same trainer and DVs are still blocked, with the reason "Another Rattata from the same trainer has identical stats, so the game can't tell them apart". Trade settings saved under an old key move to the new one when exactly one Pokémon matches, and otherwise stay unassigned. Trades in progress with an old key still find their Pokémon by the same rule.

- Make a trade on the library page now links to each adventure's Trade tab, and the separate trade picker at `/trade` is retired. Old links to `/trade` go to the Trading page, and the admin API behind the picker is removed.

- Put everything about trading on the Trading page. Each adventure's Trading page now has Trade, Auto and History tabs. Trade picks one of this adventure's Pokémon, another adventure and the Pokémon you want back, with anything the cable cannot take greyed out and the reason shown, and Trade now starts it at once. History shows hand-picked and automatic trades together. A changed trade setting is confirmed under its own row instead of in a toast over the list. The PC no longer has lock badges or an offer banner. It shows each Pokémon's trade setting read only and a Trade… link that opens the Trade tab with that Pokémon chosen.

- Replace locks and trade offers for automatic trading with one trade setting per Pokémon: Auto decides, Trade first or Keep. Locked and withdrawn Pokémon become Keep and offered ones become Trade first, once, and the stored values stay readable by older releases. The Auto tab adds an on or off switch per adventure and a wish list of species to trade for, which ranks ahead of everything else. Automatic trading never moves a shiny, an active party member or a Pokémon already in a hand-picked trade or open offer, and keeps the last copy of a species unless the trade evolves it or fills a new Pokédex entry. Hand-picked trades ignore all of these and still go before automatic ones.

- Remove the bundled authenticated HTTPS proxy (`compose.proxy.yaml` and `deploy/proxy`). PokeSim has no built-in login, so for remote access put it behind your own reverse proxy with a login, Tailscale, or Cloudflare Access. If you use the bundled proxy, keep your existing compose files or switch to one of these before upgrading.

- Fix Gold, Silver and Crystal adventures reloading in the middle of Day Care breeding. An egg keeps its species, level and experience when it hatches, so walking eggs on Goldenrod's nursery stretch, or walking while a poorly matched pair took a long time to make an egg, changed nothing the watchdog counted. After 30 game minutes it logged "no progress for 30.0 game minutes" and reloaded an older save, throwing away the eggs hatched since, and the run went round between "Retrieve the Day Care partner" and "Walk with the eggs and the Day Care partners". Each egg cycle, each hatch and each step while a compatible pair waits for its egg now count as progress. All three end once the egg is made or hatched, so a walk that never gets there is still caught.

- Fix Gold, Silver and Crystal adventures freezing on the Pokémon Center 2F stairs after a cancelled trade preparation. A cancel could leave the player standing on the stairs, and standing there does not take them, so "Return downstairs after the Cable Club" pressed A until the screen watchdog warned "the screen has not changed for 1800 frames". The adventure now steps off the stairs and walks back onto them, which takes it downstairs.

- Fix Gold, Silver and Crystal adventures freezing at a Pokémon Center PC after a cancelled trade preparation. A preparation that began during a wild battle let the bot pick a move, and that move task outlived the battle. When the preparation was cancelled with the PC open, the move task took the PC text for battle text and waited, which also kept the bot from closing the PC, so the screen watchdog warned "the screen has not changed for 1800 frames" and pressed B to get out. Preparation now drops a battle task as soon as the battle is over.

- Fix Crystal adventures stuck at the Olivine Pokémon Center before a Battle Tower challenge. The Tower leads with its strongest partner, and when that partner was more than five levels below another one the general rule that puts the highest level first swapped it back, so the party was reordered back and forth between "Lead with the strongest Tower partner" and "Enter the Battle Tower challenge" until the run reported "no progress for 11.0 game hours". The level rule now leaves a prepared Tower team's lead alone, so the challenge is entered, and a challenge that falls short backs off as before.

- Fix Gold, Silver and Crystal adventures flagged as stalled while training. Progress counted only a new high of the party's total experience, so after a level 100 trainee was swapped for a fresh one, hours of training never counted and the run raised "no progress for 8.2 game hours" and asked for help. Experience now counts per Pokémon, so any trainee gaining experience is progress.

- Fix Gold, Silver and Crystal adventures freezing in front of a Pokémon Center PC with "BILL's PC accessed." on screen. With no menu task running, the bot pressed down to reach TURN OFF, but the message holds the cursor until it is dismissed, so nothing moved, the status read "opening" with no objective and every later autosave was taken in the same screen, so 12 reloads landed back in it. A message over the PC list is now dismissed with B before the list is navigated, the status reads "Close the PC", no autosave is taken while backing out of a screen no plan owns, and a reload prefers a save taken outside any menu.

- Stand down Gold, Silver and Crystal objectives that cannot progress instead of reloading into them. Battle Tower team assembly matches members copy for copy, withdraws before depositing, releases a spare when every box is full and stands down when a partner is gone. A refused rod, Headbutt or Rock Smash drops the hunt target. Training releases a spare or stands down when storage is full. A reload carries the stalled objective over into the restored run, so it does not walk back into the same trouble.

- Fix Gold, Silver and Crystal adventures stalling at a Pokémon Center PC once all 14 boxes are full. "Make room for Sudowoodo" or "Make room for the legendary encounter" walked to a PC with nowhere to put anything, then reloaded 12 times and stopped. When fewer than 5 box slots are free, the adventure now releases a spare duplicate at the PC, the most numerous species and its weakest copy first. Each species, and each Unown letter, keeps its best copy or as many as a plan needs. Party members, eggs, shiny, perfect and rare finds, Pokémon holding an item, trained partners, breeding parents, assembled teams and offered or locked trade partners are never released. If nothing can be spared, catch errands stand down instead of looping.

- Fix Gold, Silver and Crystal adventures reloading while they wait for a weekday, such as the Bug-Catching Contest. Standing still on purpose counted as stuck, so the adventure reloaded older saves, logged "stuck for 0s" and ended flagged as stalled. The wait now shows as Waiting and is never reloaded. Reloads now pick the save by game frame instead of file time, the log gives the stuck time in game minutes, and "reloads did not help" is logged once. Collection planning counts held Pokémon once per step instead of once per encounter, which cut each decision from about 146 ms to 11 ms with full boxes.

- Keep Gold, Silver and Crystal adventures busy while they wait for the cartridge clock. When the only objective left was a weekday or time-of-day event, such as the Bug-Catching Contest, the adventure stood on one tile of Route 29 for real hours and the screen watchdog warned that nothing had changed. It now walks the Route 29 grass and battles wild Pokémon, shown as "Train in the grass while waiting for …", heals when it needs to and goes to the event as soon as its window opens. A patrol that keeps moving is never reloaded for lack of progress, but one that stops moving is still treated as stuck. With six Pokémon in the party and every box full with nothing to release, training now uses only the party instead of walking to the PC for a boxed trainee or Exp. Share it cannot take out. A Battle Tower level that ends a challenge short of seven wins now rests before it is tried again, twice as long after each further loss, and other levels with a team are tried meanwhile. This stops the adventure from repeating a losing challenge as filler forever.

- Fix gaps in the PC detail popup and Pokédex. Red, Blue and Yellow boxed Pokémon now show their HP bar, status and move PP. Gold, Silver and Crystal Pokémon now always show their trade state, including those kept back and those listed while trading is paused. The Gold, Silver and Crystal Pokédex no longer flashes "/151" before the total loads. Evolution text names held items ("Trade holding Metal Coat"), and place names keep their apostrophes ("Diglett's Cave").

- Include the optional navigation acceleration in the Docker image, so Red, Blue and Yellow route searches are compiled on the server. The moves are the same as before. Repeated searches are faster and each adventure uses about 115 MB more memory. Set `POKESIM_NAVIGATION_BACKEND=python` to turn it off.

- Make the Victory Road and Seafoam boulder planner reuse its earlier walks after each push instead of searching every square again. The pushes are unchanged, and a search after a push takes 2 to 7 ms instead of up to 100 ms.

- Keep gift and static Pokémon coming in Gold, Silver and Crystal adventures through the Day Care. Families with no wild source in the cartridge, such as Bill's Eevee and the Eeveelutions, Togepi, Kiyo's Tyrogue and the Hitmons, Sudowoodo, Snorlax, Lapras and Pokémon that arrived by cable, now breed another copy whenever a linked adventure asks for any stage of them, and the copy is raised into Espeon, Umbreon or the requested Hitmon. The last Ditto and the last member of such a family are no longer offered for trade, so a parent always stays home, and a Ditto is caught again if none is held, even with a full Pokédex. Spare copies wait until the boxes have room. An Eevee one level from Espeon or Umbreon at the wrong time of day gives up its Exp. Share until the clock suits, and friendship estimates follow the cartridge's +5, +3 and +2 level up gains.

- Fix Gold, Silver and Crystal post-game adventures flipping between League funding and "Collect the Moon Stone in Tohjo Falls" after every Hall of Fame entry. When a Game Corner prize partner needs more money, the League run now starts in the same decision instead of showing one later goal first.

- Fix Red, Blue and Yellow adventures walking into the closed doors of the Cinnabar Gym. The map file draws every door open and the game shuts each one until its quiz trainer is beaten, so the route planner now treats a locked door as a wall and the Volcano goal faces the trainer of the first locked door before Blaine.

- Fix a Yellow Cable Club or Time Capsule trade offering the first Pokémon in the party instead of the agreed one. Yellow draws the trade menu quickly enough to take a held A as a choice, so no button is pressed until the menu cursor appears. Verification had already refused the wrong exchange, so no adventure kept it.

- Fix Gold, Silver and Crystal adventures stalling in a Poké Mart. After a purchase the shop menu task ended while the clerk's box was still up, so the bot pressed A through the clerk's menu again and again, ending with "You don't have enough money." and reloads that landed back in the loop. The buy task now keeps pressing B until the shop screen has been gone for several frames, never chooses or quantities an item the money cannot cover, and a conversation in which nothing changes for 80 decisions drops the shopping errand, backs out with B and is then reported as a failure.

- Fix Gold, Silver and Crystal adventures standing still beside a person who blocks the tile they chose, such as Amphy at the top of the Olivine Lighthouse. A blocked tile is no longer scored as already reached, the next open side is used, and an objective that stays unreachable is reported as stuck. `tools/play_gen2.py` no longer asks the emulator to run zero frames.

## 0.5.0

- Fix Gold, Silver and Crystal adventures stalling at a Pokémon Center PC after a trade sent away their only Waterfall, Whirlpool or Surf partner. With six Pokémon in the party, all 14 boxes full and nothing that could be released, "Prepare a place for a field move partner" tried to deposit a party member into a full box again and again until the run was flagged as stalled with "Manage Pokémon storage". The partner errand now waits until storage has room, and the adventure carries on with its other objectives. The watchdog also no longer picks a save from before a completed trade or custom reward, which it is not allowed to load: it spent every other reload on the refused save, swung between it and the trade checkpoint and gave up after 12 reloads. When every save predates the trade it keeps playing instead of power-cycling.
- Fix Gold, Silver and Crystal adventures reloading while they train in the Route 29 grass waiting for the cartridge clock. A reload rewinds the game frame counter, but the watchdog kept waiting for the old frame before it checked anything again, so after one reload the wait was never seen. The status read "Making progress" instead of "Waiting", and when the checks resumed in the middle of a wild battle the adventure logged "no progress for 30.0 game minutes" and reloaded again, round and round. The checks now restart from the restored frame. The wait also names the next contest day, such as "waiting for Thursday" after Tuesday's Bug-Catching Contest, instead of "tomorrow".
- Send each page only what it draws. The live page's state leaves out the boxed Pokémon (337 KB to 13 KB on a full Crystal save, `?storage=1` adds them back), the trading page's offers carry only names, places and trade controls (481 KB to 114 KB), and the PC and Pokédex ask for their own view of `/api/pokedex/status` (709 KB to 394 KB and 354 KB). The supervisor and backups read the new `/api/summary` (about 1 KB) in place of the full state every few seconds. `/api/pokedex/status` without a view is unchanged for the trade broker and tools.
- Fix every page of a library hanging for up to a minute while an adventure's trading page was open. The page asks for its trade status every 5 seconds, and the library built that status on the thread that serves all pages, reading the whole Gen II game data file again for every Gen II Pokémon it showed. The status is now built off that thread, Gen II species data is read once, trade views build only the rows they return, and the trade history comes from one query. With 300 Gen II trades an adventure's trade status drops from about 10 seconds to 0.2 seconds, and the library's trade overview from about 110 seconds to under 0.1 seconds.
- Turn on the GS Ball event by default for new Crystal adventures, as the Mew event already is, so a new Crystal adventure goes for Celebi after becoming Champion. Existing adventures keep their setting, and it can still be turned off in Adventure settings.
- Add a Trade page for trades you choose yourself. Open it from Cable Club trading with Make a trade, pick an adventure and any Pokémon in its party or PC on each side, and press Trade. Locks, offers, party protection and the last-copy rule do not apply. Only limits the cable cannot get past stop a pair, each with its reason: eggs, Pokémon that cannot be told apart, the only Gen II party member that can battle, and Time Capsule limits such as species past 151, Gen II moves or Mail. Chosen trades go before automatic ones, wait in line when the Cable Club is busy, show each step from travelling to the Cable Club to the saved trade, and can be cancelled until the trade commits. The API is under `/api/v1/interactions/manual-trades`.
- Add view links. **Copy view link** on an adventure's live page copies `/view/<adventure id>/`, which shows the same pages with every control hidden: the screen, team, journal, progress and statistics. The server treats each request under `/view/` as view-only, whatever the adventure's settings: only `GET` and `HEAD` are allowed, every other method returns 403, and the save state list and save export are refused. `VIEWER_ONLY` still makes a whole instance view-only. To share an adventure publicly, expose only `/view/*` through your reverse proxy. The new [authentication guide](docs/authentication.md) has Authelia rules for public view links and for logged-in watchers, and a Traefik example.
- Add Pokémon Yellow adventures. A Yellow ROM is recognised in the Library, plays from a new game with Pikachu as the starter through the Elite Four, and trades with Red and Blue over the Cable Club and with Gold, Silver and Crystal through the Time Capsule. Yellow uses its own game data and story events, such as Jessie and James and the gift Bulbasaur, Charmander and Squirtle, and runs on the Rust backend. A 0.4.x release cannot open a Yellow adventure.
- Add a Game cartridges shelf in Settings with one slot each for Red, Blue, Yellow, Gold, Silver and Crystal. Each slot shows whether its cartridge is installed, with a short hash, size and date, and takes Upload, Replace or a dropped file. PokeSim identifies every upload by its hash and files it in the right slot, says so when it was dropped on the wrong one, and refuses other files in plain words that name the supported games. Remove asks first and refuses while an adventure uses the cartridge. New adventure now picks the game from installed cartridges, greys out missing ones with an Add cartridge link, preselects a lone cartridge, and points to Settings when none is installed. The upload and Custom ROM choices are gone from the dialog. `POST /api/v1/assets/rom` keeps working, and `GET`, `POST` and `DELETE /api/v1/cartridges` are new.
- Make the optional community portrait pack cover every supported game. One click in Settings → Pokémon artwork now downloads the pinned PokéAPI artwork for Red/Blue and Yellow (Pokémon 1 to 151) and Gold, Silver and Crystal (1 to 251), 1,055 images, with progress, four downloads at a time, a size limit per image and for the pack, and finished images kept in the data folder so a retry only fetches what is missing. Each adventure shows the set for its own version, and Gold, Silver and Crystal adventures now use the pack too. Without the pack, portraits still come from the owner's ROM, and an image placed in an adventure's own `sprites` folder still wins over the pack. A Red/Blue pack installed by an earlier release keeps working and upgrades without downloading its images again.
- Fix Gold, Silver and Crystal adventures looping at the Blackthorn Gym boulder puzzle. A boulder push or the Strength question leaves the player in place, which was recorded as a wall on the tile the player must stand on next, and a pushed boulder left a duplicate object behind. Neither is blocked now. Repeated reloads without new progress now count across reloads and report the adventure as stalled with a help request after 3, and reloading stops after 12.
- Fix Gold, Silver and Crystal adventures showing no portraits for Pokémon 152 to 251. The adventure sprite route only allowed the first 151.
- Fix a stopped or failed adventure opening what looked like a second, broken Library. Its page now says Stopped, Failed or Starting, gives the reason in words (a lost connection reads "Couldn't download the Pokémon Silver game data (no network). Retry."), offers a large Start or Retry key, and links to Cable Club trading and back to the Library. Library cards for such adventures show the state, the same reason and a one-click Start or Retry instead of a "View adventure" link back to the page. Gen II and Gen I data downloads now retry brief network failures with backoff, a failed download is retried again after 30 seconds, 2 minutes and 5 minutes, and the Retry key resets that. Gen II data is still generated on first start rather than baked into the image, and the self-hosting guide now states the network it needs.
- Fix Gold, Silver and Crystal adventures being restarted about every 65 seconds and ending as failed. The supervisor asked Generation II workers, which have no screen palette, to apply one, and counted the refusal as a failed health check. Optional settings now never decide whether a worker lives, a refusal is reported on the setting, workers that report no palette are left alone, and the Library hides the palette choice for Generation II games. Opening a Generation II adventure on 0.4.x still fails with "Unknown settings: celebi_event" (documented in the operations guide), since that release cannot be changed.
- Remove the automatic pause for a shiny that cannot be caught (added in 0.4.18). Balls cannot be bought and storage cannot be freed during a battle, so the pause only looked like a stall. Keep at least 10 balls in stock before heading out, on top of the existing free-storage reserve, so a shiny stays catchable. If one still cannot be caught, the player runs as it would from any other uncatchable encounter, and the journal and notifications record "Shiny <species> could not be caught: no balls" or "no storage space". The notification follows the "Stuck or needs attention" setting. Shiny release and trade protection, Take Control, and the Transform check are unchanged.
- Run every adventure on PyBoy RS, a Rust port of PyBoy 2.7.0, through PokeSim Core 0.2. PyBoy is no longer a dependency, and installation needs no Rust toolchain.
- Add Gold, Silver and Crystal adventures with Gen II Cable Club trading, the Time Capsule with Red and Blue, portable save export and cartridge real-time clocks. They run on the Rust backend only.
- Keep the 0.4.x checkpoint tag on Gen I checkpoints so a 0.5.0 library rolls back to 0.4.x. Gen II adventures and locked-clock checkpoints cannot be opened by 0.4.x.
- Report both Core and PokeSim capability errors as HTTP 501 with the real message instead of the busy response.
- Read the wild Pokémon's original DVs for shiny protection after Transform through Core's decoder.
- Require the NO THANKS entry before reading a list as the Game Corner prize menu, so other lists are not mistaken for it.
- Fix live sound stutter over a jittery connection. The page now keeps an adaptive lead of 0.4 seconds that grows to 1.5 seconds after dropouts and shrinks slowly, trims drift by at most 2%, and skips forward with a short fade instead of clearing. The server keeps about 2 seconds of audio and serves it without truncation. Take Control uses a lead of about 0.1 seconds. Playback speeds snap to fixed rates, and sound is off above 4.5x. Short network failures are retried for 6 seconds. The new `tools/audio_jitter_harness.py` measures gaps in Chromium.
- Let a library that only holds Gen II adventures start a worker. Preparing Gen II data also prepares the shared Gen I tables, and a missing set is reported in words.
- Refuse to rewind past a trade or a custom reward from the load-state command as well as the rewind list, and return command errors to the caller instead of ending the adventure.
- Stop the Gen II policy crashing on empty choices when it plans a Pokémon Center, a fishing spot or a field move partner.
- Download a Gen II save as a `.zip` holding the `.sav` and its `.rtc` clock file, because a save without its clock is read as having lost the time. Gen I stays a single `.sav`.
- Keep the live audio ring for the full buffer so a stall under two seconds resumes without a gap, and have the page resync when the server reports missed frames.
- Show a short cause and the log path when a worker is not ready in time, in place of forty log lines.
- Show what idle Gen II collection is waiting for, such as Tuesday for the Bug-Catching Contest or night for a time-gated encounter. The cartridge clock follows wall time.
- Remove unreachable Core clock probes. An older Core still gets a clear capability error, and the package's capability error now shares the backend's 501 handling.
- Require every job of the CI and Python install workflows by exact name in the release gate, including the browser and native test shards and all four Windows shards. The old prefix matching let `container-proxy` stand in for `container` and `macos-15-intel` for `macos-15`.
- Make the release validate job and gate fail while any temporary pin remains, check the `#sha256=` fragments, the Dockerfile source checksum and the published emulator assets against `uv.lock`, and add `tools/finalize_release_pins.py` to rewrite the pins from the final release assets.
- Stop `pokesim-core` from being requested on platforms without a pyboy-rs wheel (Windows ARM64, 32-bit ARM, FreeBSD, musl), so pip never looks those names up on PyPI. The installers and the application now say plainly that the platform is unsupported.
- Derive the bundled pyboy-rs source archive check from `uv.lock` instead of a hard-coded file name, and fail when the archive's own metadata names another version.
- Fix Gen II hangs caused by nicknames that look like menu words. A Pokémon named CANCEL, PROTOTYPE (contains TYPE) or MOSQUITO (contains QUIT) made the bot read the battle screen as the wrong menu and press the same button forever. Battle HUD names and party nicknames are now blanked before the screen is classified, keywords match whole words only, and generated or custom full nicknames can no longer equal a menu word. The same whole-word rule fixes Gen I lookalikes such as FRESH, SODA, PP and RELEASED nicknames, with the 0.4.20 PP fix kept.
- Add Gen II stuck recovery. A screen that does not change for 1800 frames makes the player back out with B and then try seeded exploratory buttons. Longer trouble reloads an autosave from before it began, with a random idle so the same save does not replay the same hang. Every Gen II menu task now gives up after a step limit, and repeated failures escalate to a reload. The Stuck? badge and notification now come with a real recovery, and reloads, glitched state and help requests are reported truthfully.
- Fix a KeyError before the game starts that made the trade inventory return HTTP 500. Unknown Gen II YES or NO prompts now answer NO, then YES after three repeats so the story cannot deadlock. Preparing a Gen II trade with every PC box full now fails with a clear message and resumes play instead of pausing, and a leftover trade hold with no live exchange no longer blocks resume.
- Fix a Gen II slot machine stall at 9899 credits. Once the adventure decided to leave, it pressed only B on the Start! box, which does nothing while the reels spin, so it pressed B forever. It now stops the reels with A, backs out of the bet menu, answers NO to Play again, and treats the 9999 coin case cap as the budget. Slot, coin vendor and prize tasks fail to the stuck path when the screen stops changing, a name entry screen closes after 600 presses, and the Gen II player harness no longer ticks zero frames.
- Generate Gen II game data in CI so the Gen II runtime tests run there, and read all local Gen II test inputs from `GEN2_DATA_DIR` and `GEN2_CARTRIDGE_DIR` (`GEN2_ROM_DIR` is gone).
- Extend the private-string scan to case-insensitive matches, personal paths, private network addresses and contact details, and make it fail when git is missing.
- Fix Gen II adventures stalling on ice, found in the Ice Path pocket on the Mahogany side of B2F. The route planner now reads object positions from the map data, treats hidden objects and warp events on plain ice correctly, replans after every slide, and no longer counts a tile it only slides over as somewhere it can stop. When no route to the goal exists the player returns to the main objective, then explores the least visited way out, and finally asks for a reload instead of waiting forever. `tools/check_gen2_ice.py` lists which warps of every ice map can reach which from the generated map data.
- Make the shiny-not-caught notification low priority, under "Everything else". Narrow the new-adventure starter list from the chosen cartridge file and refuse a starter from the wrong game before creating the adventure.
- Correct the release documents: rollback wording (Red and Blue need no restore, Gold, Silver and Crystal need 0.5.0, locked-clock checkpoints are refused by 0.4.x), Gen II in the package description, third-party notices, and a test that loads a Rust-written Gen 1 state into PyBoy 2.7.0.

## 0.4.20

- Fix PC box lists with a nickname containing PP being read as the PP Up menu, which stopped the Release goal from freeing storage.

## 0.4.19

- Keep shiny encounter protection after Transform by reading the wild Pokémon's original DVs.
- Free a full bag for story items by selling a limited TM only when no ordinary surplus remains. Champion purchases leave one bag slot free.

## 0.4.18

- Fix Settings failing to load when saved backups exist.

- Add optional locally stored PokéAPI artwork for all 125 item statistics entries, independently of Pokémon portraits. Include move names in TM/HM labels.
- Allocate TMs by projected level-100 Battle Power gain using actual DVs, with a level-50 minimum and material improvement requirements.
- Replenish Moon Stones, PP Ups, Elixirs, and Max Elixirs at the Champion counter. Add separate capped million-step offers for a Master Ball and five Rare Candies, with progress in Items.
- Remove stale validation records and unused assets, update maintenance guidance, and keep optional browser imports out of normal test collection.

- Add a Champion TM counter at Celadon Department Store for the 38 limited TMs.
  The AI purchases useful upgrades for compatible party members with a supply
  reserve, then teaches them through cartridge menus. Purchases recover safely
  after interruption and count in item statistics. Protect limited TMs from selling.

- Add Traded in and Traded out to Pokémon Stats, with verified cable-history recovery, final received evolution forms, NPC exchange tracking, and duplicate protection.

- Give Stats its own main tab with Overview, Pokémon, and Items pages. Add searchable action totals for each species and item, preserve recorded catch history, and start new counters without estimating earlier activity.

- Reorganize Stats around shared overview totals, durable milestone times, recent progress, and collection highlights. Show detailed charts in open sections and combine legendary returns with the return-visit and gift cards, preserve unknown historical times, and label existing power charts as Stat Power.

- Simplify adventure controls with Stop and Download labels, a Settings icon beside Open adventure, and always-visible Archive and Delete actions that save and stop first.

- Make all Pokédex header counters species coverage out of 151. Credit perfect and shiny final evolutions to their earlier forms, remove the separate shiny panel, and move individual catch, perfect-find, and shiny totals to Stats.

- Remove Elite Four wins from PC cards, details, and sorting to reduce visual clutter.

- Add moves-aware Battle Power to PC sorting and details, keeping Stat Power and natural potential separate.
- Evaluate learned moves with the Pokémon's attacking stats, coverage, accuracy, and useful effects.
- Delay stone evolution for useful level-up moves that would be lost. Improve empty move slots with owned Surf or Strength HMs, even when another partner already knows the field move.

- Hold the mobile direction and action buttons to repeat input, with larger touch targets and cancellation on release, page hiding, or focus loss.
- Identify Gen 2 shiny-compatible DVs with a distinct star badge in the party, PC, and Pokédex. Add shiny filters, wild sighting counts, capture and custom gift counts, and a current collection count.
- Preserve shiny partners from automatic release, NPC trades, and trade offers. Prioritize shiny captures and pause for manual control if a shiny cannot be caught with the available balls or storage space.
- Permanently delete stopped adventures using typed name confirmation. Interrupted deletions stay archived and can resume, while independent backups and shared ROMs remain available.
- Keep emulated sound hardware running while muted so reconnecting listeners and cable trades preserve audio state. Upgrade supported older muted checkpoints in memory.
- Add 12 GBC-inspired whole-screen palettes in Adventure Settings. Apply palette changes live, including while paused, without changing game state. Remember the choice per adventure.

## 0.4.17

- Exclude unfinished sprite downloads from backups so installation and backup creation can safely overlap.

- Add an optional community sprite installer in Settings, with download progress, previews and a switch back to default artwork.

- Refresh migrated cartridge portraits without requiring a hard refresh, and recheck replaced image files on later page visits.

- Heal Pokémon whose stored HP exceeds their recalculated maximum after PC withdrawal, preventing repeated save reloads during League rematches.
- Add a nickname pool editor with full names, built-in choices, exact exclusions, and a pool size preview.
- Load adventures from verified backups as separate stopped copies, with automatic trading disabled. Show backup dates and sizes in Settings.
- Present repeat visits and Mew walking requirements as progress cards in Adventure Stats, with separate ready, pending and League-win states.
- Delete saved backups with confirmation, browse five per page, and see total backup storage.
- Accept legacy discordapp.com webhook addresses and normalize them to discord.com.

- Add live per-adventure speed controls and clearer Pause, Resume, and Save now actions.

- Fix adventures waiting forever when a poison faint message interrupts a map crossing.

- Add opt-in live game audio at any simulation speed, including Max.

- Add bright type-colored backgrounds with soft spotlights behind Pokémon portraits in the live team, PC, and Pokédex.
- Update the Docker build tool uv to 0.12.21 from dependency PR #32.
- Fix PC layouts at intermediate window widths and fit collection cards to the available space.
- Add editable trainer and rival names with random suggestions when creating adventures.
- Suggest editable adventure names with a button to generate another.

- Expand built-in nickname vocabulary to 100 prefixes, 70 suffixes and 6,117 names.
- Add Discord webhook and Telegram bot notifications in the Library. Enable any
  number of named ntfy, Discord and Telegram integrations, each with its own event
  filters, adventure subscriptions and test button. Existing settings migrate automatically.
- Preserve ntfy settings and separate provider credentials when switching.
- Reuse event filters, screenshots, journal links and test delivery across providers.


## 0.4.16

- Add global custom nickname prefixes and suffixes for future catches and League gifts.
- Rotate a capable reserve into each new League rematch while retaining the strongest
  teammate, field-move coverage, and trade reservations.
- Adopt hash-pinned PokeSim Core 0.1.4 for reusable naming, menu, screen, storage and event flag mechanics. Keep reward timing and gameplay policies in PokeSim.


## 0.4.15

- Set speed independently for each adventure and remove the running-game cap.
  Show actual speed, CPU use, memory use, and recent activity on Library cards.
- Reduce repeated collection decoding, rendering, training destination scans, and
  navigation cache memory. Preserve the original evolution-training destinations.
- Export standard cartridge `.sav` files from the Library. Return to the Library
  through the PokeSim logo and fit the complete game image in fullscreen.
- Improve Victory Road return routing and release held inputs after restoring saves.
- Reopen legendary encounters after walking milestones. Add repeat Eevee, dojo,
  fossil, and supported NPC trade visits after 100,000 new steps by default.
- Keep League rewards to random starters. Repeat Mew requires 1,000,000 new steps
  followed by another League win, with one initial Champion gift.
- Count custom gifts in catch totals and protect the last copy of legendary Pokémon.
- Record marathon times and personal bests. Recover individual League wins only
  when historical identity evidence supports attribution.
- Refresh README screenshots and lead installation with Docker for servers and
  package-manager commands for desktops.
- Update security checks to exercise supported controls after removing global limits.

## 0.4.14

- Split Journal into Entries and Stats with matching segmented navigation.
- Track collection power, strongest-six power, average DVs and level, catches,
  recorded steps, battles, observed damage, marathons, and game hours.
- Preserve activity totals across restarts and checkpoint restores. Keep hourly
  trend samples for 30 days and daily samples afterward with bounded chart responses.
- Label chart scales, reveal small collection improvements, and leave gaps for
  missing measurements. Express DV changes in percentage points.
- Preserve collection measurements when saving immediately after restart and retry
  failed statistics transactions without losing capture counts.
- Route Stats correctly through the multi-adventure manager.

## 0.4.13

- Give all Generation I type badges a shared color palette on the live team,
  Pokédex, and PC, including Pokémon details and Pokédex move types.
- Include permanent species typing for party and stored Pokémon in the PC API.
  Keep text labels and high contrast in light, dark, and automatic themes.

## 0.4.12

- Add an occasional Kanto Marathon after the Champion victory. Follow an ordered
  seven-town course, record steps, battles, healing stops, and time, and celebrate
  with a short journal entry and screenshot.
- Save marathon progress and personal bests across restarts. Keep missing Pokédex
  entries and urgent supplies ahead of recreation, with bounded attempts and a
  six-hour game-time interval between races.

## 0.4.10

- Add estimated DV rarity and fully trained potential Power to Pokémon details,
  using the shared probability API in PokeSim Core 0.1.2.
- Prioritize strong DV candidates for training, require meaningful potential gains
  before retraining duplicates, and bound hunting before training ordinary partners.
- Keep trained veterans until their replacements catch up. Protect rare finds from
  automatic release and trading, with existing locks and explicit offers respected.

## 0.4.8

- Use PokeSim Core 0.1.1 for ROM identities, memory addresses, text and numeric
  decoding, individual Pokémon fields, and party and bag reads. PokeSim and
  PokeAgent Bench now consume the same versioned implementation.
- Install Core automatically with the native package and Docker image. Preserve
  existing adventures, saves, trading, automation, and application data types.

## 0.4.7

- Fix Game Corner prize confirmation when an older menu cursor remains visible.
  Adventures with enough coins can finish purchasing Porygon instead of timing out.

- Keep Pokémon details focused on stats and counts. Move DV, training, ranking, and
  victory-count explanations to the linked Pokémon stats guide. Separate stats,
  PC storage, and trading into clearly named documentation pages.
- Default All Pokémon to highest Power first. Calculate Power from offense,
  durability, and speed instead of adding stats equally, and keep Stat total as
  a separate sort and API field.

## 0.4.6

- Fix the first ROM upload on fresh Docker and native installations. Generate portraits
  after automatic adventure setup, using the library's verified reference data instead
  of the legacy data directory. No manual prepare-data command is needed.
- Gate Docker releases on first ROM upload, automatic reference setup, portrait generation,
  worker startup, saving, and restart in an empty library without legacy game data.

## 0.4.5

- Resolve equal filesystem timestamps using autosave filename timestamps, so selecting
  and pruning saves consistently keeps the newest checkpoint.
- Add user-account installers for macOS, Linux, and Windows that manage Python 3.12
  and install the released wheel without Git or pipx.
- Add a Docker quick-start configuration with a persistent named volume, removing
  manual data-folder ownership steps for new installations. Existing bind mounts keep
  their defaults. Local browser URLs now follow custom HTTP ports automatically.
- Refresh installation, updates, backups, and troubleshooting guides, and move retired
  single-game instructions into the historical archive.
- Test installer retries and the Docker quick-start lifecycle in CI, isolate smoke tests
  from inherited Compose settings, and preserve named volumes in the HTTPS proxy recipe.
- Include versioned installers and quick-start configuration in release downloads. Keep
  releases in draft until all uploads are verified, so install commands keep working
  while the next release is built.

## 0.4.4

- The Pokédex filter strip pins flush against the top rail. A gap between them let the cards
  show through as they scrolled past.
- On a phone, adventure pages pin only the tab strip again, as the Library does. The rail's script
  measured the Library breadcrumb instead of the tabs, so all three rows stayed pinned, about a
  sixth of the screen.
- PC storage's box list scrolls inside the window on wide screens, so its top no longer slides
  under the rail while the lower boxes are out of reach.

## 0.4.3

- A missing Pokédex entry now always comes first. Weighting it only raised its odds, so DV hunts,
  rematches and the rule against repeating an activity kept taking turns, and two adventures passed
  1,500 game hours with Dragonite one evolution away. Rematches still come first when money runs out.
- Training toward a level evolution counts as progress. A turn that ended on time was deferred as a
  failure, with a longer wait each time, even while the partner gained levels all turn. Those turns
  now last as long as a training step and can be picked again straight away.

## 0.4.2

- The road so far charts the long goals. Badges are done within the first day, so their line
  gives way to level 100 species and perfect finds, counted the way the Pokédex counts them. Their
  history starts with this release; the journal never recorded them.
- The Pokédex drops the "About these counts" panel below the totals.

## 0.4.1

- The Journal's road-so-far charts now show. Their section shared an id with the live page's
  exploration count, which the shared page script wrote into it, replacing the charts with a line of text.

## 0.4.0

- The Journal opens with the road so far: Pokédex registered, badges and League wins over time,
  one step line each on a shared clock. Adventures from before this release are rebuilt once from
  their Journal entries; seen counts start with this release.
- Finished exchanges stop piling up on disk. Aborted exchanges drop their staged snapshot as released
  ones do, only the newest twenty finished exchange folders are kept, and an adventure database with
  more than 32 MB of free pages is compacted when the adventure starts.

## 0.3.8

- Journal screenshots no longer catch a fade. An entry recorded on a blank screen keeps waiting,
  up to ten seconds of game time, for a frame that shows something, and its ntfy push waits with it.
- The trading page never waits on an adventure worker. Inventories for a new exchange are read with
  no lock held and checked again before the exchange is recorded, so a slow worker no longer blanks
  the page or holds up adventure starts for up to 110 seconds.
- Automatic trade matching is about eleven times faster: 0.19 s instead of 2.1 s for a pair of full
  libraries, every ten seconds, in the manager process.
- Ruff checks the Python code for unused and undefined names in CI.

## 0.3.7

- Pages load fast. Pooled worker connections and `TCP_NODELAY` remove a ~40 ms stall on every
  proxied request; assets are fingerprinted and cached for a year; responses are gzipped. Local
  game requests go from 21–45 ms to 2–5 ms, and a repeat visit to the live page from about 1 MB
  to 30 KB.
- Pages hold still while they load. The scrollbar track is reserved, the status pill and the
  adventure switcher have fixed slots, and the version is printed by the server. Worst layout
  shift goes from 0.96 to 0.02.
- The live screen streams native PNG frames. `/frame.jpg` and `/stream` keep their paths but now
  carry `image/png`.
- Polish: a cleaner Library › adventure trail, correctly spaced digits and punctuation in the
  panel font, one-line Pokédex card heads, matching dropdowns on every page.

## 0.3.6

- Every page moves onto one instrument-panel design: shared tokens, one component sheet and a
  light and a dark theme. Six drifting stylesheets are gone.
- Boxes line up. The live screen and the six party bays end on the same line and the plan spans
  the page; settings panels, library cards, journal entries and the PC's box list are sized to
  their neighbours.
- Portraits scale by whole pixels everywhere, from one shared scaler.

## 0.3.5

- Read the 151 front portraits out of your own cartridge. Adding a ROM now decodes every front
  sprite from it into `assets/sprites`, so the Pokédex and the PC are illustrated without anyone
  hunting for artwork. Nothing is shipped and nothing is fetched for this — the pictures were
  always in the ROM you supplied. A file already in that folder is never replaced, so a
  hand-installed pack still wins. The decoder is a port of pret/pokered's `home/uncompress.asm`
  and every one of the 151 matches that project's reference art pixel for pixel, including Mew,
  whose header sits outside the base-stats table because it was squeezed into 300 bytes of
  leftover space late in development.
- Stop storing a save state with journal entries at all. 0.3.4 narrowed this to eight event
  types; it should have been none. The rewind it powered is refused outright on any adventure
  that has completed a trade, because `can_rewind` requires no `trade_barrier` and every earlier
  checkpoint predates the barrier — so two live adventures were holding 456 MB of save states for
  a button that could not appear on either of them. Going back to a moment is what the twenty
  rotating autosaves, the League entry checkpoint and the before-stall checkpoint are for, and
  those are bounded. A journal entry now costs its screenshot, about 3.6 KB. Entries written
  earlier keep the states they already have, so nothing that rewinds today stops working.

## 0.3.4

- Keep a save state only for moments worth returning to. A rewind stores a whole emulator save
  state, and one was kept for every *notable* entry — which conflated three different questions,
  because notable also decides what reaches the feed and what sends a notification. Levelling up
  and walking into a Pokémon Center are worth reading and are not worth a snapshot: across two
  live adventures they were 1,261 of 2,840 states, and 82% of states belonged to types nobody
  would rewind to. States are now kept for badges, Hall of Fame runs, new partners, evolutions,
  blackouts, stalls and legendary retries only. Existing entries keep the states they already
  have, so no rewind that works today stops working.

## 0.3.3

- Compress the save state kept with every notable journal entry. A PyBoy state is 167 KB of
  mostly zeroed RAM and gzips about ten to one; one is stored for each notable entry so the
  journal can rewind to that moment, and they are only ever added to. A live server was carrying
  456 MB of them across two adventures — 2,836 states against 68 MB of screenshots — which is
  where essentially all of the "40 MB an hour" went. States written before this release stay
  readable, so an existing library keeps resuming and every old entry keeps its rewind.

## 0.3.2

- Stop staging backups and imports in the container's `/tmp`. `create_backup` copied `assets`,
  `adventures` and `interactions` into an unqualified `TemporaryDirectory` before writing
  anything, and the shipped Compose file mounts `/tmp` as a 256 MB tmpfs on a read-only root, so
  the copy went to RAM and failed on any library past about a quarter of a gigabyte — a library
  reaches that in a few hours. The backup stops every adventure first and restarts them in its
  `finally`, so the pre-upgrade backup an operator is told to take was exactly the operation that
  could not finish. Both legacy import paths had the same defect, including the one that extracts
  up to two gigabytes. All three now stage inside the application folder, which is what the
  restore path and three other callers already did.
- Delete the attempt directories of finished Cable Club exchanges. Every attempt keeps two save
  states, two cartridge saves and two screenshots — about half a megabyte — and nothing ever
  removed them, so `interactions/` grew with every exchange and every backup copied the whole
  accumulated tree into its archive. The live server had 377 of them, 174 MB. The newest twenty
  resolved exchanges are kept, an unresolved one is never touched whatever its age because
  recovery still needs its outputs, and zero means keep everything, as it does for autosaves and
  stall bundles. The legacy coordinator already did this; the application one never got it.
- Let an adventure bound its own journal. Every notable event stores a full save state beside its
  screenshot, about 40 MB an hour, and `prune_events` has always existed to trim it — but
  `event_retention_days` was missing from the Library's settings whitelist, so a managed
  adventure could not set it and the pruning call was permanently dead. The live server had
  560 MB of event states across two adventures.
- Answer a busy emulator with a retry instead of an internal error. `runtime.call` raises
  `TimeoutError` when the emulator thread has not reached a queued participant operation in
  45 seconds, and its message asks the caller to retry the same operation — but `TimeoutError` is
  an `OSError`, not a `RuntimeError`, so it escaped the handler's tuple and became a 500 with a
  full traceback in the worker log. Seen firing during ordinary play on the live server, not only
  during shutdown.
- Back off a recovery that keeps failing. An interrupted exchange that cannot be finished — a
  participant record lost to a restore, say — was re-driven every 30 seconds indefinitely, and
  each pass starts the worker again through the recovery path that deliberately ignores a stop
  request. Retries still never give up, because a committed exchange has to be completed on both
  sides, but the interval now doubles to ten minutes and the status explains itself after the
  third failure rather than repeating that progress is saved.

## 0.3.1

- Stop reporting a blackout for a Pokémon that is still being named. `AddPartyMon` raises the party
  count and writes the species list before the nickname screen, and only fills the struct at
  `wPartyMons` once naming is over, so for the 27 seconds that screen is up the new partner reads as
  species 0 with no HP. That counted as a fainted team, so every new adventure recorded two
  "Blacked out!" entries on its way out of Oak's lab and sent the matching notifications, and the
  live page showed the slot as `No Mon`, level 0, fainted. A counted slot the cartridge has not
  filled in yet is now held apart from the team it is joining.
- Stop registering four starters the player never received. The region the Pokédex flags will later
  occupy holds other values for a couple of seconds in Oak's lab, which read as owning Bulbasaur,
  Ivysaur, Charmander and Squirtle at once and put all four in the journal. Every cartridge path
  that registers a species also marks it seen, so an owned flag arriving without its seen flag is
  not Pokédex data and is no longer read as any.
- Keep the post-trade checks when assertions are turned off. The verification that a staged
  exchange left the party, badges, bag, box counts and every untraded slot alone, and that the
  arriving Pokémon is the agreed one down to its struct and original trainer, was written as bare
  `assert` statements, as was the checksum compared just before a staged checkpoint is adopted.
  `python -O` removes those outright, which would have marked a corrupted exchange staged and
  adopted it without a word. They raise now.
- Decode an adventure's response in the application before forwarding it. The proxy streamed the
  child's raw bytes while dropping `content-encoding` from the headers it passes on, so any
  compressed response would have reached the browser as undeclared gzip. Nothing compresses one
  today, which is the only reason this was invisible.
- Name the commands in `pokesim --help`. The help listed the flags for serving the library and
  nothing else, so `adventures`, `import`, `import-pair`, `backup` and `restore` could only be
  found by reading the source, and the usage line called the program `__main__.py` rather than the
  command that was installed.
- Darken the small print on the Pokédex cards. The entry number, the caught and seen notes and an
  unencountered species' name sat between 2.5 and 3.7 to 1 against the card, at nine pixels, so the
  line telling you whether you have caught something was the hardest thing on the page to read.
  Every one of them now clears 4.5 to 1.
- Remove four tools that did nothing of their own. `gen_collection.py`, `gen_strategy.py` and
  `gen_tables.py` were byte-identical shims around `pokesim.prepare_data`, which the data tools now
  name directly, and `prepare_desktop_test_data.py` differed from its sibling by one word of
  docstring. A personal checkout path no longer appears in `link_spike.py`'s error message, and
  `sample_live.py` asks for a host instead of defaulting to one homeserver's name.
- Retake the README screenshots against a library that has a portrait pack installed. Every
  collection view in the old set showed empty squares where the portraits go, which is what a
  reader saw first and is not what the application does: a missing portrait has drawn a numbered
  placeholder since 0.2.0. The live shot is now a battle at 1x rather than whatever frame Max
  speed happened to be on, the PC is sorted by DV rating the way the text beside it claims, the
  Journal has a picture of its own for the first time, and the unreferenced PNG copy of each view
  is gone from the source package.

## 0.3.0

- Stack the plan row on a narrow screen. The three columns it reads across kept their layout at
  every width, so the live page scrolled sideways on a 320 pixel phone.
- Stop reading finished Cable Club trades at startup. Every completed exchange kept the whole
  policy snapshot it was staged from, which on a long-running adventure is mostly the learned
  navigation graph, and startup parsed all of them to act on none of them. An adventure with 229
  finished trades needed more than three gigabytes to open, missed its readiness deadline, and was
  started again by the trade recovery waiting on it, which held the machine in that loop until
  nothing else on it could run. Recovery now reads only unfinished exchanges, releasing a trade
  drops the snapshot it no longer needs, and records kept by earlier versions are compacted as
  adventures start.
- Say why an adventure would not start. The cleanup that stops a worker which never became ready
  reported its own shutdown deadline instead, so the reason the adventure failed was replaced by a
  message about stopping it everywhere that error was shown.
- Train in steps of ten levels instead of aiming straight at 100. Training was also the only kind
  of work exempt from the planner's recency decay, so once it started it kept winning the draw and
  a single partner could hold an adventure for hundreds of game hours while trades and unregistered
  species waited. It still leads when there is nothing new to register, by 247 draws to 173 in the
  settled case, rather than by never stopping.
- Value a trade that triggers an evolution at 40 even when the evolved species is already
  registered. Kadabra coming back an Alakazam scored nothing once Alakazam was in the book, despite
  the cable being the only way it can happen.
- Say what crossed the Cable Club. A completed trade recorded the same sentence every time and drew
  a placeholder beside it; the entry now names both Pokémon and the trainer on the other end, and
  the journal card shows the two of them either side of a swap arrow. Events gained a `detail`
  column for that, added by the store's own migration. Trades staged by an older build keep the
  previous wording.
- Build nicknames from prefix and suffix pairs, 1,616 of them instead of 100. An adventure
  remembers every name it has used, so after a hundred Pokémon the draw fell back to the whole list
  and began repeating. The written names are unchanged and still come first.
- Encode a game frame only while something is asking for one, and no faster than the stream shows
  them. At Max speed the emulator was encoding about 1,100 JPEGs a second for a viewer that shows
  fifteen, whether or not a browser was open: Max goes from about 74x to about 314x real time.
- Decode screen tiles and event flags from lookup tables, worth about 14% of a headless run on its
  own.
- Simplify the top bar. The adventure bar carried eight items in one row using three different
  looks for navigation, and the link that left the adventure was bolder than the page you were on.
  One breadcrumb answers where you are, tabs share one active treatment with the library, and the
  edition badge that three other places already stated is gone.
- Give the live page its space back. The plan moves to a full-width row along the foot, the game
  screen grows from 400 to 560 pixels, and the team column runs the full height beside it with six
  slots, each card carrying its moves, remaining PP and DV rating.
- Hold the plan steady. The planner reports its gap between projects as an objective of its own, so
  the row cycled between the real goal, "Plan the next adventure project" and the ceremony several
  times a minute.
- Cut the Pokédex overview to registered, seen, caught, level 100 and perfect finds. Level 100 was
  labelled and badged with a star, which put a milestone in the same visual language as the DV
  ratings beside it; it reads as a flag now. Three-star DVs are still recorded, badged and
  filterable.
- Give the app a mark of its own, a handheld rather than the `p.` lockup, in the browser tab and
  the top bar.
- Let the seed vary a stall hunt that continues from a checkpoint. A checkpoint carries the policy's
  own random state, so `tools/find_stalls.py --seed` was ignored and four postgame hunts with four
  seeds were one hunt repeated four times. Scenario replays still make the original choices.
- Put new Pokédex entries before the level 100 grind. While any missing species can be caught or
  evolved, those projects are chosen about two times in three and training about one in five. It
  used to be the other way round, and wild Pokémon stop near level 45, so two adventures spent most
  of 400 game hours in Pokémon Mansion with 27 obtainable entries missing. Once nothing new is on
  offer, training leads as before.
- Evolve a partner with a stone before training it to level 100. A Weepinbell was being trained
  with Victreebel unregistered.
- Stop building standalone executable bundles. The PyInstaller build, its checks and its workflow are
  removed. Install the Python package with pipx, or run the container.

## 0.2.1

- Train for the League in Route 23's grass. Training places were found by the overworld's grass
  tile, and Route 23 uses the Plateau tileset's, so the goal had no destination. A fresh run with
  eight badges drifted along Route 21 for seventeen game hours before entering the League.
- Keep Mt. Moon as the goal wherever a side project leads before it is cleared. Back in Viridian
  Forest the goal became training for Misty on Route 24, which lies beyond the mountain, so two of
  three fresh runs wandered between Route 1 and Route 22 and reached Misty after nine game hours
  instead of three.
- Choose the second League battler the same way whatever the party order. With two partners tied
  for the highest level, moving the chosen partner to the lead changed the choice, and a run with
  eight badges swapped Lapras and Muk in the party menu of Pokémon Mansion indefinitely.
- Keep each stall for later. An adventure's `stalls/` folder holds the moment a stall was reported
  beside the first autosave after the last achievement, which the rotating autosaves had long
  dropped by then. `KEEP_STALL_BUNDLES` sets how many are kept, 5 by default, 0 for none.
- Replay stuck scenarios as regression tests with `tools/stuck_scenarios.py`. A scenario is a copied
  save, optionally edited into a harder situation such as a frozen party with no cures at the League door.
- End a battle in which nobody can act. The original trainer routine favours any move of a super
  effective type, so Lorelei's Dewgong only uses Rest against a frozen Muk and never knocks it out.
  The player hands over to a partner the foe does attack, and when there is none the save from
  before the battle is reloaded at once instead of after the battle timeout.

## 0.2.0

- Respect the badge checks on Route 23, plan restocking only at shops that can be reached, and spend
  vitamins and Rare Candies when the bag is too full to buy Poké Balls. A run with six badges and a
  bag of keepsakes argued with the Volcano Badge guard on its way to the Indigo Plateau shop.
- Restart a League attempt that cannot be finished. A checkpoint is kept from the moment the
  attempt begins, and it is used when a battle runs past the timeout twice with no progress between.
- Tell party members of one species apart when changing the lead. With two Haunters the run
  thought the stronger one already led, and reopened the party menu at a gym door forever.
- Buy Full Heals before the League, keep the save from before an endless battle until the
  timeout reloads it, and idle a random moment after that reload so the battle plays out
  differently. Lance's Dragonair can use Agility forever against a frozen last partner.
- Heal at a real Center once Silph Co is freed, because its nurse stops healing then, and stand
  next to her before that instead of two squares away. A sleeping partner kept a run at her side indefinitely.
- Hand over or revive a partner when the active Pokémon is frozen. Freeze never thaws in these
  games, and a foe with only Normal attacks could not finish a frozen Ghost, so the battle never ended.
- Find a Cut, Surf or Strength partner in any PC box and open that box before withdrawing.
  A run whose gift Lapras sat in another box hunted for a Surf partner it could never reach.
- Keep fighting with the last partner standing. The party menu used to choose the partner
  already in battle, which the game refuses, and the battle never ended.
- Leave edge exits such as cave mouths by walking outward. A run that needed healing paced
  between Victory Road 2F's two east exit squares indefinitely.
- Sell a spare valuable to raise the Safari Zone entry fee. A run that reached the gate
  short of the fee used to talk to the attendant indefinitely, and shopping now leaves
  the fee untouched until Surf and the Gold Teeth are collected.
- Report a stall. An adventure with no achievement for two hours of game time and
  fifteen real minutes records a `stall` journal entry with the saved moment, shows
  Stuck? on Live, and sets `stalled` in the Library summary. Managed trades do not
  count as progress. `STALL_ALERT_GAME_MINUTES=0` turns it off.
- Add `tools/find_stalls.py`, which plays an isolated adventure at full speed and keeps
  a replayable bundle for every stall it finds.
- Keep the last Surf partner out of automatic trades, and stop revisiting the Silph
  worker once his Lapras is registered. A run that traded the gift Lapras away before
  collecting HM03 had no reachable way to cross water.
- Set up phone notifications from the Library's new Notifications page, with no
  account or settings file. Choose the ntfy server and topic, generate a random
  topic, add an optional access token, and send a test notification.
- Choose which adventures notify and which kinds of news are sent, including a
  "Stuck or needs attention" kind. Changes reach running adventures right away.
- Name the adventure in every notification title, and announce completed trades once.
- Keep `NTFY_URL`, `NTFY_TOKEN`, `NTFY_MIN_PRIORITY` and `NTFY_MUTE` as the defaults
  until notifications are saved in the Library.

## 0.1.2

- Install with one pipx or pip command from the repository, with no checkout, uv,
  or release URL to keep up to date.
- Point the container quick start at the latest published release and image.

## 0.1.1

- Show All Pokémon in the PC as a compact card grid again, so many more partners
  fit on screen. Lock and trade actions are in each partner's details.

## 0.1.0

- Show the trainer, badges, registrations, League wins, money and play time above
  the Live game and party panels.
- Publish GHCR images automatically when a GitHub release is published, with anonymous pull
  verification, and versioned Compose downloads for Python and Docker releases.
- Consolidate the Adventure Library and independent Red and Blue workers on main.
- Coordinate automatic Cable Club trading with protected partners and recovery.
- Add PC DV star ratings, rating filters, and persistent three-star Pokédex counts.
- Keep level 100 and perfect-DV milestones across checkpoint restores.
- Track captures, current ownership, and individual League victories.
- Improve repeat catching, training, NPC exchanges, healing, and PC cleanup.
- Preserve party detail dialogs and use one global simulation pace setting.
- Update dependencies and verify Python installations across five native targets.
- Align publication with Python packages and Docker, verified draft checksums,
  and the Adventure Library startup and worker lifecycle.

## 0.2.0rc31, experimental beta

Desktop setup, collection controls, and lifecycle hardening. Existing deployments
must be upgraded separately.

### Lifecycle and verification

- Report final-save failures as unsuccessful server exits.
- Share runtime ownership between desktop and server launchers. Hold an adventure
  directory lock until the worker stops and its database closes.
- Clear stale input, recovery timers, and transient menu state on appropriate
  transitions while preserving checkpoint memory and existing journal history.
- Extract shopping and storage controllers with explicit state and decision inputs.
- Report source revision and dirty state, and embed build identity in distributions.
- Add real Chromium scenarios to CI and release checks, plus bounded private replay
  comparisons with progress sampling and input-integrity checks.

### One-time Mew reward

- Award one level-5 Mew after defeating the final Champion rival, separately from
  repeatable Championship rewards. Existing Mew registrations and delivery records
  prevent another gift after rematches, trades, or reloads.
- Remove Mew from the random reward pool. Preserve pending selections for the other
  seven species and existing Pokémon. Reward-enabled coordinators also enable the
  separate Mew gift, including policies carrying the older disabled Mew flag.

### Desktop and collection controls

- Add the desktop launcher with local browser setup, verified reference preparation,
  persistent save locations, process locking, and native packaging workflows.
- Add game-local trading views, explicit offers and withdrawals, and partner locks
  that protect against automatic release and trading.
- Separate physical box browsing from the sortable whole-collection view.

### Repository maintenance

- Index current documentation and archive earlier roadmap, status, and operations logs.
- Extract event-page rendering and its rewind handler. Display rejected rewind requests
  without leaving the event page.
- Run all browser checks and local documentation link checks in CI and release validation.
- Include README screenshots in source packages and verify newer runtime assets.

## 0.2.0rc30, avoid distant shopping for optional supplies

- Require affordable core supplies or saleable items before starting distant ordinary
  shopping trips. Keep optional top-ups in the current mart and preserve legendary preparation.

## 0.2.0rc29, renew preparation through real training gains

- Renew preparation time only when the selected trainee gains XP. Bound total training
  and preparation to 150 game minutes while retaining inactivity checks.

## 0.2.0rc28, productive training with bounded preparation

- Separate preparation from active training budgets, persist progress across saves and
  trades, and favor nearby training targets. Show preparation separately in Live.

## 0.2.0rc27, include the party in PC comparisons

- Include party members in combined searches, sorting, and strongest-partner rankings.
  Add a Party scope with the same stat details as boxed Pokémon.

## 0.2.0rc26, find the strongest stored partners

- Add Power and individual-stat sorts using calculated current-level stats, plus a
  strongest-partners shortcut and five-stat breakdown.

## 0.2.0rc25, retreat from stalled Victory Road healing

- Try one ordinary Escape Rope when healing recovery stalls in Victory Road. Preserve
  the attempt across saves and trades until the party is fully healed.
- Preserve recent valid event observations through short invalid PC-transfer readings.

## 0.2.0rc24, independent exchange safe points

- Request each game's safe checkpoint independently within a shared retry window.
  Abort rejected or timed-out preparation and release its holds.

## 0.2.0rc23, share safe points between rewards and trades

- Give overdue useful exchanges a turn after reward delivery attempts. Persist the
  scheduling state so a reward backlog cannot indefinitely displace trades.

## 0.2.0rc22, recognize PC withdrawals in either write order

- Avoid recording a release when cartridge RAM updates a withdrawal in separate steps.
  Retain genuine release events and existing journal history.

## 0.2.0rc21, complete Articuno's current puzzle

- Plan the Seafoam B3F boulder drops before attempting Surf on B4F, preserve completed
  drops across reentry, and avoid dropping the player through the holes.

## 0.2.0rc20, recover missed legendary encounters

- Restore eligible missed encounters after leaving the room and waiting a persistent
  retry delay. Preserve damage, spent items, and progress. Registered species stay resolved.
- Correct generated toggle-object indexing used by late-map visibility flags.

## 0.2.0rc19, prepare and complete legendary expeditions

- Give legendary projects their own priority, bounded budget, supply preparation, and
  progress accounting. Use status and balls without potentially lethal damage attacks.

## 0.2.0rc18, repeatable Championship rewards

- Award one random level-5 starter, Eevee, fossil Pokémon, or Mew for each newly observed
  Championship, with durable delivery and pending claims when storage is full.
  The rc31 candidate above separates Mew from this historical pool.

## 0.2.0rc17, varied choices and broader exchanges

- New runs choose a seeded random fossil and Eevee evolution, persisted across reloads.
- Optional last-copy trades unlock new Pokédex registrations while protecting parties,
  current projects, and explicitly protected species. Unique partners are not exchanged
  merely to restore collection gaps or improve stats.
- An optional one-time postgame PokeSim Mew distribution uses backed-up checkpoints,
  verified inventory preservation, and the existing durable hold and recovery controls.
  Gifts are labeled as custom events and counted separately from trades.
- Starter and Eevee supply farming remain outside scope.

## 0.2.0rc16, scoped automatic trading

- Coordinate trades through authenticated controls and durable game holds, without Docker access or a root service.
- Recover holds across game restarts and load both committed inventories before releasing either adventure.

## 0.2.0rc15, regular exchanges between trusted adventures

- Enable useful spare exchanges for explicitly configured peers, including exclusives, trade evolutions, and meaningful training upgrades.
- Stage and verify both saves, journal completed exchanges, and recover interrupted transactions without repeating a swap.
- Prevent restores from undoing one side of a completed exchange. Show trade history and opportunities on the board.

## 0.2.0rc14, compare stored partners

- Sort selected or all storage boxes by level, total DVs, total stat experience, total experience, Pokédex number, species, nickname, or box order.
- Apply sorting before pagination, keep the selection in the URL, and show individual stat totals on cards and in details.

- Record verified training gains as partial progress when the idle guard abandons a project.
- Keep the idle deadline and retry delay, without escalating productive attempts as repeated failures.

## 0.2.0rc13, count reserve preparation once

- Start a fresh training idle window when the selected partner first reaches a stable party snapshot.
- Persist that milestone through reloads and keep the overall expedition deadline unchanged.

## 0.2.0rc12, leave Seafoam through the ladders

- Avoid Seafoam floor holes during routine navigation, including remembered steps that previously fell between floors.
- Route exhausted parties out of the fall-and-current loop to healing and resume the adventure.
- Keep the held rc11 obstacle experiment out of this release.

## 0.2.0rc11 candidate, respect obstacles on remembered routes

- Apply observed solid-object positions to remembered steps on the current map. Preserve distant learned routes until fresh object positions are available.
- Stop walking through a remembered Victory Road route when a boulder has returned to the path.
- Allow the route again when the object moves away or is confirmed hidden.

## 0.2.0rc10, verify training after PC transfers

- Accept training progress in battle or after returning to the overworld, avoiding temporary level values during PC withdrawals.
- Keep transfers and missing party entries from resetting the training idle timer.
- Preserve project state across reloads and count subsequent experience and level gains normally.

## 0.2.0rc9, recover routes after Victory Road switches reset

- Ignore remembered steps through currently closed puzzle gates.
- Reach the upper puzzle by ladder when reentry leaves the lower boulder inaccessible.
- Preserve existing saves, parties, and ongoing postgame projects.

## 0.2.0rc8, persistent postgame projects and varied starters

- Collect nearby reachable ground items during ordinary travel and collection expeditions, including caves. Verify collection, respect bag capacity, and preserve the original project during bounded detours.
- Choose a seeded random starter for new adventures, with a persisted choice and a fixed `STARTER` setting.
- Rotate postgame collection, evolution, training, and exploration projects using persistent recent choices and outcomes.
- Train party and stored partners toward level milestones, with progress measured for the selected partner.
- Increase retry delays for repeated failures and bound the retained planning history.
- Keep old checkpoint compatibility and retain existing Pokémon when configuration changes.

- Register the received Pokémon and any trade evolution in the recipient's Pokédex when staging a save-based exchange. Verified on copied Red and Blue saves. Live trading remains disabled.

## 0.2.0rc7, continuing adventures and visible progress

- Restore planner timing safely and replan stationary objectives without rewinding the game.
- Clear the loose east-corridor boulder when returning through Victory Road.
- Check every expedition's route and retire unproductive objectives with a retry cooldown.
- Show Live activity and the last achievement with its age.
- Keep playtime announcement history across checkpoint reloads.
- Package the read-only trade board and save-based trade executor.
- Consolidate the deployed Live, Pokédex, PC, journal, nickname, storage, and persistent clock work into a reproducible release.

- Add a `/pokedex` page: all 151 entries with types, base stats, learnsets, evolution families, and Kanto locations, filtered by search, type, record, and availability.
- Show the traveling party and every storage box, with each resident linked to its Pokédex entry.
- Serve entry data from `/api/pokedex` and live records from `/api/pokedex/status`, and link out to Bulbapedia, Serebii, and Wikipedia.
- Add sixteen tests covering the reference data, the live status shape, and the new endpoints.
- Stop planning Pokédex projects that need the PC when storage cannot serve them: with a full party and every box full, the run no longer walks to a PC and cycles its menu.
- Release spare stored duplicates to keep about five storage slots free, so an unattended run never runs out of room. One copy of every species always survives, the lowest-level duplicate goes first, and a current evolution project's partner is never released.
- Answer a release confirmation only while a release is the active goal, and decline it otherwise.
- Record releases in the journal at minimal priority.

## 0.2.0rc6, unidentified ghost encounters

- Flee wild Pokémon Tower encounters before obtaining the Silph Scope.
- Preserve normal decisions for trainers, identified ghosts, and battles outside the Tower.
- Add ten regression cases and verify escape from a copied stalled checkpoint.

## 0.2.0rc5, storage withdrawal fix

- Allow an evolution partner to be withdrawn from a full box when the party has space.
- Stop selecting the source box again once it is already active.
- Keep capacity handling for full parties and boxes without the requested partner.
- Add four regression tests and verify the fix against a copied game checkpoint.

## 0.2.0rc4, reliable game display

- Load and decode one game image at a time, capped at 10 display frames per second independently of game speed.
- Retain the last good image through request failures and invalid frames, with bounded timeouts and automatic recovery.
- Stop hidden-tab frame downloads and remove competing MJPEG reconnect handlers.
- Add browser-controller regression tests for serialization, decode failures, timeouts, and visibility changes.
- Leave emulator behavior, game speed, save formats, and health checks unchanged.

## 0.2.0rc3, planner reliability fix

- Share one bounded navigation search across collection candidates to prevent repeated route searches from stalling emulation after the League.
- Keep the health threshold unchanged and add regression tests for search reuse, directionality, obstacles, and search limits.
- Preserve failing health details and correct stopped-run statuses in the endurance harness.
- Detect campaign completion from the saved Hall of Fame count after leaving the ceremony.
- Include Docker, Compose, proxy, and validation files in the Python source archive.
- Correct release status claims to disclose the failed earlier endurance run.

## 0.2.0rc2, experimental public beta

- Start a clean public source history with original code under MIT.
- Publish versioned Docker image archives and source packages with checksums, without requiring registry or GitHub credentials to download.
- Document local game-data preparation, supported platforms, access controls, backup, upgrade, and rollback.
- Provide private vulnerability reporting and explicit beta limitations.
- Preserve the gameplay and checkpoint behavior of the candidate under endurance testing.

The prior engineering candidate established atomic checkpoint recovery, rootless containers, authenticated proxy deployment, dependency notices and emulator source preservation, and local preparation of game content. The first endurance run later stopped on a campaign health failure. See RELEASE_STATUS.md for current results.
