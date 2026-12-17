# PokeSim 0.7.13 release

This release fixes restores and stops. `pokesim restore` now works into a Docker volume, a stop
with a page open saves every game at once, a refused backup says why, and the app clears at
start what a cut-off backup left behind. There is no database change.

## Fixes

- `pokesim restore` works into a Docker volume. It staged its copy in the folder above the
  destination, which the app cannot write at a volume's root, so the restore stopped with
  Permission denied. It now stages inside the destination and writes nothing outside it. A
  folder the app may write but not own, such as a bind mount opened to everyone, keeps the mode
  its owner set.
- Stopping the app with a game screen or trade preview open saves every game at once. The
  server waited up to 60 s for open pages before the games wrote their final saves, and those
  pages never end by themselves, so a stop grace shorter than that wait ended the games before
  they saved.
  Open screens now end as soon as the server stops. A save export, backup, upload or Load still
  finishes whole.
- A refused backup says why. It now says a Cable Club trade or session is under way, to try
  again when it finishes, and that the adventure's trading page shows how it is going.
- A backup, upload, Load or import cut off by a stop could leave a staging folder the size of
  the library, or a partial upload, that nothing removed. The app now clears them when it starts,
  and a folder that cannot be removed never stops a start.

## For hosts

- To restore with Docker, stop the app and run `pokesim restore` in a temporary container with
  an empty volume or folder as `/data`. The [operations guide](operations.md#back-up-and-restore)
  gives the command. The container runs as user 10001, so a bind-mounted folder must belong to
  that user first. A new named volume needs nothing.
- `tools/deploy_host.sh` stops the app only to copy what changed and the databases. It copies
  the rest while the games play and archives the copy after the new image passes its smoke
  check.

See the [changelog](../CHANGELOG.md#0713) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.13`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore stays at 0.13.1 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6,
and the Library database stays at version 2, so 0.7.12 can open everything 0.7.13 writes.
