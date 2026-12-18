# PokeSim 0.7.15 release

This release fixes what PokeSim wrote or deleted wrongly, wastes less play in Red, Blue and
Yellow and in Gold, Silver and Crystal, gives Red's CPU back, and reworks the Stats page.
There is no schema version change.

## Data fixes

- A Gen I shiny caught with a ball no longer gets a "Shiny ... could not be caught" journal
  entry. Since 0.7.8, 51 of 52 Gen I shiny catches wrote one. Gold, Silver and Crystal wrote
  none. Entries already written stay as they are.
- A backup Load stopped partway, by a deploy, a restart or the memory limit, no longer leaves a
  broken copy in the Library. The next start deletes the half copy, and trying the Load again
  makes one copy, not two.
- With `EVENT_RETENTION_DAYS` set, badges, League wins, first Pokédex entries and other
  milestones stay in the journal with their screenshot and save. Only routine entries expire.
  The setting is off unless set.
- Each evolution of one species into the next is one kind of milestone, so repeat evolution
  screenshots fall under `EVENT_MILESTONE_SHOT_KEEP`. In Red, Blue and Yellow the nickname used
  to make each evolution a new kind that was never cut. Entries already written keep their
  kind, so the first start after the upgrade removes no files.

## Play

- In Red, Blue and Yellow, two copies of one Pokémon with the same trainer ID, DVs and family
  each count on their own. Only copies in the party earn level credit, and when copies tie only
  the first trains, so the pick no longer flips between them.
- Red uses less CPU with the same decisions. A story change, such as a door or a cleared
  block, now drops only the cached routes into the changed map. On 3 test saves, Red saved 91
  to 417 CPU seconds per hosted hour from this change alone, which shows as more frames an hour.
- In Red, Blue and Yellow, a catch the PC would keep goes past five balls while the bag holds
  enough above the shop's reserve, and a ball goes in when the PC box is full but the party has
  room, as the game allows.
- In Red, Blue and Yellow, a shopping trip for medicine alone walks only to a mart that sells
  a restore the bag has room for.
- In Gold, Silver and Crystal, a ball buy leaves the 3,000 a waiting Day Care pairing needs.
- A game that stays stuck after a reload in place loads the save from the start of its quiet
  stretch, then holds and raises one "Stuck: reloads did not help" event. In Gold, Silver and
  Crystal, a wait for a time or a day that lasts past one game week now counts as stuck.
- A worker restart in a battle no longer starts the battle afresh.

## App fixes

- The Trading page of a Gold, Silver or Crystal adventure no longer fails while the game plays.
  In a test, 42 of 60 page loads failed. A game busy for more than 10 s now says so.
- Starting an adventure whose last worker has not exited yet asks you to try again in a
  moment, instead of starting a second worker on the same files.
- A Cable Club trade that is committed but cannot finish yet no longer blocks every backup.
- A failed import shows its reason on the Library card, not internal file paths.

## Stats page

- The page opens with what the adventure is doing right now, then its progress beside recent
  progress, its collection and shiny totals, and one history chart with a picker. The other
  sections start closed.
- The individual DV highlight and the Potential charts are removed. In Pokédex reads
  Registered, and Caught reads Catches and gifts.
- Fixed: a page stuck on "Reconnecting…", unknown values drawn as 0 in a history chart, a
  desktop game picker that stopped at 1 MB, a Trading warning shown only in a tooltip, and a
  sort button whose screen reader label said the opposite of its text.

## For hosts

- `tools/deploy_host.sh` waits on one release gate, the same one the merge, the tag and the
  publication use. It reads only the main push runs of the commit and stops at once on a test
  that ran and failed. For a release version, it also waits for the published GitHub release.
- The first missed health check of a game logs at INFO. A second in a row still warns.
- `pokesim smoke --with-backup` waits up to 900 s for its backup.

## For contributors

- pokecore moves to 0.14.1, which lets a Gen I ball go in at a full box while the party has
  room.
- Tag pushes no longer run CI or the Python install. Those runs repeated the main push runs of
  the same commit.
- The run limits start their stall clock when collection ends, so a slow collection no longer
  ends a run before its first test.
- The unused manual Cable Club session code and its `--cable-session` worker flag are removed.

See the [changelog](../CHANGELOG.md#0715) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.15`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore moves to 0.14.1 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6 and
the Library database stays at version 2, so 0.7.14 can open everything 0.7.15 writes.
