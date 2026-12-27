# PokeSim 0.7.18 release

This release fixes the freeze that stopped trades between adventures on Windows. Adventures use
less CPU, more shiny Pokémon are caught in Gold, Silver and Crystal, and the Pokédex window is
easier to read. There is no schema version change.

## Trades between adventures

- On Windows, a trade between two adventures no longer freezes when it starts. Before, both games
  stayed locked for up to 16 minutes, or until you closed PokeSim. The freeze is fixed and tested
  on Windows. We have not tested a full trade there from start to finish, because our Windows
  tests have no real cartridge.
- On every system, a trade that stops responding for 2 minutes now ends by itself and both games
  go on. Below normal speed the wait is longer, 4 minutes at half speed. Both games keep their
  Pokémon, and the trade history says that the trade stopped responding. The pair is tried again
  later.

## Less CPU

- Long adventures do less repeated work, in all six games. The bot keeps an answer until something
  it depends on changes, reads less of the game's memory twice and writes smaller files.
- In our tests, one of these changes alone cut the CPU time for an hour of play by 12.3% on a late
  Gold save and by 6.4% on a late Crystal save.

## Shiny hunting in Gold, Silver and Crystal

- The bot throws a ball at once at a wanted Pokémon that often flees. Before, it used its first
  turn to weaken it, and most fled first. In replays of two such battles the new rule caught 24 of
  79, and the old one 8 of 79.
- After Red is beaten, the bot buys new balls when it has fewer than 10, if it can pay for at
  least 10 more.
- The notice about a shiny that got away says how many balls were thrown.

## Bot fixes in Gold, Silver and Crystal

- The bot never says yes to releasing a Pokémon or trading it away in a question it did not open
  itself.
- A team that wants to train where no wild Pokémon live walks to the grass or cave floor. Before,
  it could stand still under "Wait for the training map to finish loading". When someone stands in
  the way, it tries another way across.
- A hunt for a Pokémon the PC would not keep no longer starts and stops over and over, and no
  longer asks for help without need.
- A hunt that enters a cave walks straight to ground it can reach.
- Eggs come out at the PC the bot already stands at, before the next shopping trip.

## Pokédex window

- "Where to look" has one entry per place, with its times, methods and rods together. A long list
  opens with the best places first, and "Show all" opens the rest.
- The window is much shorter, with one layout for every game. "How the sim gets it" no longer
  repeats the wild places.

## For hosts and tools

- Trace files, which PokeSim writes for problem reports, now use format 2 and are smaller. PokeSim
  0.7.17 and older, and pokecore 0.14.3 and older, cannot read the new ones. This version still
  reads the old ones.
- `tools/deploy_host.sh` now needs `BACKUP_COPIES`, a folder on a data drive of the machine that
  deploys. The host keeps the 2 newest backups and older ones are copied there first.
  `sh tools/deploy_host.sh --check-space` says in seconds if there is room for a deploy. See
  [operations](operations.md).

See the [changelog](../CHANGELOG.md#0718) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.18`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore moves to 0.15.0 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6 and
the Library database stays at version 2.
