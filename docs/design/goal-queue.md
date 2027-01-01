# Request queue

Status: built. A person asks the bot to hunt, train or evolve a chosen Pokémon, and each adventure keeps these requests in one ordered queue. The queue took the place of the pin of [Typed goals](typed-goals.md) section 5.

| Part | Where |
| --- | --- |
| The record and its edits, pure functions | `planning/queue.py` |
| The queue of a live game: what runs, what it spent, what is saved | `runtime/requests.py` |
| What a request means in Red, Blue and Yellow | `policies/requests.py` |
| What a request means in Gold, Silver and Crystal | `gen2/requests.py` |
| The API | `web/queue_routes.py` |
| Edits and outcomes in the trace, and the replay script | `runtime/trace.py` |

## 1. What can be asked

1. **Hunt** a species, from the Pokédex popup. It succeeds with any catch, with a shiny, or with a copy of at least 2, 3 or 4 stars. One star is any catch, so it is not offered. The place is the best one unless the person picks another. Game hours from 1 to 999 and a number of encounters are its limits, and each may be left empty for none. A shiny starts with no limit and the others with 2 hours. A hunt with no hours limit shows the time it used and no meter.
2. **Train** one Pokémon, from the PC popup, to a level in steps of 10. With "Don't evolve" the bot presses B at its evolution, in every battle as long as the request is in the queue.
3. **Evolve** one Pokémon with a stone, from the PC popup. Evolutions that need a trade are named with a pointer to Trading.

4. **Run the marathon**, from the Queue page, one at a time. It runs to its end, does not wait for the interval between the bot's own marathons, and nothing cuts into it. One that is called off waits with the reason and is tried again.

Training and evolving run for 72 game hours at most and show no limit field.

A species met only as a gift, a fixed encounter, a swarm, a roamer or in the Bug Contest has no wild place, so it cannot be hunted. Soft resets for legendary Pokémon are left out on purpose. A hunt's target names its `method`, always `wild` today, so that breeding can become another one.

## 2. Which request runs

At each draw the policy walks the queue in order and takes up the first request it can run. One that cannot run says why in plain words, and the next one is tried. The running request ranks in the arbiter's own lane: after upkeep, before every goal of the bot's own. Forced moves, a story step under way and a trade come first as always. The bot's own project is set aside and goes on later.

Requests run after the Champion. Before that they can be added and wait. Gold, Silver and Crystal ask their goal ladder only after Red, so between the Champion and Red a request is offered on its own before the next Kanto step.

A request that gets stuck waits with the reason and is tried again after the usual stand-down. It never ends by that, and a stall reload does not touch the queue.

## 3. How a request ends

By its goal, by a limit or by a person. The host charges it the play clock's frames while it runs, its detours included, and nothing while it waits. A limit reached in a battle ends it after the battle. A gap of over a minute between two decisions was a person's or a trade's and is not charged.

A limit does not end a shiny hunt, it ends its turn. The hunt goes behind the other requests with everything it counted, and its limits count anew from there. It rests until another request ran. When none can, the bot does one job of its own first, for 2 game hours at most. A person who moves it ends the rest. The Skip key of the running request does the same to any request: it goes behind the others, keeps what it counted and rests.

The last ten that ended stay under Recently ended. Those that stopped early have Add again. A finished or limited request writes a journal entry.

## 4. What it protects

A Pokémon in a request is not released, traded away, bred or left at the Day Care, and Trading refuses it. The Pokémon a hunt caught is set to Never trade, the setting a person can see and change on the PC page. Two Pokémon the game cannot tell apart cannot be asked for.

An older release request for a queued Pokémon is dropped, and one set for release cannot be asked for until that is cancelled. The bot's own training, evolution or Day Care errand on a queued Pokémon ends, also while the request waits, so it never changes the Pokémon first.

## 5. What the pages ask the policy

`Policy.request_options` answers what can be asked of a species or a held Pokémon, why something cannot be, and the mean number of frames it takes. It draws no random number and changes nothing in the run. The server checks every new request against the same answer.

The form lists the 20 quickest places that can be searched now for what counts. Only when none can, it lists 20 that cannot, each with its reason.

Red, Blue and Yellow with "Fair wild DVs" off roll a walked battle's DVs right after the encounter check, so a shiny or perfect Pokémon never appears in grass, caves, water or the Safari Zone. Each place says so. Fishing plays over a hundred frames of animation in between, so a rod is not blocked, but its odds are not known and no time is shown.

Gold, Silver and Crystal get a stone from gifts, phone calls, the Bug Contest or, with "Extra store items" on, the department store. A request adds its stone to what those errands look for. When none of them is left, the choice is disabled with the reason.

## 6. Saved, reloaded and replayed

