# Self-hosting PokeSim

## Current application

One manager serves the browser, owns the library, and starts one child process per running adventure. Any number of Red, Blue, Yellow, Gold, Silver and Crystal games can run inside one container. Cable trading uses an additional temporary paired emulator process. Set capacity according to available CPU, memory, and storage.

The container runs as UID and GID 10001, with a read-only root filesystem. Its `/data`
volume contains the complete application. Reference setup writes verified shared assets
there when you start your first adventure.

### First installation

Install [Docker Engine with Compose](https://docs.docker.com/engine/install/) on Linux,
or [Docker Desktop](https://docs.docker.com/desktop/) on Windows or macOS, and start it.
Check both commands before continuing:

```sh
docker version
docker compose version
```

The published image targets **Linux amd64 and arm64**, so it runs on x86-64 servers,
Raspberry Pi 4 and 5 with a 64-bit OS, and Apple Silicon. Docker pulls the right one for
the machine. Docker Desktop must use Linux containers. 32-bit ARM is not supported. There is no established minimum
hardware specification. Start with one adventure at 1× and add more as resources allow.

Create a new installation folder, then download the quick-start configuration:

```sh
mkdir pokesim
cd pokesim
curl -fL --retry 3 -o compose.yaml https://github.com/afk-sapien/PokeSim/releases/latest/download/compose.quickstart.yaml
docker compose up -d --wait
```

On Windows PowerShell, use `curl.exe` for that download. Open
[localhost:8930](http://localhost:8930) **on the Docker host** and add your ROM in
Settings → Game cartridges. Docker pulls the public, versioned image without a registry login or source build.
The first download can take several minutes. `--wait` reports startup or health failures.

The quick-start file uses a Docker-managed `pokesim-data` volume. Docker initializes its
ownership from the image, so you do not need `mkdir`, `chown`, or administrator access to
prepare a data folder. Keep the installation directory and its name stable. Compose uses
that name to select the volume. Renaming it or changing `--project-name` selects a different
library. `docker compose down` preserves the volume. **Do not use `down --volumes` or prune
this volume if you want to keep your saves.**

The latest-download URLs select the newest completed stable release. Its installers and
Compose files pin that release's wheel and image. To pin a configuration yourself, replace
`latest/download` with `download/v0.7.20` in the download URL. Draft releases stay hidden
until all their downloads are verified, so preparing the next version does not interrupt
these install commands.

### Existing installations and custom data folders

The original `compose.yaml` still defaults to `./pokesim-app`. Keep using it for existing
bind-mount libraries. Replacing it with the quick-start file without setting `DATA_PATH`
would open an empty Docker volume instead of your existing library.

For a new bind-mount installation, download the original release configuration:

```sh
curl -fL --retry 3 -o compose.yaml https://github.com/afk-sapien/PokeSim/releases/latest/download/compose.yaml
mkdir -p pokesim-app
sudo chown 10001:10001 pokesim-app
docker compose up -d --wait
```

Those ownership commands are for a regular Linux Docker Engine installation. Docker
Desktop, rootless Docker, and SELinux hosts have different bind-mount permission rules.
Use the quick-start named volume for a new library if you do not need a host folder.
Do not recursively change ownership of unrelated folders or use world-writable permissions.

### Configure ports and remote access

Settings are optional. Put overrides in a `.env` file beside `compose.yaml`. For example,
if port 8930 is busy, use:

```dotenv
HTTP_PORT=8931
```

The configurations in this checkout derive the default local `PUBLIC_URL` from `HTTP_PORT`.
With an older release configuration, also set `PUBLIC_URL=http://localhost:8931`.
Open [localhost:8931](http://localhost:8931) after `docker compose up -d --wait`.

On a remote server, localhost refers to the server. An SSH tunnel keeps the default
local-only binding. Run this on the computer with your browser:

```sh
ssh -L 8930:127.0.0.1:8930 user@your-server
```

Then open [localhost:8930](http://localhost:8930) on that computer. For a trusted LAN,
set both `BIND_ADDRESS=0.0.0.0` and `PUBLIC_URL=http://YOUR_SERVER_IP:8930`, then recreate
the container. Anyone who can reach that address can manage the library. PokeSim has no
built-in login, so never expose it directly to the internet. For remote access, put it
behind something that adds authentication, such as Tailscale, Cloudflare Access, or your
own reverse proxy with a login. Setting `PUBLIC_URL` alone does not expose the listening port.

### Back up, update, and remove

Use **Settings and backups** in the Library to download a consistent backup, then stop
the app with `docker compose stop`. Keep the backup outside the container and volume.
Set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:NEW_VERSION` in `.env`, preserving your other
settings, then run:

```sh
docker compose pull
docker compose up -d --wait
docker compose logs --tail=50 pokesim
```

To follow updates automatically, set `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:latest`, or
`:0.5` to stay on one release line. An automatic update skips the backup above, so keep
regular backups and read the release notes for each version.

Choose a real version from the [release page](https://github.com/afk-sapien/PokeSim/releases).
The configuration pins its image version. Pulling alone does not select a newer release.
Review release notes and configuration changes before updating. Do not replace your
`.env` with `env.example`, which would reset your data path and other settings.

To remove the service while retaining its library, run `docker compose down`.
For backup and restore details, see [operations](operations.md).

### Build the current source

From a source checkout, use both files for building and starting:

```sh
docker compose -f compose.quickstart.yaml -f compose.build.yaml up -d --build --wait
```

This builds locally and initializes a named volume. There is no separate `prepare-data`
service for the current application. Add your ROM in Settings → Game cartridges. For an existing
bind-mount installation, use `compose.yaml` instead of `compose.quickstart.yaml` in both
commands. Use the same file arguments for subsequent stop, logs, and update commands.

### Offline image loading

The release retains `image-linux-amd64.tar.gz` and `image-linux-arm64.tar.gz` for offline
loading. Download the one for your machine and `SHA256SUMS` from the same release, verify the
image checksum with `sha256sum --ignore-missing -c SHA256SUMS`, then run
`docker load -i image-linux-amd64.tar.gz` (or the arm64 file) and
`docker compose up -d --pull never --wait`. The loaded archive has the same versioned GHCR tag. Initial reference preparation
still needs internet access unless the reference archive is supplied locally.

### Troubleshooting startup

Run `docker compose ps -a` and `docker compose logs --tail=100 pokesim` from your
installation folder. Include those outputs, your OS and CPU, and `docker compose version`
in a [support request](../SUPPORT.md). Remove private paths or tokens before sharing.

- **Cannot connect to the Docker daemon:** Start Docker Desktop or the Docker service. On Linux, check your user's access to Docker according to its installation guide.
- **Unknown `compose` or `--wait`:** Install or update the Docker Compose v2 plugin. The old `docker-compose` v1 command is not the supported path.
- **No matching manifest for your platform:** The image is published for amd64 and arm64. On 32-bit ARM, install a 64-bit OS. On releases before multi-platform images, use the native installer.
- **Permission denied under `/data`:** For a new installation, use the named-volume quick start. For an existing bind mount, check ownership for container UID 10001 and any SELinux or rootless mapping rules.
- **Port is already allocated:** Change `HTTP_PORT` as shown above and recreate the container.
- **Library works on the server but not another computer:** Use the SSH tunnel or configure both the bind address and public URL.
- **Host or Origin rejected:** Open the exact `PUBLIC_URL`, including its hostname and port. `localhost` and `127.0.0.1` are different hosts.
- **An empty Library appears after an update:** Stop the service and check your Compose project name and `DATA_PATH`. Restore the original mount before creating any new adventures.
- **First adventure setup fails:** Starting the first adventure downloads a pinned reference archive and generates portraits. Check connectivity and the error shown in the Library. Prepared adventures can run offline.
- **A Gold, Silver or Crystal adventure shows "Couldn't download the Pokémon game data (no network)":** The first adventure of each of those games downloads its pinned, hash-verified pret source archive once, generates its map data in the data volume, and never needs the network again. The image does not bake that data in, because it is generated from third-party game sources on your machine, just like the Red, Blue and Yellow reference data. The container needs outbound HTTPS to `codeload.github.com` and `raw.githubusercontent.com` for that first start. PokeSim retries a few seconds apart, and again after 30 seconds, 2 minutes and 5 minutes. Press **Retry** on the adventure once the network is back. A failed start never touches saves.

### Settings

| Setting | Purpose |
| --- | --- |
| `DATA_PATH` | Quick start defaults to named volume `pokesim-data`. Original Compose defaults to host folder `./pokesim-app` |
| `PUBLIC_URL=http://localhost:8930` | Exact browser address, including scheme and port |
| `HTTP_PORT=8930` | Host port mapped to the manager |
| `BIND_ADDRESS=127.0.0.1` | Host interface accepting connections |
| `POKESIM_IMAGE=ghcr.io/afk-sapien/pokesim:0.7.20` | Exact published image version, overridden by `compose.build.yaml` for source builds |

Phone notifications need no setting here. Open the Library, choose **Notifications**, generate a topic, and subscribe to it in the [ntfy](https://ntfy.sh) app. See the [guide](guide.md#notifications). `NTFY_URL`, `NTFY_TOKEN`, `NTFY_MIN_PRIORITY`, and `NTFY_MUTE` are still read from the environment as defaults until notifications are saved in the Library.

The Library opens directly without a sign-in or owner key. Its default published port is local-only. Anyone who can reach the Library can manage adventures, so remote access belongs behind something that adds authentication, such as Tailscale, Cloudflare Access, or your own reverse proxy with a login. Point a reverse proxy at the manager and preserve the Host matching `PUBLIC_URL`, which must be the browser-facing address. The application checks Host and Origin and protects browser writes against cross-site requests. These protections do not authenticate remote users. Worker credentials and private ports remain internal.

#### Share a view link

**Copy view link** on an adventure's live page copies `/view/<adventure id>/`. It opens the same pages without controls: the screen, team, journal, progress and statistics are shown, and the server refuses every change and every save. Each request under `/view/` may only read (`GET` or `HEAD`). Anything else returns 403, as do the save state list and save export. To share an adventure publicly, expose only `/view/*` through your reverse proxy and keep every other path behind your login. The public address must still be `PUBLIC_URL`, because the application checks Host. [Authentication and view links](authentication.md) has Authelia rules and a Traefik example.

The Compose service uses an init process to reap children and allows 90 seconds for orderly shutdown. Keep a single manager process per application folder. Do not add Uvicorn workers or share one application volume between containers.

The image includes the optional [navigation acceleration](desktop.md#optional-navigation-acceleration). Each Red, Blue or Yellow adventure compiles its route search once at startup and keeps the compiled code in `/tmp/numba-cache`. The compiled search gives the same moves as the Python one. It makes repeated searches faster and uses about 115 MB more memory per adventure. Set `POKESIM_NAVIGATION_BACKEND=python` in the service environment to use the Python search instead.

A native server uses the same application:

```sh
pokesim serve --data-dir /path/to/library --host 127.0.0.1 --port 8000
```

Start and stop adventures in the browser. A command-line client is also available while the manager is running:

```sh
pokesim adventures list --data-dir /path/to/library
pokesim adventures create --data-dir /path/to/library --name "Red orchard" --rom /path/to/pokered.gb --start
pokesim backup --data-dir /path/to/library
```

In Docker, run them in the container. It reads the `--rom` path inside the container, so this ROM is in the data folder:

```sh
docker compose exec pokesim pokesim adventures create --data-dir /data --name "Red orchard" --rom /data/pokered.gb --start
```

### Migration and recovery

Stop both the source adventure and destination application. Back up the original files, then import into a fresh application root:

```sh
pokesim import /path/to/old-data --stopped --rom /path/to/pokered.gb --name "Original Red" --data-dir /path/to/library
```

For a container import, run the same command in a temporary container with the application volume, a stopped backup copy of the source folder, and the ROM mounted. The importer needs writable lock files in the source directory, while the ROM can remain read-only. It does not change source saves or database contents. Do not bind the old adventure folder directly as the new application root.

An individually imported adventure with legacy trades remains playable, but its trading stays blocked until its peers are reconciled. Import the resolved Red and Blue pair together when the original coordinator evidence is available:

```sh
pokesim import-pair --red /path/to/old-red --blue /path/to/old-blue --red-rom /path/to/pokered.gb --blue-rom /path/to/pokeblue.gb --coordinator-root /path/to/old-trader --stopped --data-dir /path/to/library
```

Stop both legacy adventures, their coordinator, and the destination application first. The paired import verifies exact matching completion history, latest trade barriers, verified checkpoints, and retained coordinator evidence before registering either copied adventure. Missing or mismatched evidence fails the import and cannot be bypassed by clearing a protection flag. Source saves, databases, and coordinator evidence remain unchanged. The importer opens coordination lock files, so use writable backup copies when the originals must remain read-only. Keep those original services stopped after migration to avoid running duplicate ownership histories.

The previous single-game Compose file remains at `compose.legacy.yaml`. Its settings are documented in the [legacy operations archive](history/operations-legacy.md). With the new image, its explicit `legacy` command continues to use environment configuration. The separate broker and trader that let two single games trade were removed. Finish any exchange that is under way with the old version before you upgrade, then import both games.

#### A single game an old exchange holds

A game that stays paused with "An exchange is holding this adventure" was in the middle of an exchange when its old trader stopped. It is safe while it is held. Do not free one side alone, since the other game may have traded already and one Pokémon would be doubled and another lost. PokeSim refuses to cancel an exchange from the moment the exchanged save is in the game's folder.

1. Stop both games and back up both data folders and the trader's folder.
2. Start both games and the trader with PokeSim 0.7.18, the last version that has the trader, on the same folders and with the old settings.
3. Wait until both games run again and `active.json` is gone from the trader's folder. `pokesim import-pair` also refuses while that file is there.
4. Stop all three, then upgrade.

Both versions read the same store, so going back to 0.7.18 for this needs no restore.

Restore a complete backup into an empty application directory. Recovery needs the registry, adventure files, and interaction decisions together. If a trade had committed before a crash, recovery applies its recorded results instead of rerunning the cable exchange.

### Validation boundary

Native source launch depends on the availability of Python and the PyBoy RS wheel for the host (published wheels cover Linux and macOS on x86-64 and ARM, and Windows on x86-64. Other targets need a Rust toolchain). Docker packages those dependencies for a Linux target. Neither the manager nor the simulation protocol requires x86-64. The Python install workflow covers multiple OS and CPU targets, with actual passing results required before claiming support for a release.

Historical instructions for retired v0.2.0rc6 installations are kept in the [archive](history/self-hosting-rc6.md).
