# PokeSim 0.7.8 release

This release fixes runs that stalled, looped or reloaded without end in all six games. Gold,
Silver and Crystal teams train faster after the Champion, and finished Red, Blue and Yellow
adventures spend their time on better copies and training instead of League laps.

## Fixes

- Battles that could not end now end. In Red, Blue and Yellow, a battler held by a foe's Wrap
  and put to sleep stayed asleep for about 200 turns, and the battle timeout reloaded the same
  battle three times. The battler now hands over or leaves, and a battle reload that changed
  nothing is not repeated.
- Gold, Silver and Crystal legendary trips that waited forever now start. A Silver save with two legendary trips
  swapped the party order on every decision and never started either. It now starts its trip
  in 4 game minutes. A Silver Champion that patrolled Route 29 for hours, waiting on a hunt its
  balls could not start, now buys balls or trains.
- A trained-out Gold, Silver or Crystal adventure stays out of the reload loop. A Silver save
  in a shiny loop reloaded 6 times with no progress over 1,600,000 frames, and now reloads 0
  times.
- The Gold, Silver and Crystal Bicycle step no longer holds the story while Rockets block the
  bike shop door. On a Silver replay it held the story for 717,604 frames, and now for 15,608.
- Red, Blue and Yellow walks no longer count a step the game held as a wall. The run picks up
  the Pokémon Tower 6F Rare Candy when its ball is the only way on, and finishes the Seafoam
  Islands current puzzle after any reload.
- A gift, prize or pickup offered into a full bag no longer sends the run back for it forever.
  The run makes room first, in all six games.
- Red, Blue and Yellow no longer record a false level 100 from a party read the game is still
  writing during a withdraw.

## Gameplay

- Gold, Silver and Crystal trainees earn more on the training walk. Over postgame runs of
  432,000 frames on seeds 7, 8 and 9, net experience per frame rose 2.10x in Gold, 1.79x in
  Crystal and 1.08x in Silver.
- A finished Red, Blue or Yellow adventure hunts better copies and trains them instead of
  running the League back to back. On a finished Red save, the League's share of play time fell
  from 72.2% to 13.1%, and better copies caught rose from 0 to 47.
- After the Champion, a boxed Red, Blue or Yellow Pokémon with nothing left to learn walks to
  level 100 at the Day Care. The PC and Pokédex pages show it there.
- Red, Blue and Yellow catch a wanted wild Pokémon by one rule on every goal. On a Red postgame
  save over three seeds of 5,000,000 frames, wanted foes caught rose from 38 to 61.
- A Gold, Silver or Crystal Pokémon holding the Exp. Share, the Lucky Egg or another item a
  plan wants never leaves with it. The item comes off first, or the trade stops and asks the
  owner to free a bag slot.

## For hosts and contributors

- The Library database and each adventure's database now use SQLite's WAL mode, so a busy
  read no longer fails a game's write. See Upgrading below.
- A fresh `pip install pokesim` serves pages again. opentelemetry-api 1.46.0 made every page
  answer 500 with FastAPI 0.165.1. The container image was never affected.
- A login, setup or invite form sent at once by a password manager now waits for the page's
  session instead of failing with "Reload this page before making changes".
- A restart or rewind that cannot save the old game first stops and says why on the page.
  Library startup with 16,941 journal saves took 2.5 s instead of 33.5 s with a cold cache.
- A run that loops or stalls asks for help named by the kind of trouble. A held battle's alert
  names the battle, for example "held in a trainer battle at Route 22".
- For contributors, every save manifest names the cartridge bytes it was played on, and the
  replay tools refuse other bytes.

See the [changelog](../CHANGELOG.md#078) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.8`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore moves to 0.13.1 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. 0.7.8 changes no table, index or schema version in the
Library database or in any adventure's database, and saves keep their format. Some stored
values gain new fields, and 0.7.8 reads values written by 0.7.7 as before.

At first open, the Library database and each adventure's database move to SQLite's WAL
journal mode, which stays set in the file. Each can then have `-wal` and `-shm` files beside
it, holding its newest changes. Copy a data folder only with PokeSim stopped or through a
backup, and keep those files with their database. When you put a database back, remove the
ones beside the old file first. To return to 0.7.7, restore the library backup taken before
the upgrade.