The store keeps the queue under `request-queue-v1`, outside the save. A restart of the worker, a new version, a reload and a new game keep it. A person's edit is saved at once and what a request spent at each autosave.

A reload to before a request was done, also after a crash before the next autosave, brings it back to its place, since the loaded game has not done it. The save's play clock against the clock at its end decides that. A limit reached and a cancel stand.

An edit is a trace input with source `queue`, on disk before the policy reads it. What play does to the queue is a `queue_outcome` after the step that changed it. A segment's header carries the queue unless it is empty, and `trace.queue_script` turns both into the script a headless run plays back.

## 7. The bot's own jobs

Aim: the games feel alive. People watch them like an aquarium, so after the Champion an adventure does many kinds of Pokémon work in turn. Progress per hour does not decide what comes next.

### Order

1. What the game forces and what keeps a run safe, such as healing.
2. Trades between games.
3. The person's requests, in their order.
4. In Gold, Silver and Crystal a missing species that is there only at this hour or on this weekday.
5. The bot's own turns.

Until the Champion is beaten the story comes first and alone. Between the Champion and Red, Gold, Silver and Crystal have one job, "Beat Red".

### Turns

The bot's work comes in kinds: catch, shiny hunt, train, better copy, evolve, breed (Gen II), marathon, exploring and the Safari Zone (Gen I). Each kind that can run has one turn in a round, and each round has another order, drawn from the number of the round so that a replay plays the same. None repeats while another can run (`planning/rotation.py`, one rule for both generations).

- Inside a kind a missing Pokédex entry, a missing level 100 credit or another game's wish goes first. Then the species and the places take turns too. The species of the last turn waits even when it is still missing. A legendary takes every other catch turn, so it does not wait behind each missing entry.
- A species of the Pokédex with no copy left, most often because the only one evolved in training, is hunted again. Any copy will do. In Red, Blue and Yellow that is a hunt for a better copy with nothing to beat. In Gold, Silver and Crystal it is a catch after the missing entries and the wishes, those with no later stage held first, and only while a place beside the last one is free.
- Among the hunts for a better copy the likelier find comes more often: the turns a species waited count by the chance that its hunt finds one. A copy rarer than one in 1,000 is hunted every fifth such turn.
- A turn lasts 36 game minutes, one of a hunt 27, and never ends inside a battle. A finished adventure often has just two kinds of hunts and training left, and so the hunts stay under 60% of its time. The time a visit takes does not count. A hunt keeps its count and goes on at its next turn. After a catch or a level 100 the turn goes on with another species for the time it has left.
- A marathon runs to its end, once each `INTERVAL` (`policies/marathon.py`), and nothing cuts into it.
- Training can always run while any copy is below level 100.
- A find below level 100 can take the lead of its species from a copy at 100. That species then trains the find, and a hunt takes it only when no other species is left for that kind of hunt, or when a person moved it up. While fewer than `BOX_RESERVE` box places are free, two training turns of three go to the finds whose older copy can go once they are at 100, the one nearest to 100 first. The third goes to the species that waited longest, so a shiny still trains. A find that cannot train holds up no hunt.
- Breeding takes a pair for a missing species first, and else a pair whose egg could be a better copy or a shiny. Its turn goes from bringing the pair to the hatched egg. An egg carried after that hatches along the way and holds up no other turn.
- Evolving takes a missing species first, then a spare copy of a species already owned, by level, stone or, in Gold, Silver and Crystal, friendship. The last copy and anything shiny, locked or asked for stay as they are. Gold, Silver and Crystal also keep the last stone of its kind. Red, Blue and Yellow evolve one spare a turn, finish the one they began before another, and buy a stone only with money above the reserve.
- Exploring goes to the trainers never beaten. Red, Blue and Yellow take all those of one map in one trip, the maps in turn. They also walk to a place never seen, and Gold, Silver and Crystal pick the berries that are ripe (`gen2/explore.py`). The page shows it as "Explore", with no name of a trainer or a berry.
- In Red, Blue and Yellow a visit to the Safari Zone is a turn of its own: one paid entry, played until its 30 balls or 502 steps are used up or no catch has a place any more. It is on offer when an area has a missing species, one another game asked for or a species with no second copy to trade, and the areas take turns. It needs six free places over all boxes, so its first catch asks for no release. With fewer than five places in the party and the open box, the bot switches to the box with the most at a PC before it pays. What finds no place inside is left, and the bot walks out once a catch filled the last one and another box has room. It throws no ball at one the PC would let go again, except the first such Pokémon of each visit, so the entry is no walk without a throw. That one is never of the species the last visit caught this way, and it is caught only while nothing is missing there, and the boxes need no release for it. It takes the last place inside only in the last 100 steps. A better copy starts no visit and is caught when it comes by. It has a hunt of its own there only while the boxes lack the places for a visit. A missing species also keeps its catch turn and a shiny its hunt. Short visits to other places and requests wait for the end of the entry, since leaving early gives nothing back.
- Nothing lifts a cooldown because the list is empty. With one kind left it changes the species and the place.

