# crateCraft

<!-- The logo on the banner is not approved yet. It may change. -->

![crateCraft Quick Start. Backups first. Cue points safe. Then go crate digging.](images/quickstart-banner-light.png)

**Five moves.** Backups first. Cue points safe. Then go crate digging.

Start here: **[Quick Start](Quick-Start)**. One page. Five steps.

1. 📥 Download
2. 💿 Install (Mac and Windows)
3. ▶️ Open
4. 🛡️ First backup
5. 🎧 Find your music

![Five Quick Start moves, looping.](images/quickstart-five-moves.gif)

A window on your computer for the Serato DJ Pro library. Crates, Cue points, and Backups stay on this machine.

- [Install on a Mac](Install-macOS)
- [Install on Windows](Install-Windows)

The long guide is published at <https://mookiejones.github.io/crateCraft/>.

## What you click

**crateCraft** sits in the top bar next to the menu. A chip there starts as **Checking**, then **Serato 4** or **Serato 5**.

The drawer has five primaries: **Music**, **Organize files**, **Health**, **Backups**, and **Gig**. The space menu sits in the crate list header. Children of the open parent sit in the drawer. Help and Settings stay in the top bar when the rail is mini. After you play a track, the top bar holds the deck: a zoomed wave, pads, Play, the title, and the time. A window narrower than 980px keeps Play, the title, a 32px wave, and the time. The heading at the top of the sheet names the open view and the space. The address bar keeps the open view and crate (`#library/crates` for All tracks). Refresh and the window Back button restore that screen. A hash the app does not know opens Crates. **Music** is Crates, History, Play stats, and Compare crates. **Health** is Overview, Missing files, Duplicates, Stems, Damaged files, Suspect quality, Tag spellings, Lost tags, Spreadsheet tags, Energy, Re-analyze, Audio changed, Gain changed, Key changes, Carried tags, Streaming repair, Broken smart crates, Live Update, and Engine crates. **Gig** is Ready, Check drive, Stick check, Tempo drift, BPM check, FLAC seek tables, Won't play, djay view, Prep for gig, Stale stick, and Playlist drift. Organize files and Backups have no extra children. Overview, Ready, Tempo drift, BPM check, Damaged files, Suspect quality, and Energy show **Scope** for the selected crate, with **All tracks** on that chip to check the whole space. Mini rail leaves crate names next to the list. The desktop **Music** and **Tools** menus list those same destinations, in the same words.Double-click a track to play it. After a track loads, the top bar is the deck: a zoomed wave, pads 1–8, **Play**, the title, and the time. Click a pad with a cue to jump. A window narrower than 980px keeps **Play**, the title, a 32px wave, and the time. Playback does not change the file.

The space menu shows **Library**, **Video**, **Apple Music**, and **Prepare**.

**Help** and **Settings** sit on the right of the top bar, even before a track loads. Settings lists the keys under **Keyboard shortcuts**. Defaults match Serato DJ Pro. **Change** remaps a live key. **?** opens that list. Ctrl+K or Command+K finds a view, crate, track, or file. Hover a control, or tab to it, to read what it does. If it has a shortcut, the note shows that key.

**Health** Overview lists tracks that are **Not in a crate** and audio files that were never imported. **Fill review crates** writes **Not in a crate** and **Not in the library** under `_crateCraft generated` only after you confirm. **Not in the library** is an empty crate. The audio is not imported. **Reveal** opens the file. Quit Serato before the fill.

## Cue points and Backups

Cue points live in the audio file. A normal save does not rewrite them.

**Backups** keeps hash-checked copies of the library, the crates on each drive, and the Cue point frames stored in the audio files. The music itself is not copied. **Music files** on that page copies the audio to a second drive. **Backup laptop** copies this Mac to a backup drive and then onto the other Mac, one way, after a preview. **Gig Lock** in Settings queues crate and track edits while you gig; Preview then Apply from Backups after Serato is closed. **Batch** on Backups queues tracks and crates from more than one view. Preview shows the first item and writes nothing. Apply adds them to one crate under one snapshot. Undo puts that whole batch back. Quit Serato first.

Open **Backups**, choose **Review restore**, then **Restore**. Restore can rewrite the Serato tags (cue points, beatgrid, autotags) inside each audio file, and removes Serato tags the snapshot didn't have. The audio stream is hash-checked before and after; if it would change, the file is left as it was.

Quit Serato DJ Pro before a write. On Serato 5.0, Serato 5.1.0, and Serato 5.2.0, writes and restores run when Protect Library is off. A Serato 5.1.0 or 5.2.0 library whose schema does not match the checked version stays read-only.

## One download

GitHub Releases is the only download. There is no Homebrew formula, no winget package, and no other website.

**Rekordbox** can export `rekordbox.xml`. The guide marks that export **PREVIEW**.
