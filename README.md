# Tagsmith

A free, self-hosted music tag editor with a real browser interface. Browse your
folders, preview audio and artwork, edit tracks individually or in batches, and
review every change before saving. No remote desktop, music-library subscription,
or cloud account required.

Tagsmith is in early development. Test edits on copies of your files first.

## Docker Compose

```sh
git clone https://github.com/joaopat98/tagsmith.git
cd tagsmith
cp .env.example .env
```

Copy `.env.example` to `.env` and set `MUSIC_PATH` to an **existing, mounted** music
directory. Set `TAGSMITH_UID` and `TAGSMITH_GID` to an account with read/write access
to the music. Create the data directory and grant that account ownership first:

```sh
mkdir -p data
sudo chown 1000:1000 data  # use your configured UID:GID
docker compose up -d
```

Open <http://localhost:8340>. The default binding is loopback only. To access it
from another machine, set `BIND_ADDRESS` to a trusted LAN or Tailscale address.
Access to Tagsmith grants read/write access to the mounted music library. There is
no built-in login in this first version: use a private network, VPN, or an
authenticated reverse proxy. Do not expose it directly to the public internet.

```yaml
services:
  tagsmith:
    image: ghcr.io/joaopat98/tagsmith:latest
    ports:
      - "127.0.0.1:8340:8340"
    user: "1000:1000"
    volumes:
      - type: bind
        source: /path/to/music
        target: /music
        bind:
          create_host_path: false
      - ./data:/data
    restart: unless-stopped
```

The published image is `ghcr.io/joaopat98/tagsmith:latest`. To pin a release, set
`TAGSMITH_TAG` in `.env`, for example `TAGSMITH_TAG=0.1.0`. Images support
`linux/amd64` and `linux/arm64`.

The image contains Python and the application only; there is no Node build step,
database service, external font, analytics, or CDN dependency. Configure the
container with `TAGSMITH_MUSIC` (default `/music`), `TAGSMITH_DATA` (`/data`),
`TAGSMITH_HOST` (`0.0.0.0`), and `TAGSMITH_PORT` (`8340`). The image runs as a
non-root user by default. Override `user:` for your library's permissions; a
read-only library can be browsed but cannot be edited.

For network or removable storage, make Docker wait for the real filesystem mount
at boot. `create_host_path: false` rejects missing paths but cannot distinguish an
empty directory under an unmounted drive. A systemd drop-in for Docker can use
`RequiresMountsFor=/path/to/music`; this affects startup of all Docker containers.
An unhealthy health check does not itself trigger Docker's restart policy.

## Local development

Python 3.11+ is required. FFmpeg is only needed to generate demo files and run the
audio integration tests; it is not needed by the running application.

```sh
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e ".[test]"
python scripts/create_demo.py
tagsmith --music ./demo-library --data ./data
```

Open <http://127.0.0.1:8340>. The demo generator creates short synthetic tones,
not copyrighted recordings. It never writes to a real library. For Docker with
the demo, set `MUSIC_PATH=./demo-library` in `.env`.

```sh
pytest
docker compose config
docker build -t tagsmith:local .
```

For a local Docker build using the same volume and permission configuration:

```sh
docker compose -f compose.yaml -f compose.dev.yaml up -d --build
```

## Branches and releases

- `dev`: ongoing development. Push changes here and open pull requests into `main`.
- `main`: released source. Pull requests and passing `test` checks are required.
- Checks run on pushes and pull requests to both branches. A successful push to
  `main` runs the release job **after** tests, image build, and container smoke test.
- The first release is `v0.1.0`; later releases increment the patch version from
  the latest reachable release tag. Rerunning an already published commit does not
  create a new release. Failed checks never publish an image.
- Releases publish `ghcr.io/joaopat98/tagsmith:<version>`, `:latest`, and
  `:sha-<full-commit-sha>`, then create a GitHub release with generated notes and
  the image digest. The image's package version, CLI, and health endpoint report
  that release version; source builds report `0.1.0.dev0` by default.
