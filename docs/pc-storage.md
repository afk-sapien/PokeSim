# PC storage

The PC has two views. Boxes preserves physical slot order and displays only the
selected party or box. All Pokémon hides the box picker and shows a sortable list
of the entire collection without pagination. Every matching partner is on the page,
including the party. All Pokémon defaults to Power, highest first. Explicit sort
choices in bookmarked links are preserved. Each view remembers its search while
switching. Sorting never writes to game storage.

For Power, DVs, training, and victory counts, see [Pokémon stats and Power](pokemon-stats.md).
A locked partner has a lock icon on its card. Press a Pokémon and press
**Locked: never traded** in its popup to lock or unlock it. Perfect
Pokémon show No auto trades instead. The popup's **Trade** link opens the Trading page
with that Pokémon chosen. See [Locks](trading.md#locks).

## Release order

Every adventure keeps 5 to 10 places in its PC free. With fewer than 5, it visits a PC and
releases Pokémon until 10 are free again.

One Pokémon of each species always stays: its best shiny, or without a shiny the best plain
one. Above level 50 the higher level is better, so what is on its way to level 100 gets there.
Otherwise the one with the rarer DVs is. That one also trains toward level 100, the nearest to
it first. Unown counts as one species. One Pokémon with perfect DVs stays beside it, and so does the
one Pokémon with the most Elite Four wins in the adventure. The others go in this order, the most common DVs first in each step:

1. Ordinary second copies, box by box, so the free places come together and not every catch needs
   a box change.
2. Second shinies, last of them the ones a linked adventure would take.
3. Second perfect ones.
4. Second legendaries.
5. Copies kept for a linked adventure or a missing Pokédex entry.
6. Other Unown letters.
7. A plain level 100 whose shiny is still below level 100.
8. The one with perfect DVs and the one with the most Elite Four wins, only when nothing else is
   left to go.

A copy only a linked adventure or an evolution needs is caught while one is short. One that would just
take the place of a copy held already is left alone.

The release event names the level of the one that left and of the one that stays.

The popup says how rare a Pokémon's DVs are and where it stands, such as "Stays: level 100",
"Stays: best shiny" or "Goes when room is needed". The next five to go carry their number in line.

Keep-locked Pokémon, the party, eggs and the copies a running plan uses are never
released automatically. **Release at next PC visit** in the popup puts a
Pokémon at the front of the queue. An only copy asks you to type its name first.
**Cancel release** drops the request.

Nothing waits for room as long as something in the PC can go. Only when one place is left and every
stored Pokémon is protected do gifts, eggs, rewards and hunts wait. A missing Pokédex entry or a shiny
still takes that last place. When no place is left at all, the PC page and the journal say the PC is full.
