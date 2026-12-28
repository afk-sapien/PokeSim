# PokeSim 0.7.20 release

On Windows, a dropped browser connection could make every page stop opening until PokeSim was
restarted. That is fixed. You can now also ask the bot to hunt, train or evolve a Pokémon you
choose. There is no schema version change.

## Windows

- A browser that dropped its connection at the wrong moment could make PokeSim close its own port.
  The games kept running, but no page opened any more until a restart. If you run PokeSim on
  Windows, please update.

## Ask the bot for a Pokémon

- **Hunt** in the Pokédex: any catch, a shiny or a good rating, at the best place or one you choose.
  Set a limit in game hours or encounters, or none. The form says how long it takes at the current
  speed.
- **Train** and **Evolve** in the PC: train a Pokémon to a level, with or without evolving, or
  evolve it with a stone.
- **Up next** on the live page lists your requests. Change their order, remove one, or add one of
  the last ten again. A request that waits says why.
- The bot does your requests after it has beaten the Champion. You can add them before that, and
  they wait.
- A Pokémon in a request is not traded or released. A copy that a hunt caught is set to never trade.
- The queue takes the place of the pinned goal. A goal you had pinned is not kept.

## Notifications

- A busy adventure no longer sends thousands of messages a day. The first League win or evolution
  comes at once. While more follow, you get one summary an hour, such as "543 League wins, 12
  evolutions".
- "Stuck or needs attention" goes out before everything else. When the push service refuses it,
  PokeSim keeps it and sends it again until it arrives, for up to two days.

## Library and journal

- On a Library card, hours, speed, CPU and memory stand in even columns above the buttons.
- In Red, Blue and Yellow, the journal entry of a trade gives each Pokémon its real level and says
  who first trained the one that arrived. Older entries stay as they are.
- A wrong or damaged import file is refused with a clear message in place of an internal error.

## Under the hood

- Large parts of the code were split and shared, with no change you should notice.

See the [changelog](../CHANGELOG.md#0720) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.20`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore moves to 0.15.1 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6 and
the Library database stays at version 2.