- GitHub Actions uses its built-in `GITHUB_TOKEN` with release-job-only
  `contents: write` and `packages: write`. No registry password secret is needed.
- GHCR packages initially default to private. After the first publication, the
  package owner must set the package visibility to public once to allow anonymous
  pulls. Repository visibility alone does not make the package public.

## Editing and recovery

- The folder sidebar is an expandable tree. Search scans folder names and paths
  throughout the library, including collapsed branches, and shows matches with
  their ancestors. No audio files are opened to search. The directory index is
  cached for up to a minute; Refresh rebuilds it. Up to 200 matches are shown.
  Clearing search restores the normal tree and its expansion state.
- Drag the divider beside either side panel to resize it. Widths are remembered
  in this browser. The focused divider also accepts arrow keys (Shift for larger
  steps), Home/End, and double-click to reset. Narrow screens stack the editor.
- Hover a track row to reveal the play icon in its number column; keyboard focus
  and touch devices expose the same control.
- The URL tracks the current folder, page, and selected files. Refresh restores
  that selection; Back/Forward navigates folders. Unsaved fields and staged
  artwork are retained in session storage in the current browser tab. They are
  not part of a shared URL and are cleared after saving or resetting the form.
- Select tracks and choose **Replace cover** to stage JPEG or PNG artwork (up to
  8 MB and 30 megapixels), or **Remove embedded cover**. Artwork changes appear in
  the same review and undo history as tag changes. Click a cover or review
  thumbnail for a full-window preview; Escape closes it. Replacement writes one
  front cover and may replace existing embedded pictures. Folder `cover.jpg` /
  `cover.png` files are display-only and are never modified.
- Supports MP3, FLAC, Ogg Vorbis, Opus, M4A/M4B, and WavPack through Mutagen.
- Editable fields: title, artist, album, album artist, date, genre, track/disc
  numbers, and composer. Enter multiple text values separated by semicolons.
- Select up to 100 tracks per change. Untouched fields and embedded artwork are
  preserved. Emptying a field explicitly removes that tag. File names never change.
- Review shows before/after values. Previews expire after 30 minutes. Saves and
  undo reject files modified since they were reviewed or saved.
- Full original audio files are backed up under `/data/backups` **before** writes.
  The SQLite journal in `/data/journal.sqlite3` persists history across restarts.
  Backups can use substantial disk space and are not automatically pruned. Keep
  `/data` on persistent storage and monitor free space. Retain the journal and
  backups together. Back up your music separately as well.
- Uploaded artwork is kept under `/data/artwork` for review and draft recovery.
  These small staging files are not automatically pruned either.
- Ordinary write failures attempt to restore every attempted file. A process kill,
  power loss, or failed restore can leave a batch partially written. Interrupted
  jobs appear in history. Stop Tagsmith and restore the corresponding original
  files from `/data/backups/<job-id>/`; the SQLite job payload maps each backup to
  its library path. Do not restore over subsequent changes without reviewing them.
- Undo restores the original file bytes, including tags not shown in the editor.
  It refuses to overwrite subsequent changes. Original ownership and ACLs are
  preserved by writing files in place; filesystem modification times change.
- Run **one process / one container per data directory and library**. Threads are
  serialized during metadata operations. Simultaneous edits by other programs
  are detected through file revisions, but filesystem races with external writers
  cannot be fully eliminated. Avoid editing the same files in multiple tools.

## Scope of the first version

Manual editing, expandable folders, resizable panels, folder-local filtering,
pagination, embedded artwork editing, full-window artwork preview, audio preview,
URL/draft restoration, review, durable history, and undo are implemented.
Automatic MusicBrainz matching, renaming, recursive search, multi-user authentication, and
WAV/AIFF editing are not included. Browser audio-codec support varies; a file may
be editable even if the browser cannot play it. Symbolic links and hidden entries
are intentionally excluded from library browsing.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Code is licensed under [MIT](LICENSE).
