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

When the PC fills, the run releases spares to make room. Each stored Pokémon has
a PC value, and the cheapest go first. Its popup shows the value, the parts that
make it up and where it stands: a spare, a copy linked adventures need, or never released. The
next five to go carry a mark on their cards.

A single copy that stays covers another when it has at least its level and DVs at least as
rare. A shiny covers no plain copy, and neither does one a plan uses. Releases go in this
order:

1. Spares of no use: covered, or below level 50 and more common than 1 in 100.
2. Covered copies below level 100 that would otherwise stay.
3. Covered level 100 copies, the most common first.
4. The other spares, and then the four plain ones kept for the next trades.
5. Trained seconds and copies held for linked adventures.
6. Second copies that are hard to replace, below 5 free places: gifts, League rewards,
   Pokémon from an in-game trade or an unlinked trainer, and species that no wild Pokémon
   leads to, such as a starter's. One goes only while a level 100 copy as rare stays.
7. Copies from a friend, then a second shiny or a second perfect Pokémon, and last the
   second shinies a linked adventure would take.
8. When nothing else can go, second copies as in step 6 without such a level 100, but only
   while a better plain one stays: a rarer one, or one as rare with at least its level.

The best shiny of each species is never released. A second one goes only below 5 free
places, and only while another shiny of its species stays that has at least its level and
is at least as rare, even when it is trained or level 100. A shiny that is locked, from a
friend or in a plan always stays. Perfect Pokémon follow the same rule among themselves. The
release event names the level of the one that left and of the one that stays.

A legendary is never released automatically, Mew and Celebi included. A locked Pokémon is
never covered, nor is one that a plan, a missing Pokédex entry or a linked adventure needs.
A level 100 copy goes only when covered. After a covered copy went, the next one caught of
its species must be at least as rare, and twice as rare as the rarest one held while that
one is as rare.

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

Keep-locked Pokémon, the best or only copy of a species, the party, eggs and the
copies a running plan uses (the training project's trainee and family, breeding
parents and stock and team members, two copies per species at most) are never
released automatically. A species that linked adventures are missing keeps one copy
for each of them, and a trade's give or an offered copy keeps its plan role. Those
copies go only after every spare. **Release at next PC visit** in the popup puts a
Pokémon at the front of the queue. An only copy asks you to type its name first.
**Cancel release** drops the request. The **Release order** select doubles the
shiny part with Favor shiny, or the DV parts with Favor DVs.

A visit takes the cheapest Pokémon box by box. Values within 50 of each other
count as equal, so a visit stays in one box instead of saving the game at every
box change. When the boxes are full and every stored Pokémon is protected, the PC page and the journal
say the PC is full. They say that training makes room instead while the Pokémon in training
lets another one go once it reaches its level.

The last free place is kept, so the PC can always swap. Gifts, eggs, rewards and most hunts wait for more
room, and only a shiny met by chance or a catch that a release can follow takes it. So a better copy is still
hunted when the one it beats can go at the next visit. If no place is left, a level 100 party member waits at the
Day Care until there is room again.
