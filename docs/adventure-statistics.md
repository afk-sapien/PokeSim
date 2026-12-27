# Adventure statistics

Journal contains the event log. Stats has its own main navigation tab with
Overview, Pokémon, and Items pages. The three share one page head: the title, the
page keys beside it (under it on a phone, in the same place on every page), and a
line naming the adventure. The overview covers one adventure and reads top to bottom: Right
now, The long run, Lately, Rare finds, then More detail, one list of closed rows
that each show a headline and open to a dense table. Collection details,
activity totals, trend charts, return visits, money and time by goal, and
Marathon records live there. Journal does not load these charts. Older
`/journal/stats` links redirect to `/stats`.

## Right now

A dark block opens the page with one health line, the goal Live shows, where the
adventure is and its last achievement, with the party beside it. The health line
reads the live state only, in the Live page's words: Healthy, Waiting,
Recovering, Stuck? with the game minutes since the last progress, Paused, In your
control, or Stopped. No stall history is kept, so the line never claims a quiet
stretch. A stopped adventure shows "Not playing right now.", where it was saved
and its last achievement. While a
partner trains toward a level, the line under the goal reads "Level X of Y" from
its current level. A battle step such as "Use TACKLE" stays on Live. The last
achievement's age reads in hours up to two days, then in days, and past about 60
days as its date, so a long-stopped adventure does not count hundreds of hours.
While a goal
hunts wild Pokémon, `/api/statistics` also sends `hunt`: the target species (or
none for a shiny search that takes any species), its kind (catch, better or
shiny), the map and encounter method, the wild encounters counted while the goal
ran, how many met its target on its map, and the game time since the hunt began.
The counts come from the encounter counters, which a worker restart keeps. The
game time counts from a worker restart. `hunt` is null when no hunt runs, and
while anything else interrupts one, such as a heal, a box errand, a training walk
or a trade, up to the end of its wait at the Cable Club. It comes back with its
counts. The page hides it while the adventure is stopped.

## Party

The Party section shows who is travelling, from the same live state as Live and
with the same cards, cut down to the portrait, name, level and experience to the
next level. An Egg shows its egg cycles and about 256 steps for each. Moves,
stats and DVs stay on Live and in the PC. Only the cards the party fills are
drawn, with a count beside the heading. Each card puts the species beside the
nickname, or under it when both do not fit. A full party sits two across beside
the goal on a wide screen, two across under it on a laptop and in one column on
a tablet or phone.

## The long run

The goals that end come in the order an adventure meets them: gym badges,
Pokédex registered, then species raised to level 100. The first one still moving
gets the big number, its meter and its change over the last 7 days. Finished ones
shrink to a ticked strip with the simulated playtime they were first reached at.
When every one is finished, League wins take the big number. League wins and
simulated playtime sit beside it. Playtime and League wins use the same sources
as Live. The playtime plus sign means the app inherited a cartridge clock that
had already reached its limit. No pace or finish estimate is shown, since the
records give no rate the page could stand behind.

## Lately

