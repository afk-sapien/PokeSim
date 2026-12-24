# PokeSim 0.7.17 release

This release gets stuck games moving again. Whole games now get past the places where they
could stop for good, teams train and heal in a smarter order, and finished adventures keep
hunting. Shiny and perfect Pokémon get names that show it. There is no schema version change.

## Games that got stuck

- An adventure stuck in one of these places gets out by itself after the update:
  - Red and Blue: the rival on the S.S. Anne, after a loss to him without Cut.
  - Red, Blue and Yellow: the stairs of the Pokémon Mansion's cellar.
  - Yellow: the quiz doors in Blaine's gym.
  - Gold, Silver and Crystal: the Goldenrod underground with a tired team.
- In Red, Blue and Yellow, the ghost under the last stairs of Pokémon Tower is fought to the
  end once the team has the Silph Scope. Before, a hurt team could run from it for hours.
- In Red, Blue and Yellow, a hurt team in Silph Co. walks to a Pokémon Center it can really
  reach, and a trainer who interrupts a step there no longer makes the bot give up on an open
  path.
- A hunt that runs out of balls goes to buy more, or gives way to other work.

## Training and healing

- In Red, Blue and Yellow, the best fighter leads while the team trains for a gym or the
  League, and after a lost boss fight. Training for Giovanni happens in the Pokémon Mansion,
  where the wild Pokémon are stronger.
- In Red, Blue and Yellow, a team that is strong enough for a gym but hurt heals and takes on
  the leader. Before, it went off to train.
- In Gold, Silver and Crystal, a strong party no longer turns back to a Pokémon Center because
  one member has used up its strong moves.
- Restarting an adventure also forgets which bosses the old game lost to, so the new game does
  not train for old losses.

## Finished adventures

- A finished Red, Blue or Yellow adventure no longer stands still. It hunts for better copies
  and runs the Kanto Marathon when no hunt is left.
- In Gold, Silver and Crystal, a breeding project ends once its own egg has hatched, and the
  parents come home. Before, it could start over.
- In Gold, Silver and Crystal, a Johto Marathon with no way on ends at once and shows as called
  off.

## Names, gifts and trades

- A newly caught shiny or perfect Pokémon gets a nickname that shows it, such as SHINYFROG or
  FROGPRIME. The Nickname pool dialog has four new lists of words you can edit. Empty both
  lists of a kind to turn it off. Pokémon you already have keep their names, and so do
  starters and gifts from people in Red, Blue and Yellow.
- In Red, Blue and Yellow, a gift Pokémon shows as "Joining the team" while its nickname is
  typed.
- In Gold, Silver and Crystal, a Cable Club trade no longer fails when a party member has a
  status that a cure in the bag can treat.
- In Gold, Silver and Crystal, a run that sells items to buy balls keeps the TMs it still needs.

## For hosts

- Words in the `NICKNAME_` environment variables follow the same rules as the dialog. A word the
  game's keyboard cannot type stops the start with an error that names the variable.
- `tools/deploy_host.sh`: an ordinary deploy no longer waits for macOS and Windows test jobs.
  See [operations](operations.md).

See the [changelog](../CHANGELOG.md#0717) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.17`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore moves to 0.14.3 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6 and
the Library database stays at version 2, so 0.7.16 can open everything 0.7.17 writes.
