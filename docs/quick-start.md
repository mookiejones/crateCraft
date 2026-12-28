# Quick Start

<!-- The logo on the banner is not approved yet. It may change. -->

<picture>
  <source media="(prefers-color-scheme: dark)" type="image/svg+xml" srcset="wiki/images/quickstart-banner-dark.svg">
  <source media="(prefers-color-scheme: dark)" type="image/png" srcset="wiki/images/quickstart-banner-dark.png">
  <source type="image/svg+xml" srcset="wiki/images/quickstart-banner-light.svg">
  <img alt="crateCraft Quick Start. Backups first. Cue points safe. Then go crate digging." src="wiki/images/quickstart-banner-light.png" width="100%">
</picture>

Five moves. Backups first. Cue points safe. Then go crate digging.

![Five Quick Start moves, looping.](wiki/images/quickstart-five-moves.gif)

GitHub Releases is the only download.

## 1 Download

<figure>
  <picture>
    <source media="(prefers-color-scheme: dark)" type="image/svg+xml" srcset="wiki/images/step-1-dark.svg">
    <source media="(prefers-color-scheme: dark)" type="image/png" srcset="wiki/images/step-1-dark.png">
    <source type="image/svg+xml" srcset="wiki/images/step-1-light.svg">
    <img alt="Step 1. A downward arrow into a tray." src="wiki/images/step-1-light.png" width="180">
  </picture>
  <figcaption>1 Download</figcaption>
</figure>

