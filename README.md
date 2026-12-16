# crateCraft

[![CI](https://github.com/mookiejones/crateCraft/actions/workflows/ci.yml/badge.svg)](https://github.com/mookiejones/crateCraft/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/mookiejones/crateCraft)](https://github.com/mookiejones/crateCraft/releases/latest)
[![Python 3.12 and 3.14](https://img.shields.io/badge/python-3.12%20%7C%203.14-3776AB)](https://github.com/mookiejones/crateCraft/blob/main/.github/workflows/ci.yml)

**[Quick Start](docs/wiki/Quick-Start.md).** Five steps: Download, Install (Mac and Windows), Open, First backup, Find your music.

![Five Quick Start moves, looping.](docs/wiki/images/quickstart-five-moves.gif)

crateCraft is a library manager for Serato DJ: a local window for the Serato DJ Pro library on macOS and Windows. It was called Serato Library Manager before the rename. Source on `main` is app version **1.1.0**. The page stays on this computer. Settings, then About, says your library never leaves this machine.

<picture>
  <source media="(prefers-color-scheme: dark)" type="image/svg+xml" srcset="docs/images/hero-dark.svg">
  <source media="(prefers-color-scheme: dark)" type="image/png" srcset="docs/images/hero-dark.png">
  <source type="image/svg+xml" srcset="docs/images/hero-light.svg">
  <img alt="crateCraft: restore your library to any point in time, checked against the saved backup, on every drive." src="docs/images/hero-light.png" width="100%">
</picture>

The hero is a product illustration. The screenshots below show example data of the crates, snapshots, and Prepare views. The app has one theme, so there is no dark variant.

## Install

Download from [GitHub Releases](https://github.com/mookiejones/crateCraft/releases). That is the only download. There is no Homebrew formula, winget package, or separate website.

The builds are unsigned. The Mac and Windows warnings, including Removable Volumes, are in [First install](docs/first-install.md). The published copy is [First install](https://mookiejones.github.io/crateCraft/first-install.html).

The release on that page today is **v0.1.1**. It attaches `Serato-Library-macos.zip` and `Serato-Library-windows.zip`.

App version **1.1.0** is in source and is not a GitHub Release yet. Merges to `main` draft the next version on the **Next release** issue. They do not publish. The [release workflow](.github/workflows/release.yml) builds these unsigned files when a `vMAJOR.MINOR.PATCH` tag is pushed. The pre-release [v1.1.0-rc2](https://github.com/mookiejones/crateCraft/releases/tag/v1.1.0-rc2) attaches the same files under their pre-rename `Serato-Library-…` names, and it is not marked Latest.

| Computer | File |
| --- | --- |
| Mac, Apple silicon | `crateCraft-macos-arm64.dmg` |
| Mac, Intel | `crateCraft-macos-x64.dmg` |
| Windows installer | `crateCraft-windows-setup.exe` |
| Windows, no installer | `crateCraft-windows.zip` |

`SHA256SUMS` is on that same release. [First install](docs/first-install.md) uses these names. Releases published before the rename use `Serato-Library-` in place of `crateCraft-`.

### Upgrading from Serato Library

The first launch of crateCraft copies the old app folder (`Serato Library` on macOS and Windows, `serato-library` on Linux) to the new `crateCraft` / `cratecraft` folder. The old folder is left in place and nothing in Serato's own folders is touched. Until that copy succeeds the old folder keeps being read. The `SERATO_LIBRARY_*` environment variables still work; `CRATECRAFT_*` wins when both are set.

## Features

These are on `main` (1.1.0).

- Browse crates, history, missing files, stems, and Prepare.
- **Streaming repair** under **Health** points a greyed-out Beatport or Beatsource track at a local file with the same artist and title. The library row stays, so its colour and its place in each crate stay. Cue points already in the file are left as they are. Quit Serato first. See [Streaming repair](docs/guide/streaming-repair.md).
- Play a track in the window. Double-click a row, or use Play. The player bar has pause, seek, and volume. Only files already in the library are streamed, and playback does not write to them.
- Merge duplicate copies into the file you keep. Cue points stay in the audio file.
- Import and export M3U from Crates. Export `rekordbox.xml` from the Rekordbox dialog. Each smart-crate rule is named exact, approximate, or impossible, and **Freeze today's tracks** keeps the tracks Serato had stored. **Hot loops** starts off, and the app remembers that checkbox in its settings. Uses a free hot-cue pad. The loss report names a crate name a player may not display, a beatgrid marker that had to move, and a cue kept once or left out. What that file keeps is in [docs/coming-from-rekordbox.md](docs/coming-from-rekordbox.md).
- Save related tracks in `related.sqlite` next to the app settings, not in Serato's library. **Mark played tonight** also marks the linked versions. The mark stays in crateCraft until you save a crate. See [Played tonight](docs/guide/played-tonight.md).
- Rename, move, replace, and trash audio, and update the library path.
- Keep hash-checked snapshots of the database, the crates on each drive, and the Serato frames inside audio files. Preview a restore, then confirm. Confirm saves a snapshot first. The music bytes are not copied into the snapshot. **Music files** on Backups copies library audio to a second drive. [**Backup Mac**](docs/guide/backup-mac.md) on Backups sends selected crates and their music to a paired computer on the local network. The copy stays staged until that computer adds it. [**Backup laptop**](docs/guide/backup-laptop.md) copies this Mac to a backup drive and then onto the other Mac, one way, after a preview. The two libraries are not kept in sync. **Gig Lock** in Settings queues crate and track edits while gigging. Preview then Apply from Backups after Serato is closed and Gig Lock is off. A conflict keeps both as a named crate. Each applied change can be undone for 30 days. **Batch** on Backups queues tracks and crates from more than one view. Preview shows the first item and writes nothing. Apply adds them to one crate under one snapshot. Undo puts that whole batch back. Quit Serato first. Restore can rewrite the Serato tags (cue points, beatgrid, autotags) inside each audio file, and removes Serato tags the snapshot didn't have. The audio stream is hash-checked before and after; if it would change, the file is left as it was.
- Run **Ready** under **Gig**, a read-only check before a gig. It gives a ready score and a Holding it back list: missing files, a drive that is not connected, Apple Music streaming tracks, empty crates, whether a snapshot from the last 7 days exists, and what changed since the latest snapshot. A missing drive, or a missing file in the crate you selected, is not ready. `python3 gig_check.py` prints the same report. See [Ready](docs/guide/gig-check.md). **Check drive** in that group reads a connected drive that has a `_Serato_` folder. An unplugged drive is named and is not treated as a missing file. **Review stick cues** lists cues that are only on the stick and writes nothing. **Import empty pads** copies those cues into empty pads and does not replace a cue you already have. `python3 drive_check.py DRIVE` prints the same report. **Copy smart crates** writes the rules and current tracks onto that drive. On another computer, **Restore smart crates**, then **Restore**. See [Check a portable drive](docs/guide/files.md#check-a-portable-drive). **Tempo drift** in that group flags a wandering tempo, a live-looking name, or Serato's pending tempo-map mark so you can give those tracks a flexible beatgrid. A crate is required. `python3 tempo_drift.py` prints the same report. See [Tempo drift](docs/guide/tempo-drift.md). **BPM check** in that group flags a stored BPM that is about half or double the rest of the crate. **×2** or **÷2** writes only that BPM after you confirm. The beatgrid is left alone. A crate is required. `python3 bpm_sanity.py` prints the same report and does not write. See [BPM check](docs/guide/bpm-check.md). **Won't play** in that group lists tracks a chosen CDJ or XDJ will refuse. Pick the deck, or Common club players. The reason names the header problem. A file that could not be read stays unknown. The check only reads headers. `python3 player_compat.py` prints the same report and does not write. See [Won't play](docs/guide/wont-play.md). **djay view** in that group lists the Serato crates, tracks, and cues djay Pro's External Apps view will leave out. It only reads. `python3 djay_view.py` prints the same report. See [djay view](docs/guide/djay-view.md). **Prep for gig** in that group remembers a role for each drive. An archive is never written, formatted, or a sync destination. Prep for gig runs a snapshot, then sync, then a check, then eject, and stops when a step fails. Quit Serato first. See [Prep for gig](docs/guide/prep-for-gig.md). **Stale stick** compares an already-exported stick with the current crates and writes nothing on the stick or in the library. See [Stale stick](docs/guide/stale-stick.md).
- The first write in a session copies the database and each connected drive's `_Serato_` folder into `Library/Backups`. An unplugged or unreadable drive is listed and skipped. `Recording` and `DJ Sessions` are not copied. An unfinished copy is not offered for restore.
- English and Spanish. **Settings** → **Language** switches the whole page at once; Same as the system follows the OS language.
- Ask before sharing anonymous counts and crash reports. Setup asks on the first launch. Sharing stays off until you opt in. See [PRIVACY.md](PRIVACY.md).
- Check GitHub once a day for a newer release, only if you turn that on. It is off by default. See [PRIVACY.md](PRIVACY.md#update-check).
- **Help** in the sidebar: report a bug, request a feature, or open the project and the release notes on GitHub. The app does not post the issue. You review it in the browser and submit it yourself.

The page source is strict TypeScript in `src/`. `npm run build` writes the `static/app.js` the server loads. Node is not required to run the server. Node 22 or newer is required to typecheck and rebuild that file.

### Screenshots

<figure>
  <img alt="Crates view with an example library" src="docs/images/screenshot-home.png" width="100%">
  <figcaption>Example data. Crates.</figcaption>
</figure>

<figure>
  <img alt="Snapshots view: reviewing a restore before anything is written" src="docs/images/screenshot-backups.png" width="100%">
  <figcaption>Example data. Snapshots, reviewing a restore before anything is written. The Serato 4.1.0 (build 4.1.0.1) line is the test fixture, not a detected install.</figcaption>
</figure>

<figure>
  <img alt="Prepare space for gig prep" src="docs/images/screenshot-gig-prep.png" width="100%">
  <figcaption>Example data. Prepare.</figcaption>
</figure>

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" type="image/svg+xml" srcset="docs/images/architecture-dark.svg">
  <source media="(prefers-color-scheme: dark)" type="image/png" srcset="docs/images/architecture-dark.png">
  <source type="image/svg+xml" srcset="docs/images/architecture-light.svg">
  <img alt="The UI (static/app.js) talks over HTTP to server.py on 127.0.0.1. The safe-write layer (library.py, files.py, tags.py, snapshot_frames.py, snapshots.py, serato_web/completeness.py) writes the _Serato_ folder on every drive and saves to the snapshot store first." src="docs/images/architecture-light.png" width="100%">
</picture>

`desktop.py` opens a native window titled crateCraft. The window uses the system web view: WebView2 on Windows, WKWebView on macOS, and WebKitGTK or Qt WebKit on Linux. Chromium is not bundled. Color and type tokens live in `static/tokens.css`. The code reference is [docs/architecture.md](docs/architecture.md).

## Run from source

Quit Serato DJ Pro before a write.

```bash
python3 server.py
```

A run from source (not a frozen release build) opens a temporary copy of a fixture library, not your Serato library. Build that fixture once with `python3 scripts/make_dev_library.py` (it writes `.dev-library/master.sqlite`, which git ignores), or set `CRATECRAFT_FIXTURE_LIBRARY` to another copy. A missing fixture stops the run; it never falls back to the real library. To open the real Serato library from source, set `CRATECRAFT_ALLOW_REAL=1` or pass `--allow-real`, for example `CRATECRAFT_ALLOW_REAL=1 python3 server.py`. The same rule covers `desktop.py` from a checkout, each module's CLI, and the test suite. CI and cloud agents never set it. The released app keeps the usual library discovery.

Open `http://127.0.0.1:8765`. The server uses the Python standard library. On macOS the library is `~/Library/Application Support/Serato/Library/master.sqlite`. On Windows it is `%LOCALAPPDATA%\Serato\Library\master.sqlite`. Stop the server with Ctrl-C.

In VS Code, press F5. That launch runs `server.py`. Choose **Python: Run desktop.py** to debug the native window with `.venv`.

### Desktop app

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python desktop.py
```

The app binds `127.0.0.1` on a free port and opens a window titled crateCraft. Close the window to quit. A second launch focuses that window. On Windows, use `.venv\Scripts\python`, and install the WebView2 runtime when Windows does not already have it. On macOS, also install `requirements-macos.txt` in that environment so WKWebView can load. On Linux, install WebKitGTK (GTK 3 and WebKit2), or Qt WebKit without Qt WebEngine. `CRATECRAFT_NO_WINDOW=1` or `--no-window` skips the window.

A local unsigned build of the current operating system:

```bash
.venv/bin/pip install -r requirements-build.txt
.venv/bin/python -m PyInstaller crateCraft.spec
```

Release disk images and the Windows installer come from GitHub Actions, not from this command.

## Tests

```bash
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -t . -v
```

The suite imports `sentry-sdk` and `posthog`. It builds a temporary database. It does not open the live Serato library.

CI runs that discovery with `python` in [`.github/workflows/ci.yml`](.github/workflows/ci.yml): Ubuntu on Python 3.12 and 3.14, and Windows on Python 3.12. The Windows job also runs `python scripts/release_bundle.py check-tag` under bash with `RELEASE_TAG` set to `v0.0.0`.

## Supported versions

| | |
| --- | --- |
| App | `app_config.APP_VERSION` is the string `GET /api/version` returns. Settings → About and Help show that string. About also shows **Your library never leaves your machine**. A release build stamps the tag into `_version.py`. Latest GitHub Release: v0.1.1. |
| Python | 3.12 and 3.14 on Ubuntu CI. 3.12 on Windows CI. Frozen builds embed 3.12. |
| OS | macOS and Windows for the app. Linux runs the test suite and is not a published build. |
| Serato | Serato DJ Pro. The newest `_Serato_/Logs` session log can name Serato 4 or Serato 5. A missing log folder uses the installed app version. Writes and restores run when the version is a dotted number below 5, and on probed Serato 5.0.0, 5.1.0, and 5.2.0 when Protect Library is off. Serato 5.1.0 and 5.2.0 also stay read-only when the library schema is not the probed `user_version` 203. Serato 5 can be snapshotted and read. Protect Library on or unread keeps writes off. Lucid beatgrid storage is not parsed. An unknown installed version blocks writes even when a session log names Serato 4. |

## Guides

- [Panic page](docs/panic.md). Red tracks, missing crates, a drive that will not mount, or a library that looks wrong after a Serato update. Restore in the app is **Backups**, then **Review restore**.
- [Is my library safe?](docs/is-my-library-safe.md). Snapshots, restore, undo, and the outside-change watcher. The gig check is in the app. The pictures are example layouts.
- [Moving between Serato and Rekordbox](docs/coming-from-rekordbox.md). What the export keeps.
- [User guide](docs/index.md). The rest of the app.

## More

The user guide is [docs/index.md](docs/index.md) and [the published site](https://mookiejones.github.io/crateCraft/). Contributing is [CONTRIBUTING.md](CONTRIBUTING.md). Security reports are [SECURITY.md](SECURITY.md). Actions and releases are [docs/github.md](docs/github.md). The roadmap is the [Serato Tools Roadmap](https://github.com/users/mookiejones/projects/3).

This repository has no `LICENSE` file. GitHub reports the license as not specified. Third-party license notes, including the GCC Runtime Library Exception for `libgfortran` and `libquadmath` inside the NumPy wheel, are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
