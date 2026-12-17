# PokeSim 0.7.12 release

This release fixes loading backups and is meant to cut the short pauses of Red, Blue and Yellow
adventures with many League wins. Load backup file now accepts any backup PokeSim writes, and
Load checks only the adventure it brings back, before it pauses the games. There is no database
change.

## Fixes

- Load backup file accepts any backup PokeSim writes, up to 16 GiB. It refused any file over
  2 GiB, so a downloaded backup of a large library could not be uploaded again from the page.
  An upload that would leave less than 1 GiB free on the disk is refused, and the partial file
  is removed.
- Loading one adventure from a backup checks only the Library database, that adventure and the
  cartridges, and does so before it pauses the games. It used to unpack and check the whole
  backup while every game and page waited, and a damaged file in any other adventure stopped
  the Load. Opening a backup to pick an adventure now unpacks only the backup's summary and the
  Library database.
- A Red, Blue or Yellow party and PC read for automatic trading counts League wins in one pass
  over the stored records. It used to scan every record once for each party and PC row, so it
  grew with every League win, and the game waited for it. On a deep Red save the read went from
  0.34 s to 0.035 s. This is meant to cut the short pauses these games took on each trading
  pass. It is not yet shown to fix them, and is being measured on our own server.

## Speed of a backup Load

On a library the size of ours, opening a backup to pick an adventure took 87.1 s before and
2.4 s after. Loading the largest adventure took 116 s before and 50 s after. The two Load runs
were set up differently, so they are not a like-for-like pair. The first was timed inside the
app on 0.7.11, and the second through the web page with 6 games running, on an adventure about
6% larger.

## For hosts

- A reverse proxy in front of PokeSim may set its own, lower upload limit.
- Opening or loading a backup refuses before it unpacks anything when the files would leave
  less than 1 GiB free, and names the space needed and the space free. A disk that fills during
  a Load gives a plain refusal, not a server error.
- `pokesim restore` still unpacks and checks every file. It now also refuses when the restored
  files would leave less than 1 GiB free.

See the [changelog](../CHANGELOG.md#0712) for every change.

## Upgrading

Back up the complete library. Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.12`
and run `docker compose pull` followed by `docker compose up -d --wait`.
Keep the existing data mount and project name. Python users can follow the
[installation guide](desktop.md). pokecore stays at 0.13.1 and PyBoy RS stays at 0.2.0.

Adventures continue from their saves. Each adventure's database stays at schema version 6,
and the Library database stays at version 2, so 0.7.11 can open everything 0.7.12 writes.
