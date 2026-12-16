# PokeSim 0.7.10 release

This release stops runs from reloading a hunt for a rare Pokémon as if it were stuck, and
prices every hunt by the chance it finds a copy worth keeping. Gold, Silver and Crystal give
the Lucky Egg only to a trainee that leads the training walk. There is no database change.

## Fixes

- A hunt for a rare Pokémon is no longer taken for a stuck run. In Gold, a Pokédex hunt for
  Chansey that met none was reloaded four times in one day. A hunt now counts as healthy
  while its map keeps giving wild battles at its method's usual pace, whatever it meets. A
  hunt that stops meeting them stands down, and the run picks other work.
- A hunt is priced by the chance that a copy worth keeping turns up before its time runs out,
  by one rule in all six games. A hunt that rarely meets a copy worth keeping now waits behind
  likelier work.
- A catch is no longer refused because its PC visit would release a rarer spare that goes
  anyway. A catch is judged by the one release it adds.
- In Gold, Silver and Crystal, the Lucky Egg goes only to a trainee that leads the training
  walk. A level 70 Ditto that knew only Transform held the egg for 28 battles while a partner
  led, and gained nothing.
- A Marathon race between two checkpoints no longer reaches the no-progress alert. Each
  checkpoint reached counts as progress, and a race stuck between two still alerts.

## For hosts and contributors

- The log names each hunt's method when it is picked and when it ends, writes one line per
  Gold, Silver or Crystal legendary trip with its outcome, and sums refused wild Pokémon into
  one line per hunt.
- Each adventure keeps a count of the hunts a backstop floor refused. 0.7.9 ignores it.

See the [changelog](../CHANGELOG.md#0710) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.10`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore stays at 0.13.1 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6,
and the Library database stays at version 2, so 0.7.9 can open everything 0.7.10 writes.
