# PokeSim 0.7.14 release

This release plays with less CPU and the same decisions. It also keeps the Library pages
answering while a backup runs and lets a host deploy with no internet. There is no schema
version change.

## Faster play

Measured uncapped on four test games, the same 216,000 frames took less CPU, and every decision
was the same:

| Game | Less CPU |
|---|---|
| Red | 9.0% |
| Silver | 10.4% |
| Crystal | 10.5% |
| Gold | 2.2% |

- The autosave prune finds the entries it may cut through three new indexes, instead of reading
  every entry.
- The trace encodes each record once.
- In Gold, Silver and Crystal, the breeding search starts again only when something it reads of
  a Pokémon changes. A change to HP, PP, experience or friendship no longer starts it.

## Fixes

- The Library pages answer while a backup runs. The six Library pages that read the Library
  database waited for the backup: up to 154.8 s of a 155.3 s backup in a test on a copy of a
  postgame library. They now read without waiting. A game's own page can still say its game is
  stopping or starting, for a few seconds around that game's own stop and start.

## For hosts

- `tools/deploy_host.sh` needs no internet on the host. The deploying machine sends the copy
  helper together with the app image, so the host builds nothing and pulls nothing. An empty
  value the deploy hands the host now keeps its place.

## For contributors

- pokecore moves to 0.14.0. A trace sink's `record` now also gets the record's encoded text, so
  a sink of your own whose `record` takes only the record must take a second argument.
- The nightly and the overnight watch run offline after one sync. A night without network says
  "no network, tests not run" instead of failing on its fetch.

See the [changelog](../CHANGELOG.md#0714) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.14`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore moves to 0.14.0 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database gets three indexes when it
opens and stays at schema version 6, and the Library database stays at version 2, so 0.7.13
can open everything 0.7.14 writes.
