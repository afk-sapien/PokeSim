# PokeSim 0.7.19 release

This release tidies PokeSim up. Parts that nobody could open any more are gone, the Library stays
responsive during a backup, and each Library card shows its speed again. There is no schema
version change.

## Before you upgrade

- Automatic trading between two separate PokeSim installations is gone. Trading between adventures
  inside one PokeSim stays the same. If such a trade is under way, let the old version finish it
  before you upgrade.
- If you never set up a second PokeSim installation to trade with, this does not affect you.

## Library

- Saving a setting while a backup runs no longer freezes every page. The other pages stay open and
  keep working, and a setting that cannot be saved during the backup says so.
- Each card shows its measured speed again, after the hours. Below 10 it reads like 4.0×, above
  that like 293×. A dash stands there while a game is stopped, paused, in a trade or played by
  hand.

## Bot fix in Red, Blue and Yellow

- A game that has reached every goal no longer asks for help with "keeps repeating work" when
  another game asks it for a Pokémon.

## Removed

- The two charts marked "(legacy)" are gone from the statistics page. The numbers behind them are
  kept, and "Steps walked" stays in Gold, Silver and Crystal.
- The old desktop app for a single adventure is gone. Nothing had opened it since the Library
  replaced it.

## For hosts and tools

- The broker and trader containers and their Compose files are gone, along with the settings
  `TRADING_URL`, `TRADING_INSTANCE` and `BROKER_*`. PokeSim ignores these settings and names them
  in one warning when it starts.
- A single game run outside a Library no longer receives League and Mew gifts, since only the
  removed trader delivered them there. Gifts it has earned stay recorded.
- A single game that an old trade left on hold stays paused and loses nothing. The
  [self-hosting guide](self-hosting.md) says how to finish that trade with 0.7.18 first.

See the [changelog](../CHANGELOG.md#0719) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.19`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore stays at 0.15.0 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6 and
the Library database stays at version 2.
