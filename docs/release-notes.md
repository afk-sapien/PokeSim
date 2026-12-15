# PokeSim 0.7.9 release

This release ends battles that sat for days without a turn passing, and sends legendary and
event returns that have waited for days ahead of training. Gold, Silver and Crystal also drop
hunts for a Pokémon the PC would refuse to keep. Each adventure's database moves to schema
version 6. See Upgrading below.

## Fixes

- A battle that stops advancing now ends. A live Gold run spent days in one wild battle with
  "There's no PP left for this move!" on screen, and every reload brought the same battle back.
  The run now closes the prompt and picks a move that has PP. In all six games, a battle where
  80 inputs pass with no turn gets one backstop. It backs out, presses on, runs from a wild
  battle or switches, in that order.
- A legendary or event return that has waited for days now goes ahead of training. In Gold, a
  Lugia return that had waited 17 days lost to a level 90 training step every time. A return
  is now priced by how long it has waited, by one rule in all six games. When the adventure
  holds only a weak copy, the return goes first from the day it comes back.
- A Gold, Silver or Crystal hunt for a Pokémon the PC would refuse is dropped. A hunt walked to
  a target that the PC's keep rule would release at almost every catch. A target kept on fewer
  than 1 in 100 catches is now dropped, and its hunt waits until the PC changes.

## For hosts and contributors

- Each adventure's database moves to schema version 6, which records when each return was
  delivered. See Upgrading below.
- A nightly install run that never got a macOS runner is retried once, so main no longer goes
  red with no code at fault.

See the [changelog](../CHANGELOG.md#079) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.9`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore stays at 0.13.1 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. At first open, each adventure's database moves from
schema version 5 to schema version 6. The move adds one column to the claims table and dates
each delivered return from its last change. A copy of the database is kept beside it before
the move.

0.7.8 refuses a version 6 database with "This adventure was saved by a newer PokeSim
version". To return to 0.7.8, restore the library backup taken before the upgrade.