Lately sets the period's notable moments beside its totals, with one switch for
the period. The details of both are under [Recent progress and
highlights](#recent-progress-and-highlights). Each total stands against the
period before it, as a change or "same", only when the record covers the whole
period before. A period with no moments says so in one line above the totals.

## Rare finds

Shinies, perfect stats and the strongest Pokémon sit side by side with one shape:
two or three figures, up to three rows, then a footer. Held means in the party or
a PC box now. Perfect rows list the perfect Pokémon held, and Strongest lists the
top three by Battle Power with the count at level 100.

## Overview and shared totals

The More detail rows show Pokémon held, catches tracked, perfect finds, and shiny
acquisitions. Pokémon held includes the party and every PC box, and leaves out one
at the Day Care, here and in the history. Activity details
show areas explored, current money, battles entered, and steps from the same
completed-step tracker used for return visits.

## Milestone times

Seven records cover the first badge, all eight badges, first Champion victory,
151 registered, first level 100, first shiny acquired, and first perfect acquired.
New achievements are confirmed across consecutive valid observations. Their
records preserve the app's simulated playtime and date. A lower-bound play clock
retains its plus sign. A shiny sighting alone does not award an acquisition.

The records are stored separately from journal entries and emulator checkpoints.
Journal pruning, restart, and save rewind do not erase an achievement or award
it twice. Explicitly restarting from power-on starts a new milestone timeline.

On upgrade, existing progress supplies the earliest recorded date. If its
matching retained journal entry has an uncapped cartridge clock, that time is
preserved and labeled Recorded cartridge time. Other achievements say First
recorded and Time unknown. An achievement already present in the initial collection also has
unknown timing. Existing records are never assigned the current playtime as an
invented acquisition time.

## Recent progress and highlights

The 24-hour, 7-day and 30-day choices use real-world time windows. They show
tracked catches, League wins, shinies acquired, and net changes in registered and
level-100 species. Each window but Since last visit also sends `previous`, the
same totals for the window before it, when the records cover all of that window.
Up to five moments are named for the period. Queries
use the original database records rather than the bounded chart response. A
period starting before tracking began is labeled partial, with the available
starting dates. Negative collection changes remain visible after a new run.

A third choice, Since last visit, appears once the browser has shown this
adventure's Stats before. The browser keeps the time of that visit for each
adventure and sends it only as the `since` query parameter, in seconds. The
answer's `recent.last` window then counts from that moment, like the other two.
The server never stores it. Each view the server answers moves the kept time on
to now.

Catches include verified custom gifts, as in the overview. Gift imports use their
original journal dates, not import dates. Gifts with missing dates are excluded
from period totals and explicitly mark the history as incomplete.

The recent moments under each period leave out League reward gifts, which come
with every win, so a catch or an evolution is not pushed off by them. The Journal
keeps every gift. Gold, Silver and Crystal title every custom gift alike, so their
one mythical gift is left out of the moments too.

Rare finds lists the three strongest currently held Pokémon by Battle Power, with
the count held at level 100, and the perfect Pokémon held. Its links open the PC
sorted by the relevant rating. Ties follow current party and PC order. Unknown
ratings are excluded.

## Collection activity

The overview and collection details show catches tracked, individual perfect
finds, wild shinies seen, shiny catches plus custom gifts, and shiny and perfect
Pokémon currently held.
These are individual totals, separate from the Pokédex's species coverage out of
151. Partial catch history is labeled as tracked since collection began, and
perfect finds retain the plus sign for a verified minimum. Unavailable tracking
is shown explicitly. The API exposes these records under `collection_records`.
With **Fair wild DVs** off, Red, Blue and Yellow show a note that wild grass and cave
encounters cannot be shiny or perfect there. Fishing, gifts and trades can.

## Collection strength

All current party members and all PC boxes contribute once to total collection
power. Strongest-six power sums the six highest individual power scores, regardless of
their current box or party slot. Average power distinguishes
individual improvement from simply collecting more Pokémon.

Two Battle Power gauges follow how strong the collection is in battle: best 30
sums the 30 highest Battle Power ratings held, and strongest six sums the top six.
Battle Power is the moves-aware rating in [Pokémon stats](pokemon-stats.md), and a
Pokémon with no rating is left out of both. So is one at the Day Care. The chart list offers strongest six by
Battle Power in place of the stat-only strongest six, which stays in the API.
Both gauges start on the first sample after this release. Earlier
samples are not filled in, and the chart says on which day the line starts.

The power charts named Stat Power show the stat-based score also available in PC.
Their history is not reinterpreted as Battle Power.
It uses permanent species, level, DVs, and stat experience rather than temporary
battle boosts or current HP. Missing individual data stays unknown.

### Against each type

Each history sample also keeps one Battle Power per opponent type, the most any
one Pokémon held has against that type. Against each type lists them from the
Pokémon held now: who answers each type best, with that Battle Power, and the most
of a target's HP that Pokémon takes in a turn, where 99.6% is a one-hit knockout.
On equal power the one with the better hit answers the type.
Its tooltip counts how many Pokémon held reach that cap. The best hit counts each
move's accuracy, so a hit under the cap can still knock out. The three types with the
lowest power are named as the weakest, in the row heading and under Strongest. On
equal power the lower best hit is weaker. When types still tie across third place,
none of the tied types is named, so fewer than three may be. With none named, the
row heading and Strongest name no weakest type.
Only known moves count. Red, Blue and Yellow rate 15 types. Gold, Silver and
Crystal add Dark and Steel.

### History chart

One chart shows one record at a time. It opens on best 30 Battle Power once that
line's samples span 7 days, else on total collection Stat Power, then on the
Pokédex. Until a reader picks a series, the chart moves to Battle Power by itself
when the line reaches 7 days. A series picked from the list is kept in the browser
for the next visit. The chart
shows the last 30 days by default, with 7 days and the whole record beside it, and
names the change over that period: "+N (+X%) in 30 days". When the record or the
series begins inside the period, the change counts from that day instead.

Average DV score is the mean of the held Pokémon's DV percentages, including the
derived HP DV. Three-star or better counts held Pokémon with at least 60 of 75
DV points. These describe the current collection, so catches, releases, trades,
and training can move the numbers in either direction. Average level and the
number held provide context for those changes.

## Activity

- Pokémon caught comes from verified capture receipts, including duplicate
  species, committed League reward gifts, and the custom Mew gift. Trades do not
  count as catches. Existing receipts and saved custom reward journal entries
  seed the total once. Other missing history is not estimated.
- Marathons completed counts finished races in the durable journal, including
  existing races. Abandoned races are excluded.
- Steps walked counts every step the cartridge takes in Gold, Silver, and Crystal.
  Red, Blue, and Yellow have no steps chart. Their recorded step counter only samples
  adjacent movement on the same map and can miss movement between observations.
- Battles entered counts observed transitions into wild or trainer battles.
- Observed damage dealt records reductions in the same opponent's HP.
  Observed damage taken records reductions in the same party members' HP during
  battle. Healing and identity changes do not count. These are sampled HP-loss
  totals, including recoil and status effects, not exact attribution to attacks.
  Fast changes or damage on an unobserved battle exit can be missed.
- Recorded game hours count valid observed emulator frames at 60 frames per
  second. Pauses, offline time, and gaps are excluded. They do not inherit the
  cartridge clock's hour limit. They are saved and sent by the statistics API, and
  the page draws no chart of them.

New activity totals start when tracking starts. They are accumulated outside
emulator checkpoints. Restoring a checkpoint resets the observation baseline,
without resetting totals or counting the jump itself. Further play after a
rewind counts as additional activity. Capture receipts retain their own replay
protection. Starting a fresh run in the same adventure keeps journal activity
and starts new collection measurements.

## Persistence and long histories

Counters flush every 30 wall-clock seconds and with normal saves. An abrupt
process or machine failure can lose the unflushed activity since the last
write. A normal shutdown flushes it. SQLite transactions keep a history point
and its saved counters together. Counters are not limited to 32-bit values.

Collection measurements require two matching observations and refresh roughly
every 30 seconds. History keeps hourly endpoints for 30 days, then daily
endpoints indefinitely. The initial baseline is retained for comparisons.
These are trend samples, not every temporary peak. Collection charts use labeled
scales around the measured range so small improvements are visible. DV changes
are shown in percentage points. Missing measurements leave gaps in the lines. The API returns at most
600 points per chart history so a very old adventure does not overload the
browser. Existing journal milestone history is also bounded when served.

New measurements are not projected backward onto earlier journal entries.

## Return visits and gifts

Legendary returns share the return-visit and gift card grid. The legendary card
shows completed-step progress toward the next return and the encounters ready
to revisit. This uses the cartridge step counter rather
than the older sampled steps chart. See [Legendary returns](legendary-returns.md)
for the milestone rules and settings.

## Marathon records

The Kanto Marathon panel shows the personal best, current attempt and checkpoint
progress, and last result. Times use simulated game time, including battles and
healing. Pauses and offline time add nothing. Only a completed race can set a
record. Existing saved records appear automatically.

These records follow the adventure's policy checkpoint, so restoring an older
checkpoint also restores its race records. The lifetime finishes chart above
uses durable journal entries. See [Kanto Marathon](marathon.md) for the course
and timing rules.

## Pokémon and item records

The Pokémon page lists all 151 species with wild encounters, trainer opponents
faced, defeated opponents, catches, custom gifts, traded in, traded out, and
currently held partners.
Held includes the party and every PC box. Wild encounters include unsuccessful
captures and fleeing. Trainer counts are per opposing Pokémon sent into battle,
not per trainer. Defeats include wild and trainer opponents, with a transformed
Ditto credited to its original species. The tutorial and link battles are excluded.

Trade totals count completed cable and NPC exchanges. Traded out uses the sent
species, and traded in uses the received species after any trade evolution.
Verified released cable records are backfilled once from the adventure database.
The verified result supplies the received species, never the pre-evolution offer.
Pending, failed, and canceled exchanges do not count. NPC trades count from this
update, including repeat visits. Older trades without sufficient species evidence
remain excluded and are noted on the page. Receipts and both totals commit together,
so retries, restarts, and journal pruning cannot duplicate or erase a counted trade.

The Items page lists usable cartridge items, key items, TMs, and HMs. Purchased
counts quantities bought at marts, vending machines, and the custom Champion counter. Used counts consumption,
including unsuccessful ball throws, Safari Balls, healing items, evolution stones,
and TMs. Canceled and ineffective uses, sales, gifts to NPCs, discards, and PC
transfers do not count as use. Reusable key items and HMs show Not counted for use.
In bag now is a current quantity, excluding the item PC.

Both tables support name or number search, numeric sorting in either direction,
and an activity filter. The selected view survives a refresh. Tables scroll
horizontally on phones while keeping the Pokémon or item name visible.

Verified English Red, Blue and Yellow action hooks record these counters independently
of sampled snapshots. Counts and duplicate-detection receipts commit together.
They survive journal pruning, process restarts, and save rewinds. Replaying an
identical action state does not count again. These are cumulative records for the
adventure, including actions recorded before starting a fresh run in that adventure.

Existing capture receipts populate catches and custom gifts once. Custom gifts
mean PokeSim League and Mew rewards, not every vanilla gift or trade. Current
ownership does not manufacture capture or encounter history. Other counters
start when this tracking version first runs, with the date shown on each page.
Unavailable tracking is distinguished from a recorded zero. Unsupported cartridges
do not install these hooks. The read-only `/api/statistics/activity` endpoint serves
bounded species and item summaries without scanning action receipts on each refresh.

Stats → Items also shows the Champion shop walking offers (Gold, Silver and Crystal show them
with **Extra store items** on, and name the Goldenrod counters). Each million steps
earns one Master Ball purchase and one five-candy bundle purchase. These are
paid offers, with separate countdowns that restart on purchase and no backlog.
