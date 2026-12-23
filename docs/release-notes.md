# PokeSim 0.7.16 release

This release lights the dark caves of Gold, Silver and Crystal after the Champion, stops PC
churn around water HM users, ends a ball goal that breeding money cut short, and rebuilds the
Stats overview to read top to bottom. There is no schema version change.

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
- In Red, Blue and Yellow, a ready in-game trade with no copy to give draws a catch for a
  partner, and the walk between expeditions shows a goal with the steps left.
- In Gold, Silver and Crystal, locking a Pokémon while the person asking for it still talks
  backs out of the in-game trade.

## Statistics and Library

- The Stats overview reads top to bottom. Right now sets the current goal, with a health line,
  beside the party of six, and shows a running hunt with its target, place and method. The long
  run gives the goal still moving the big number, with finished goals in a ticked strip. Rare
  finds sets shinies, perfect stats and the strongest Pokémon side by side, and the rest sits in
  one closed list whose rows each show a headline.
- Lately sets moments beside totals for 24 hours, 7 days, 30 days or since your last visit, each
  total against the period before when the record covers it. The visit time stays in your
  browser.
- Each Library card shows its picture, its name on one line, and a strip with Hours, CPU and
  Memory, the last two with a meter. Click anywhere on a card to open the adventure. Start or
  Stop, Download save, Archive and Settings are icon keys in the same place on every card.
- Download save works on a stopped adventure too.
- The Library has two views, Adventures and Archived. Delete an adventure from the Archived
  view, where each card shows Restore and Delete.
- The history chart opens on Battle Power once it has 7 days of samples, and a new row names your
  best answer to each opponent type.
- The training mark, the level meter and the hunt show what the bot chose, and go away while a
  heal, a PC errand or a trade interrupts it.
- An old achievement's age reads in days or as a date, and the goal line reads "Level X of Y"
  while a Pokémon trains.
- Overview, Pokémon and Items share one page head, so the page keys stay put when you switch
  pages. A quiet Lately period takes one line instead of half the panel.

## App fixes

- On Windows, trades between adventures finish again. After two failed cable sessions in a row,
  automatic trading keeps that pair apart for 30 minutes, doubling up to a day.
- A restore made while a deletion is waiting keeps the save and the adventure.
- First setup and updates retry a dropped connection or a server error.
- An alert hand-off that hangs no longer blocks the alerts after it.
- An adventure imported on its own after it had traded says in plain words why trading is
  off and what to do. Adventures imported earlier show the same wording.
- On phones the Live plan sits under the game screen, and arrow keys play the game only while
  the screen or gamepad has focus.
- The Journal's team filter shows hatches, Day Care growth and releases, and a failed refresh
  keeps the entries on screen. Pokédex focus survives a repaint.

## For API users

- `/api/statistics` gains `hunt`, a `since` query, `recent.month`, and `recent.<window>.moments`
  and `.previous`. The live state
  gains `strategy.trainee` and the live plan `trainee_goal`. Each `/api/v1/adventures` entry
  gains `summary.collection`.
- Deleting an adventure that is not archived is refused with 409.

## For hosts

- `tools/push_static.sh` puts a change of only pages on a hosted app in seconds, with no restart.
  See [operations](operations.md).

## For contributors

- The stage ladder gate scores a held excursion's frames under the pick it stands over, so the
  same play scores the same.
- CI runs only the checks a change of only pages can fail.

See the [changelog](../CHANGELOG.md#0716) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.16`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore moves to 0.14.2 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6 and
the Library database stays at version 2, so 0.7.15 can open everything 0.7.16 writes. The first
open adds one index for the recent moments.
