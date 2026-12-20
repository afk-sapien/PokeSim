# PokeSim 0.7.16 release

This release lights the dark caves of Gold, Silver and Crystal after the Champion, stops PC
churn around water HM users, ends a ball goal that breeding money cut short, and lets you see
your adventures side by side on Statistics. There is no schema version change.

## Play

- In Gold, Silver and Crystal after the Champion, a trip into a dark cave first fetches HM05
  from Elder Li at Sprout Tower and teaches Flash, never to the lead fighter and never over a
  field move. With no Pokémon that can learn it, the cave stays dark as before.
- In Gold, Silver and Crystal, every PC deposit keeps the only party member that knows a water
  HM the player owns. Training could deposit it, the HM goal withdrew it, and the next deposit
  sent it back.
- In Gold, Silver and Crystal, bringing a Pokémon in training out of the PC is priced as the
  training walk it starts, so it no longer swaps a party slot back and forth with a roaming
  Pokémon hunt.
- In Gold, Silver and Crystal, a ball buy cut short to keep money for a waiting Day Care
  pairing ends the ball goal, and no other ball trip is offered until the pairing no longer
  waits. The breeding money is still kept.
- In Red, Blue and Yellow, a development excursion stays the goal shown between decisions. The
  shown goal no longer flips to the pick behind it and back. Play does not change.

## Statistics and Library

- Statistics shows your adventures side by side near the bottom of the overview: species
  registered, level 100 species, shinies held and League wins, each against its own Pokédex.
  Nothing is ranked. A stopped adventure shows its last saved figures with their date. The
  table hides with fewer than two adventures.
- Each Library card shows its collection reading beside League wins. CPU, memory and speed move
  into a Technical area that opens on demand.
- Right now shows the running hunt with its target, place and method. A Party section shows
  the party cards, with the Pokémon in training marked.
- Recent progress offers "Since last visit" and names up to three moments from the period, each
  linked to its journal entry. The visit time stays in your browser.
- A full party sits 3 by 2 on a wide screen, an old achievement's age reads in days or as a
  date, and the goal line reads "Level X of Y" while a Pokémon trains.

## App fixes

- An adventure imported on its own after it had traded says in plain words why trading is
  off and what to do. Adventures imported earlier show the same wording.
- On phones the Live plan sits under the game screen, and arrow keys play the game only while
  the screen or gamepad has focus.
- The Journal's team filter shows hatches, Day Care growth and releases, and a failed refresh
  keeps the entries on screen. Pokédex focus survives a repaint, and each Library card links to
  its Stats page.

## For API users

- `/api/statistics` gains `hunt`, a `since` query and `recent.<window>.moments`. The live state
  gains `strategy.trainee` and the live plan `trainee_goal`. Each `/api/v1/adventures` entry
  gains `summary.collection`.

## For contributors

- The stage ladder gate scores a held excursion's frames under the pick it stands over, so the
  same play scores the same. Three CI tests no longer depend on runner speed.
- The gate baseline is rewritten once for the batch.

See the [changelog](../CHANGELOG.md#0716) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.16`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore stays at 0.14.1 and PyBoy RS at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6 and
the Library database stays at version 2, so 0.7.15 can open everything 0.7.16 writes. The first
open adds one index for the recent moments. An adventure that has not run since the upgrade
shows "No figures read yet." in the side-by-side table until its next summary.
