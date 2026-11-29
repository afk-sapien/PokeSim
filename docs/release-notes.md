# PokeSim 0.7.7 release

The emulator moves to PyBoy RS 0.2.0, the player rides the Bicycle in all six games and flies
in the Red, Blue and Yellow postgame, and battles and training take fewer frames.

These are the changes of 0.7.6, which was tagged but not published because its macOS and
Windows test jobs failed. 0.7.7 fixes those tests and changes nothing in the application.

## PyBoy RS 0.2.0

PyBoy RS 0.2.0 follows real hardware timing, so the same presses from the same save play out
differently than under 0.1.9. The emulator alone runs 6.8% faster on a deep Red save, 7.6% on
a deep Gold save and 4.6% on a deep Crystal save.

An 8-adventure library played from its newest backup for 30 minutes on this release. All 8
adventures kept running with no restart or error, and all 8 newest checkpoints were in the new
format.

## Gameplay

- The player rides the Bicycle in all six games once it has one and 20 rideable steps lie
  ahead. Gold, Silver and Crystal register it to SELECT. Cycling Road stays closed.
- After the League, Red, Blue and Yellow fetch HM02 and fly. On two deep Red saves, a League
  win after the first took 75,876 and 76,022 frames on average instead of 154,822 and 144,407.
- Battles press as soon as the game waits for a button. Over 40 saved training battles each,
  the median battle took 1,466 frames instead of 1,749.5 in Gold and 1,793.5 instead of 2,074
  in Red.
- After the Hall of Fame, a TM still lying in a ball is picked up when it would help. Over 30
  paired Red, Blue and Yellow runs, League wins rose from 17 to 20.
- Gold, Silver and Crystal heal and pick the lead by the members that can fight where they
  train. On a deep Gold save the trainee gained 37,246 experience an hour instead of 24,049.

## For hosts

- Only the newest 1,000 repeat milestones keep their save and screenshot. Set
  `EVENT_MILESTONE_SAVE_KEEP` and `EVENT_MILESTONE_SHOT_KEEP` to change the count, or to 0 to
  keep all. The first of each kind stays forever: each badge, each new Pokédex entry, the first
  win over each trainer and the first League victory. A trimmed repeat keeps its journal text.
  Autosaves and other named saves are never touched. Each autosave clears at most 500, so a
  long journal's backlog clears over its next hours of play.
- Battle animations are a setting of each adventure, in its settings or on the new adventure
  form, running or stopped. Off, battles skip move animations and play faster. The
  `BATTLE_ANIMATIONS` setting never reached a Library adventure before, so every adventure
  played with animations on. It is now what new adventures start with.

See the [changelog](../CHANGELOG.md#077) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.7`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore moves to 0.13.0 and PyBoy RS to 0.2.0.

Adventures continue from their saves. Each adventure's save moves to the PyBoy RS 0.2 format at
its first checkpoint. 0.7.5 refuses those saves with "Unsupported checkpoint emulator or state
format", so a return to 0.7.5 needs the library backup taken before the upgrade.

0.7.7 adds two indexes to the Library database and changes no table.
