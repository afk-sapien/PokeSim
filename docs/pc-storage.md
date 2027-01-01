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

Every adventure keeps 10 places in its PC free. With fewer, the next PC visit releases
Pokémon until 10 are free again. A Pokémon's popup shows its PC value, the parts that make
it up and where it stands: a spare, a copy kept for something, or never released. The next
five to go carry a mark on their cards.

One Pokémon of each species always stays: its best shiny, or without a shiny the best plain
one. A level 100 one is better than any below, and otherwise the one with the rarer DVs is.
That one also trains toward level 100. Unown counts as one species. The others go in this
order, the most common DVs first in each step:

1. Ordinary second copies.
2. Second shinies, last of them the ones a linked adventure would take.
3. Second legendaries.
4. Copies kept for a linked adventure or a missing Pokédex entry.
5. Other Unown letters.
6. A plain level 100 whose shiny is still below level 100.

The release event names the level of the one that left and of the one that stays.

| Part | Adds |
| --- | --- |
| Shiny | 300 |
| Perfect DVs | 250 |
| Legendary or one-time event Pokémon | 200 |
| Rare DVs for its species | 120 |
| Level and stat experience | up to 100 each |
| Ordinary gift or fossil | 80 |
| DVs | up to 60 |
| Traded in from an unlinked trainer | 60 |
| Linked adventures missing the species | up to 100 |

Keep-locked Pokémon, the party, eggs and the copies a running plan uses are never
released automatically. **Release at next PC visit** in the popup puts a
Pokémon at the front of the queue. An only copy asks you to type its name first.
**Cancel release** drops the request. The **Release order** select doubles the
shiny part with Favor shiny, or the DV parts with Favor DVs.

Nothing waits for room as long as something in the PC can go. Only when one place is left and every
stored Pokémon is protected do gifts, eggs, rewards and hunts wait. A missing Pokédex entry or a shiny
still takes that last place. When no place is left at all, the PC page and the journal say the PC is full.
