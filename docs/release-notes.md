# PokeSim 0.7.15 release

This release fixes three things PokeSim wrote or deleted wrongly: a false journal entry for Gen I
shinies caught with a ball, a broken copy left by a stopped backup Load, and milestones lost to
event retention. It also gives deploys and releases one gate. There is no schema version change.

## Fixes

- A Gen I shiny caught with a ball no longer gets a "Shiny ... could not be caught" journal
  entry. Since 0.7.8, 51 of 52 Gen I shiny catches wrote one. Gold, Silver and Crystal wrote
  none. Entries already written stay as they are.
- A backup Load stopped partway, by a deploy, a restart or the memory limit, no longer leaves a
  broken copy in the Library. The next start deletes the half copy, and trying the Load again
  makes one copy, not two.
- With `EVENT_RETENTION_DAYS` set, badges, League wins, first Pokédex entries and other
  milestones stay in the journal with their screenshot and save. Only routine entries expire.
  The setting is off unless set.

## For hosts

- `tools/deploy_host.sh` waits on one release gate, the same one the merge, the tag and the
  publication use. It reads only the main push runs of the commit and stops at once on a test
  that ran and failed. For a release version, it also waits for the published GitHub release.

## For contributors

- Tag pushes no longer run CI or the Python install. Those runs repeated the main push runs of
  the same commit.
- The run limits start their stall clock when collection ends, so a slow collection no longer
  ends a run before its first test.

See the [changelog](../CHANGELOG.md#0715) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.15`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore stays at 0.14.0 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6 and
the Library database stays at version 2, so 0.7.14 can open everything 0.7.15 writes.