### Skip and move up

A person can skip a turn or move it up. A skipped turn counts as had, so another kind comes next. One under way ends after the battle, and a marathon is called off. A turn moved up goes before the turns ahead of it once, and then the usual order holds again. The next turn cannot go higher: to start it now, skip the one that runs. "Beat Red" and a League run for money cannot be skipped. The rotation keeps these edits with the save, and they are trace inputs like the edits of a request.

### Visits

A short visit cuts into any long turn, also into a request's hunt, the one that waited longest first. Then the turn goes on with the time it had left. Visits are a fossil, a gift, an egg at the Day Care, an in-game trade and a returned event. None is judged first: a fossil must be fetched to know whether it is better. A visit waits for the end of a battle or a marathon, and for a training a person asked for that has one level to go. Gold, Silver and Crystal also run their short errands, such as a stone or a Game Corner prize, before a turn, but not before a request. They look for a visit or an errand once a minute during a turn. The chase of a returned roaming beast is long work and takes turns with the catches.

### Places to see

Once a game day a finished adventure visits a place or a person only to see it, such as the museum, the old man who shows how to catch or, in Yellow, Pikachu itself. In Red, Blue and Yellow so far.

- Each place is one row of a table (`policies/sights.py`): where to go, what to answer, what it needs, the words for the live page and the journal. The row form, the choice and the course of a visit are shared by both generations (`planning/sights.py`).
- The place not visited for the longest time comes next. The diploma for a finished Pokédex and Professor Oak's rating come first, at once and outside the one a day. The diploma comes once and is a milestone in the journal.
- A visit waits for a request that can run and for the end of a battle, a marathon, a League run, a paid entry of the Safari Zone or another visit. Then it cuts into the turn, which goes on after it.
- At the best moment the bot stops for four seconds and the journal gets its one line with that picture. A visit that never shows the moment does not count. Only the first visit to a place is among the highlights and sends a notice. Later ones show under Everything in the journal.
- A visit ends after 20 game minutes at the latest. Whether it worked or not, the place rests for three game days. A place with no way to it, a full bag or too little money makes it wait.
- The slot machines are played for 20 spins of three coins or five game minutes at most, and won coins stay in the Coin Case. A game with fewer than nine coins buys 50 when it holds 20,000 or more and nothing else waits for the money. While a prize Pokémon is missing the coins are saved for it. The picture shows the first win, or the end of the last spin.
- Crystal's visit to Buena at the Radio Tower has a turn of its own each evening beside the one a day (`gen2/buena.py`). The bot hears the show beside her, tells her the word for a point and takes a Rare Candy for three. It starts before 23:30, so it never runs past midnight. The points stay while the bag or the item storage has no place for a candy, and her offer of a phone number gets a no.
- The Queue page says nothing about it, as with the other visits.

### League, Battle Tower and Bug-Catching Contest

A League run earns money for a named job, such as the 3,000 a Day Care pair needs, and is never training or filler. The one exception is a game with no work left: a trade that can run goes first, then visits and marathons take turns, and a League run starts only when it trains a team member below level 100, at most once a game day. None starts for a Game Corner prize while a missing legendary waits in its room. The Battle Tower and the Bug-Catching Contest are played for fun between two turns, at most once per game day each.

### The Queue page

The page is one list: the story, the requests, then the turn under way and the next three. Buying, healing, prize money, League runs, visits and the Battle Tower are no jobs, and the page says nothing about them.

| Part | Where |
| --- | --- |
| What a job is, pure | `planning/jobs.py` |
| The running job and the last list of a live game | `runtime/jobs.py` |
| The turns of each generation | `policies/collection.py`, `gen2/turns.py` |
| Which job a turn is | `policies/jobs.py`, `gen2/jobs.py` |

The next jobs are the turns the bot found when it started the running one, so there may be fewer than three and none before the first. No plan is made for the page. The list stands until the next turn, also during a visit, a League run or the Battle Tower and after a restart. Each save of the game writes it to the store under `bot-jobs-v1`. A job whose goal is met is left out. A League run for money shows the job it pays for, with the note "Earning money for it". Gen II keeps no goal with such a run, so there it is the next catch in the list.

## 8. Who may do what

The owner and anyone with Can manage add, move, skip and cancel requests, and skip the bot's own jobs or move them up. Such an edit names the job, and one that is no longer listed is refused. Everyone who can see the adventure sees the queue. An edit of a request names the version of the queue the person saw, and an older one is refused with the current queue, so two people never overwrite each other unseen.
