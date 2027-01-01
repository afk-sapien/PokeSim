# Trading

Use this guide for the Trading page, locks, and automatic trades between the
adventures in one PokeSim library.

## Trading page

Everything about trading lives on each adventure's Trading page at
`/games/{id}/trading`. Trading is one of two things: automatic trades,
which start on their own, and trades you build by hand between your own
adventures. The page has the switch on top and tabs under it, with an
**Offers** tab for [trade offers](#trade-offers):

1. The **Auto trading** switch. Its lamp shows the state, and hovering the lamp
   gives the reason when trades are not completing.
2. **Make a trade**, the default tab. **Current exchange** comes first, for
   trades that are waiting or running, and is hidden when there is none. Under
   it you build a trade by hand: another adventure, the Pokémon you send and the
   Pokémon you get.
3. **History** shows hand-picked and automatic trades together, newest first.
   Its tab label counts them, for example "History (2)".

The tab is kept in the address as `#make`, `#history` or `#offers`, so links and reloads
keep it. `&mon=` with a trade key always opens Make a trade with that Pokémon
chosen to send, as the PC's **Trade** link does. Older `?tab=history` links
open History, and other older `?tab=` links open Make a trade. A trade completed
notification opens History, and so does a partner's name on a finished trade.

The library has no trading page. It has Library, Notifications and Settings, and
the old `/trading` and `/trade` addresses redirect to the library.

A game run on its own, outside the library, cannot trade, and its `/trading`
address opens its PC. Automatic trading between separate installations was
removed. Past trades stay in each game's journal and counts. To trade again,
[import the games into one library](self-hosting.md).

## Locks

Every Pokémon can be traded automatically unless it is locked. Lock one on the PC
page: press the Pokémon, then press **Locked: never traded** in its popup. The
same key unlocks it. A locked Pokémon has a lock icon on its card in the PC grid
and the party. A view link shows the lock but cannot change it.

A locked Pokémon is never traded automatically, and automatic PC release never
releases it. You can still pick it by hand in Make a trade. A lock also protects a
Pokémon in the party from the in-game trader. A perfect DV Pokémon is never traded
automatically, and the popup shows No auto trades instead of a lock key. An unlocked
shiny shows **Best one stays**: it may be traded only while a better shiny of its species stays.
A second shiny or perfect one may still be [released](pc-storage.md#release-order).

Locks use the stored trade setting, so locks and Never trade choices from earlier
releases carry over unchanged. The stored values are `auto`, `offered` and
`locked`. An older Prefer to trade choice still ranks that Pokémon first in
automatic trading, and the PC shows it as unlocked.

Locks persist across box moves, renaming, evolution, ordinary restores, and
server restarts. Starting a new adventure clears them. The emulator saves a change
between input actions and discards pending inputs before resuming. Release
confirmations and trade checkpoint staging recheck the lock, so a Pokémon locked
after it was selected is not released or traded.

## Automatic trading

The status box at the top of the Trading page has a switch that turns automatic
trading on or off for this adventure.
Switching it off stops only automatic trades. Other adventures still collect for
it, and trades you pick by hand still reach it. The switch shows Off for an
adventure with automatic trading switched off.

Automatic trades start by themselves, with no approval step. There is no wish list.
One saved by an earlier 0.5.0 build is ignored and left in storage.

Automatic trading also follows fixed rules that no setting changes:

1. A shiny Pokémon goes only while another shiny of its species stays that has at least its
   level, is at least as rare and is not locked. It goes only to a game that has no shiny of the
   species or only more common ones, counting the Day Care, or to one that gains a new Pokédex
   entry from it. This is checked again just before the trade is final.
   **Trade extra shinies** in the status box keeps this adventure's shinies home. It can still
   receive one. Switching it or Auto trading off also stops a trade that is still under way.
2. The last copy of a species stays home, unless the trade evolves it or registers
   a new Pokédex entry for the other adventure.
3. Active party members and Pokémon in a project stay home.
4. A Pokémon in a hand-picked trade is left for that trade.
5. A game keeps the 10 Pokémon it received last. It does not trade them on, and
   releases one only when its boxes are full and nothing else may go.
6. A Pokémon never goes back to a game it left, unless it brings a new Pokédex entry.

A trade that helps at least one of the two games comes first. One that brings no new
Pokédex entry waits until the two games have not traded with each other for 30 minutes.
When no trade helps and they have not traded with each other for an hour, they swap two
spare Pokémon as friends. After any trade a game plays on for at least 15 minutes before
either of these, whoever it is with. While its boxes have room for the next catches, a game
holds up to four plain spares for its next trades, the species hardest to get again first.
A Gold, Silver or Crystal game with no other spare may give a trained one below level
100, when a copy with at least its level and DVs at least as rare stays. A copy covered that way
which is level 100, or 1 in 100 or rarer, is also offered to a game that would keep it as better
than what it holds. Making room does not wait for such a trade.

For a trade with Red, Blue or Yellow, team members the older games do not know wait in the
PC and come back afterwards. One free place is enough: boxed Pokémon the older games know
change places with them for the trip.

Trades you pick by hand ignore locks and these rules. Only the limits in
[Make a trade](#make-a-trade) apply to them.

The library also tells each Gold, Silver or Crystal adventure which of its missing species
another linked game currently offers, and how many games are linked. With **Extra store items**
on, an adventure waits for such a trade instead of buying an evolution item for that species,
and buys a trade evolution item only while a peer is linked.

## Make a trade

Make a trade runs one exchange you choose:

1. Choose the adventure to trade with from **Trade with**. One that cannot trade
   says why: view only, stopped, archived or busy finishing another trade.
2. Press **You send** and pick one of this adventure's Pokémon, from the party or
   the PC. The picker opens over the page with search, filters and sorting.
   Escape or the close button shuts it.
3. Press **You get** and pick the Pokémon you want back. Pokémon the cable cannot
   take are greyed out with the reason, and so is the whole list when the Pokémon
   you send cannot go to that adventure.
4. Press **Trade**. It is enabled once both slots are filled.

Press a chosen Pokémon to see its details, or **Change** to pick another one.

The trade is queued at once and the page scrolls to it under Current exchange,
where it stays until it finishes, then moves to History. Locks, party
protection, the last-copy rule and automatic ranking do not apply. The trade is
yours to make.

Only limits the cable itself cannot get past stop a pair, and the page says why:

1. Eggs, and a Pokémon that shares its trainer and stats with another one so it
   cannot be picked out safely.
2. In Gold, Silver and Crystal, the only party member that can still battle.
3. Through the Time Capsule, a Gen II adventure that has not unlocked it yet, and
   Pokémon past number 151, Pokémon with Gen II moves or Pokémon holding Mail.
4. Adventures that are stopped, archived, busy finishing another trade, under
   your control, or busy with an event such as the Battle Tower.

Each adventure walks to a Pokémon Center, uses the PC if the chosen Pokémon is
boxed (sending any party member to the PC if the party is full), and meets the
other at the Cable Club. The trade then goes through the same checked cable
exchange as automatic trades. A trade you choose goes before any automatic one.
An automatic trade that is still travelling is set aside for it, and chosen
trades wait in line, oldest first, while the Cable Club is busy. Once both saves
are being committed the trade always finishes.

View links, `VIEWER_ONLY` instances and adventures whose settings make them view
only cannot build a trade, and the server refuses it.

## Removed in 0.5.0

Trade offers and manual Cable Club sessions, where you held both controllers, are
switched off in 0.5.0 to keep trading simple. Their tabs, pages and API routes are
gone. Offers and sessions saved by an earlier build stay in the Library database
but are ignored: they do not hold back automatic trades and are never answered or
resumed. A session that was running when an earlier build stopped is still rolled
back to both Pokémon Center saves at startup.

The **Ask me first** switch and its Accept and Dismiss suggestions, from 0.5.0
release candidates, are gone too, and automatic trades start on their own as
before. The `/api/v1/interactions/trade-requests` routes return 404. A stored
Ask me first setting and any waiting suggestions are ignored.

## Trade offers

With accounts, you can offer a trade to an adventure someone else owns. Their adventure
must be shared with you, and its owner must switch on **Open to offers** on its Trading
page. Make a trade then lists it with the owner's name, and the button reads **Send
offer**. You can leave the Pokémon you get empty, so whoever answers picks one.

The **Offers** tab lists offers for this adventure and offers it sent. Its owner, or
anyone who can manage it, answers an offer, and the sender can cancel it until then.
Accepting checks both Pokémon again. If one evolved, changed level or left the collection
since the offer, the person accepting sees what changed and confirms a second time. An accepted offer queues as a normal
trade. Unanswered offers expire after 24 hours.

Limits keep offers from piling up:

1. You can have 20 offers open and send 50 a day.
2. An owner can have 20 unanswered offers across their adventures.
3. A Pokémon an adventure cannot trade away, or one in a game that cannot report its
   collection, is in the League or is sealed, can be offered only by its owner.

The owner's two switches, **Open to offers** and **Auto trading with other people**,
sit under the Auto trading switch. Other people see neither.

## Trading API

The trade builder is under `/api/v1/interactions/trade-builder`:

- `GET /pokemon?adventure_id=` lists every Pokémon an adventure could trade by
  hand, with the hard limits marked.
- `GET /targets?from_id=` and `GET /limits?from_id=&from_key=&to_id=` feed the
  Make a trade section. Targets mark a view-only adventure unavailable with its reason.
  Limits include the other side's Pokémon and `starts_now`.
- `POST` queues a trade from `from_id`, `from_key`, `to_id`, `to_key` and an
  optional `request_id`, and returns its place in the queue. Sending the same
  `request_id` again returns the trade it already queued.

`GET /games/{id}/api/interactions` lists waiting trades under `queued`, beside
`active` and `history`. The older `/api/v1/interactions/manual-trades` admin API
is gone.

Offers are under `/api/v1/interactions/trade-offers`. `GET` lists an adventure's
incoming and outgoing offers, `targets`, `limits` and `pokemon` work as in the
trade builder, and `POST` sends one. `POST /{oid}/accept`, `/decline` and `/cancel`
answer it, and an accept sends `to_key` when the owner picks the Pokémon. An accept answers 409 with `changed` when a Pokémon changed, and the
owner sends it again with `confirm`.

`GET /api/v1/interactions/auto-settings?adventure_id=` reads the switches and
`can_change`, and the owner's `PUT` with `enabled`, `open_to_offers` or
`across_owners` saves them. A game's own `POST /api/trading/preferences` sets one Pokémon with
`key` and `state`: `keep` locks it and `auto` unlocks it. `first` (Prefer to
trade) is still accepted.

Locks are saved per game in SQLite, separately from cartridge checkpoints.
Neither generation stores a unique ID for each Pokémon, so a partner is known by
its trainer ID, its DVs and its evolution family. The family is every species
linked by evolution in Red, Blue, Yellow, Gold, Silver or Crystal, named by its
lowest Pokédex number. That keeps a partner's key through box moves, renaming,
training, evolution and the Time Capsule: Pichu, Pikachu and Raichu share one
family, and Tyrogue shares one with Hitmonlee, Hitmonchan and Hitmontop because
it can become any of them. Two different species that share a trainer and DVs,
which emulator reloads and Day Care breeding both produce, have different keys
and trade normally. Copies of one family with the same trainer and DVs are told
apart by nickname. Copies that share the nickname too but differ in level,
experience, moves or other stats get a key each that adds 8 hex digits of a
SHA-256 over those stats. A boxed copy keeps its stats, and once a picked copy
is in the party the trade follows its party slot, so the key still finds it as
it is played. Their settings are shared by nickname, so a lock or unlock applies
to every copy with that nickname. Only copies whose stats are the same as well
stay impossible to tell apart. Their settings are suspended, their controls are
disabled and the reason reads "Another Rattata from the same trainer has the
same DVs and no nickname, so this one can't be picked out safely". Older
snapshots without identity data retain read-only automatic offers.

Releases before 0.5.0 keyed partners by trainer ID and DVs alone. The first
time an adventure reads its whole collection, a setting saved under an old key
moves to the new key when exactly one held Pokémon has that trainer and those
DVs. When several species share them, the setting stays under the old key and
applies to none of them, so set it again on the one you meant. Trades
in progress and League rotation counts saved with an old key still find their
Pokémon by the same rule: exactly one match, or the trade stops.

A lock set during an automatic exchange calls it off until its last step. From
then on, and in a trade a person set up, the setting cannot be changed before the
exchange ends. A completed exchange leaves the setting of the Pokémon that left in
the sender's store.
A deliberate new-adventure restart clears all locks.

When disconnected, the PC disables the lock key, shows a reconnecting message,
and preserves saved choices. `VIEWER_ONLY` blocks preference writes on the server.

Automatic trades preserve the last held Articuno, Zapdos, Moltres, Mewtwo, or
Mew in each adventure, even when another adventure needs its Pokédex entry.
An older Prefer to trade choice on a boxed partner can override this protection.
Party, shiny, perfect DV, and lock protections still apply.
