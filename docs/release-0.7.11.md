# PokeSim 0.7.11 release

This release plays deep postgame saves faster with the same decisions, most of all in Gold,
Silver and Crystal. In our tests, this release's speed changes cut a deep Crystal save's CPU
per game hour by 64%. Gold, Silver and Crystal also keep Ultra Balls for a due Lugia or Ho-Oh
trip, and keep looking for a roaming beast that comes back. There is no database change.

## Fixes

- A due Lugia or Ho-Oh trip in Gold, Silver or Crystal keeps its Ultra Balls. A Silver hunt
  threw all 20 Ultra Balls while 40 Poké Balls stayed in the pack, and its Lugia trip came 30
  minutes later. While a trip that would add a new Pokédex entry is due, ordinary catches
  leave up to ten Ultra Balls, and a trip short of balls starts with its own walk to the shop.
- A Gold, Silver or Crystal roaming beast that comes back is looked for again. The search
  could pass over a returning beast for about 2.5 game hours. Its clock now runs only while a
  wanted beast roams.
- In Gold, Silver and Crystal, a battle catches a copy another adventure in the library asks
  for when it wants just one. It used to flee every such copy.
- Red, Blue and Yellow no longer give up for good on a species after 3 hunts that found no
  copy to keep, so the species is hunted again once the PC has room.

## Speed

Rating the PC with one more copy now rates again only the part of the PC that copy changes.
A Gold, Silver or Crystal hunt scan works out what the PC would keep once for all its
species. The Gold, Silver and Crystal clock wait reads each encounter time and species once.
These numbers measure the three speed changes together, without the rest of the release. One
game hour of play, 3 runs each, used this much CPU on average:

| Deep postgame save | Before | After | Change |
|---|---|---|---|
| Crystal | 112.3 s | 40.4 s | 64.0% less |
| Gold | 81.0 s | 41.4 s | 48.9% less |
| Silver | 66.3 s | 60.2 s | 9.3% less |
| Red | 37.1 s | 34.4 s | 7.5% less |

These are four saves, each far past the Champion, and other saves will gain a different
amount. Over one game hour on each save, the faster PC ratings and hunt checks were compared
with the full ones, with 0 differences.

## Gameplay

- A Gold, Silver or Crystal hunt for better DVs is priced by the chance that the battle's own
  catch rule keeps a copy it meets, and opens only when a perfect copy would be kept.
- A Red, Blue or Yellow DV hunt for a species the adventure does not hold is priced by the
  chance a copy passes the PC's release bar.

## For hosts and contributors

- A save no longer stores three fields this release stops using. 0.7.10 loads such a save
  with those fields empty.

See the [changelog](../CHANGELOG.md#0711) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.11`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore stays at 0.13.1 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6,
and the Library database stays at version 2, so 0.7.10 can open everything 0.7.11 writes.
