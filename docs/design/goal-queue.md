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

Training and evolving run for 72 game hours at most and show no limit field.

A species met only as a gift, a fixed encounter, a swarm, a roamer or in the Bug Contest has no wild place, so it cannot be hunted. Soft resets for legendary Pokémon are left out on purpose. A hunt's target names its `method`, always `wild` today, so that breeding can become another one.

## 2. Which request runs

At each draw the policy walks the queue in order and takes up the first request it can run. One that cannot run says why in plain words, and the next one is tried. The running request ranks in the arbiter's own lane: after upkeep, before every goal of the bot's own. Forced moves, a story step under way and a trade come first as always. The bot's own project is set aside and goes on later.

Requests run after the Champion. Before that they can be added and wait. Gold, Silver and Crystal ask their goal ladder only after Red, so between the Champion and Red a request is offered on its own before the next Kanto step.

A request that gets stuck waits with the reason and is tried again after the usual stand-down. It never ends by that, and a stall reload does not touch the queue.

## 3. How a request ends

By its goal, by a limit or by a person. The host charges it the play clock's frames while it runs, its detours included, and nothing while it waits. A limit reached in a battle ends it after the battle. A gap of over a minute between two decisions was a person's or a trade's and is not charged.

A limit does not end a shiny hunt, it ends its turn. The hunt goes behind the other requests with everything it counted, and its limits count anew from there. It rests until another request ran. When none can, the bot does one job of its own first, for 2 game hours at most. A person who moves it ends the rest.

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

The Queue page is one list. The story comes first and alone until the Champion is beaten, then the requests, then the bot's own jobs. A job is a long goal: catch a species, get a better copy, hunt a shiny, train to a level, evolve, or run the marathon. Buying, healing, prize money, League runs, the Battle Tower, trainers, rods, stones and exploring are no jobs, and the page says nothing about them. Between the Champion and Red, Gold, Silver and Crystal have one job, "Beat Red".

| Part | Where |
| --- | --- |
| What a job is, pure | `planning/jobs.py` |
| The running job and the last ranking of a live game | `runtime/jobs.py` |
| Which work is a job, and the ranking | `policies/jobs.py`, `gen2/jobs.py` |

The next jobs come from the ranking the bot made its last pick from, so there may be fewer than three and none before the first pick. No plan is made for the page. A Gen II pick does not ask the rungs that could not win, so the list leaves those out. The ranking stands until the next pick, also inside the League or the Battle Tower and after a restart. Each save of the game writes it to the store under `bot-jobs-v1`. A job whose goal is met is left out. A League run for money shows the job it pays for, with the note "Earning money for it". Gen II keeps no goal with such a run, so there it is the next catch in the ranking.

## 8. Who may do what

The owner and anyone with Can manage add, move and cancel. Everyone who can see the adventure sees the queue. An edit names the version of the queue the person saw, and an older one is refused with the current queue, so two people never overwrite each other unseen.