Grab the build for your machine from [GitHub Releases](https://github.com/mookiejones/crateCraft/releases). No store, no Homebrew, and no winget.

| Your deck | File |
| --- | --- |
| Mac, Apple silicon (arm64) | `crateCraft-macos-arm64.dmg` |
| Mac, Intel (x64) | `crateCraft-macos-x64.dmg` |
| Windows installer | `crateCraft-windows-setup.exe` |
| Windows, no installer | `crateCraft-windows.zip` |

`SHA256SUMS` sits on that same release.

The release marked Latest is **v0.1.1**. It attaches `Serato-Library-macos.zip` (Apple silicon) and `Serato-Library-windows.zip`. The pre-release **v1.1.0-rc2** has the disk images, the installer, the portable zip, and `SHA256SUMS`, named `Serato-Library-…` from before the rename.

## 2 Install (Mac and Windows)

<figure>
  <picture>
    <source media="(prefers-color-scheme: dark)" type="image/svg+xml" srcset="wiki/images/step-2-dark.svg">
    <source media="(prefers-color-scheme: dark)" type="image/png" srcset="wiki/images/step-2-dark.png">
    <source type="image/svg+xml" srcset="wiki/images/step-2-light.svg">
    <img alt="Step 2. A pointer chooses Open." src="wiki/images/step-2-light.png" width="180">
  </picture>
  <figcaption>2 Install (Mac and Windows)</figcaption>
</figure>

The builds are unsigned, so the computer complains once. The warning is expected.

On macOS 14 and earlier, right-click the app and choose **Open**.

On macOS 15 and later, open the app once. Then go to **System Settings > Privacy & Security > Open Anyway**.

On Windows, SmartScreen says it protected your PC. Choose **More info**, then **Run anyway**.

The unsigned-app warnings, including Removable Volumes, are in [First install](first-install.md).

## 3 Open

<figure>
  <picture>
    <source media="(prefers-color-scheme: dark)" type="image/svg+xml" srcset="wiki/images/step-3-dark.svg">
    <source media="(prefers-color-scheme: dark)" type="image/png" srcset="wiki/images/step-3-dark.png">
    <source type="image/svg+xml" srcset="wiki/images/step-3-light.svg">
    <img alt="Step 3. A magnifying glass over a record." src="wiki/images/step-3-light.png" width="180">
  </picture>
  <figcaption>3 Open</figcaption>
</figure>

A window titled **crateCraft** opens. It stays on this computer. Close the window to quit. The address bar holds the open view and crate. Refresh and Back restore it.

Choose **Get started**. When the page names your library, choose **Use this library**.

Nothing there yet? Open Serato DJ once, quit it, and choose **Check again**. If the library is already in another folder, choose **Choose a folder**.

**Cancel** leaves the library alone. Setup comes back until you choose **Open my library**.

**Get started**, **Use this library**, and **Take a safety snapshot** are in the app on `main`. They are not in the v0.1.1 download or the v1.1.0-rc2 pre-release.

## 4 First backup

<figure>
  <picture>
    <source media="(prefers-color-scheme: dark)" type="image/svg+xml" srcset="wiki/images/step-4-dark.svg">
    <source media="(prefers-color-scheme: dark)" type="image/png" srcset="wiki/images/step-4-dark.png">
    <source type="image/svg+xml" srcset="wiki/images/step-4-light.svg">
    <img alt="Step 4. A check mark on a record inside a shield." src="wiki/images/step-4-light.png" width="180">
  </picture>
  <figcaption>4 First backup</figcaption>
</figure>

<figure>
  <img alt="Example data. Snapshots, reviewing a restore before anything is written." src="images/screenshot-backups.png" width="100%">
  <figcaption>Backups. Example data.</figcaption>
</figure>

Quit Serato DJ Pro if it is open. Choose **Take a safety snapshot**. This copy is your first Backup.

Cue points live in the audio file. The snapshot keeps those frames with the library and the crates on each drive.

If Serato is still open, the page says **Close Serato DJ to continue**.

**No, don't share** leaves anonymous stats off. **Yes, share** is the other choice. Then choose **Open my library**.

Later, open **Backups**. **Review restore** shows the plan before anything is written. Restore can rewrite the Serato tags (cue points, beatgrid, autotags) inside each audio file, and removes Serato tags the snapshot didn't have. The audio stream is hash-checked before and after; if it would change, the file is left as it was.

## 5 Find your music

<figure>
  <picture>
    <source media="(prefers-color-scheme: dark)" type="image/svg+xml" srcset="wiki/images/step-5-dark.svg">
    <source media="(prefers-color-scheme: dark)" type="image/png" srcset="wiki/images/step-5-dark.png">
    <source type="image/svg+xml" srcset="wiki/images/step-5-light.svg">
    <img alt="Step 5. Two records in a crate." src="wiki/images/step-5-light.png" width="180">
  </picture>
  <figcaption>5 Find your music</figcaption>
</figure>

<figure>
  <img alt="Example data. Crates view with a sample library." src="images/screenshot-home.png" width="100%">
  <figcaption>Crates. Example data.</figcaption>
</figure>

![Crates and Backups in the window.](wiki/images/quickstart-library.gif)

You land in **Crates**. Time to find your music. The space menu reads **Library**, **Video**, **Apple Music**, or **Prepare**.

Use **Search tracks**, then click a tune. The field menu next to search can limit that box to Comments, Grouping, Composer, title, artist, album, genre, or file. To narrow the crate you have open, type a filter in the search: `bpm:120-128` (a range), `bpm:124~3` (124 give or take 3), `bpm:none`, `key:8A`, `key:none`, `mix:8A` (keys that mix with 8A), `missing:yes`, `nokeybpm:yes` (no key or no BPM), `cues:none`, `comments:`, `grouping:`, or `composer:`. Filters and words combine. **More** above the track list holds **Split** and **Save view**. **Split** shows a second crate list beside the first. Alt-click or Shift-click a crate to fill the other pane. **Save view** makes a crate from the tracks in the focused list. Serato DJ Pro must be quit for that write. Cue points show on the right under **Cue points**. Chips jump to each section. They are read from the audio file. Press `/` to jump to that search. Press Ctrl+K (Command+K on a Mac) to find a view, crate, track, or file. **Settings** lists the keys under **Keyboard shortcuts**, including Serato DJ Pro defaults. **Change** remaps a live key. **?** opens that list. Hover a control, or tab to it, and a note names the action and any shortcut it already has.

Double-click a row, press **Enter**, or click **Play**, to hear it. **W** or **Space** plays or pauses. **Alt+E** or **Left**, and **Alt+R** or **Right**, move 5 seconds. After a track loads, the top bar is the deck: a zoomed wave, pads 1–8, **Play**, the title, and the time. Click a pad with a cue to jump. A window narrower than 980px keeps **Play**, the title, a 32px wave, and the time. Playback does not write to the audio file and does not add a history row.

The drawer has five primaries: **Music**, **Organize files**, **Health**, **Backups**, and **Gig**. The space menu sits in the crate list header. Children of the open parent sit in the drawer. Help and Settings stay in the top bar when the rail is mini. After you play a track, the top bar holds the deck: a zoomed wave, pads, Play, the title, and the time. A window narrower than 980px keeps Play, the title, a 32px wave, and the time. The heading at the top of the sheet names the open view and the space. The address bar keeps the open view and crate (`#library/crates` for All tracks). Refresh and the window Back button restore that screen. A hash the app does not know opens Crates. **Music** is Crates, History, Play stats, and Compare crates. **Health** is Overview, Missing files, Duplicates, Stems, Damaged files, Suspect quality, Tag spellings, Lost tags, Spreadsheet tags, Energy, Re-analyze, Audio changed, Gain changed, Key changes, Carried tags, Streaming repair, Broken smart crates, Live Update, and Engine crates. **Gig** is Ready, Check drive, Stick check, Tempo drift, BPM check, FLAC seek tables, Won't play, djay view, Prep for gig, Stale stick, and Playlist drift. Organize files and Backups have no extra children. Overview, Ready, Tempo drift, BPM check, Damaged files, Suspect quality, and Energy show **Scope** for the selected crate, with **All tracks** on that chip to check the whole space. Mini rail leaves crate names next to the list. The desktop **Music** and **Tools** menus list those same destinations, in the same words.**Hot loops** sits beside **Memory cues** in the Rekordbox dialog. It starts off, and it uses a free hot-cue pad.
