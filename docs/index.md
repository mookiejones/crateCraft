# crateCraft

crateCraft is a window on your computer for the Serato DJ Pro library. Browse crates, fix track details, clean up duplicate copies, and move files without sending your music anywhere.

The app talks only to this computer. It is not a website you log in to. Your tracks, crate names, and file paths stay here. **Settings**, then **About**, shows **Your library never leaves your machine**.

The first time you open it, setup finds your library and saves a safety copy before anything can change.

[Quick Start](quick-start.md) is five short steps: Download, Install (Mac and Windows), Open, First backup, Find your music. [Install the app](first-install.md). Read [Safety and backups](guide/safety.md) before the first edit.

![The library window on a sample collection. Crates are on the left. The open track is on the right.](media/crates.png)

## What you can do

- [Browse crates and tracks](guide/crates.md), and make, rename, color, and delete crates. [Cull a crate](guide/cull.md) marks tracks and adds them to a crate named Cull. Files stay.
- [Play a track](guide/playback.md) in the window before you crate or tag it. Playback does not change the file. The server can build a waveform for that track. M4A, AAC, and ALAC use the Mac or Windows audio system, or ffmpeg on Linux when it is already installed. ffmpeg is not included. A 60-minute stereo 44.1 kHz WAV is analyzed in 7.9 seconds and cached beside the app settings.
- [Edit track details](guide/tags.md) that Serato stores in the library. Cue points stay in the audio file.
- Read [History](guide/history.md), open [DJ Wrapped](guide/history.md#dj-wrapped) on [Play stats](guide/history.md#play-stats), mark a track [played tonight](guide/played-tonight.md) so its other versions show the same mark, tag History sessions and flag [venue repeats](guide/venue-repeat.md), [compare crates](guide/crate-compare.md), find [missing files](guide/missing.md), run a [check before a gig](guide/gig-check.md) (including **Tonight crates**, set spacing, and a warning when 10,000 tracks or more may freeze an XDJ-1000MK2), see [cloud-only files](guide/cloud-only.md), run a [stick check](guide/stick-check.md) before you export, [import a stick](guide/import-stick.md) into the library, [snapshot rekordbox stick databases](guide/rekordbox-stick.md), flag [tempo drift](guide/tempo-drift.md), fix a [half or double BPM](guide/bpm-check.md), see which tracks [won't play](guide/wont-play.md) on a CDJ or XDJ, write [lossless copies](guide/lossless-masters.md) of FLAC masters onto a gig stick, save a [USB stick preset](guide/usb-stick-presets.md), [rebuild a stick](guide/rebuild-stick.md) from the last good layout, write a [lost-and-found file](guide/lost-and-found.md) on the gig USB, and [prep for a gig](guide/prep-for-gig.md), compare [playlist drift](guide/playlist-drift.md) on a rekordbox stick, walk a [gig checklist](guide/gig-checklist.md), [roll back Serato](guide/roll-back-serato.md) after a bad update, check [suspect quality](guide/bitrate-check.md), round-trip [spreadsheet tags](guide/sheet-tags.md), reset a [stored gain](guide/gain-changed.md) that is not 0 dB, restore a [key Serato changed](guide/key-changes.md), fill a blank BPM, key, or cues from a [rekordbox collection](guide/carried-tags.md), warn on launch when the [library looks empty or moved](guide/library-guard.md), point a greyed-out Beatport or Beatsource track at a [local file](guide/streaming-repair.md), restore [smart crates that lost their rules](guide/broken-smart.md), turn [Live Update](guide/live-update.md) off for a heavy smart crate, repair [crates Engine DJ cannot see](guide/engine-crates.md), and see [stems](guide/stems.md).
- [Merge duplicate copies](guide/duplicates.md) into the file you want to keep.
- Send tracks to [Prepare](guide/prepare.md).
- [Import and export M3U playlists](guide/playlists.md), and export rekordbox.xml for CDJs. [Moving between Serato and Rekordbox](coming-from-rekordbox.md) lists what that file keeps. WAV keys travel in that XML. WAV files are not rewritten.
- [Save related tracks](guide/related.md), and open the live view in the separate listener app while you play.
- [Rename, move, replace, and trash files](guide/files.md) so crates and history follow the file. [Check drive](guide/files.md#check-a-portable-drive) reads a removable Serato drive, from Organize files or under Gig. Nothing is copied or deleted. **Review stick cues** lists cues that are only on the stick and writes nothing. **Import empty pads** copies those cues into empty pads.
- [Keep hash-checked snapshots and restore one](guide/safety.md#snapshots), including crates on each drive and the cue data stored in audio files. A restored crate file is also written into the library database, so Serato 4 and 5 do not delete it on the next launch. The music itself is not copied into the snapshot. **Music files** on Backups copies the audio to a second drive. [**Backup Mac**](guide/backup-mac.md) on Backups sends selected crates and their music to a paired computer on the local network. The copy stays staged until that computer adds it. [**Backup laptop**](guide/backup-laptop.md) copies this Mac to a backup drive and then onto the other Mac, one way, after a preview. The two libraries are not kept in sync. **Gig Lock** in Settings queues crate and track edits while gigging. **Your AcoustID key** in Settings is optional and stays on this computer. It is sent only when you confirm a lookup. No audio is uploaded. There is no paid plan. Preview then Apply from Backups after Serato is closed and Gig Lock is off. A conflict keeps both as a named crate. Each applied change can be undone for 30 days. **Batch** on Backups queues tracks and crates from more than one view. Preview shows the first item and writes nothing. Apply adds them to one crate under one snapshot. Undo puts that whole batch back. Quit Serato first. Restore can rewrite the Serato tags (cue points, beatgrid, autotags) inside each audio file, and removes Serato tags the snapshot didn't have. The audio stream is hash-checked before and after; if it would change, the file is left as it was.
- Change [sharing, and open the log](guide/settings.md). [Help](guide/settings.md#help) is beside **Settings**. It shows what a report will include and does not post the issue.
- Use [keyboard shortcuts](guide/shortcuts.md) to play, search, switch views, and move through a list. Defaults match Serato DJ Pro. Change them in **Settings**. **?** opens that list.

Pictures in this guide use a small sample library, not your collection.

## Duplicate merge

The recording below is also on the [Duplicates](guide/duplicates.md) page, where it plays in the page. Select the picture to open the video file. **Use in crates** on Other copies puts a replacement in those crates without merging the library rows.

[![Merge copies dialog. One file is selected to keep, and the plan lists crates and fields.](media/duplicate-merge-poster.jpg)](media/duplicate-merge.mp4)

## If something looks wrong

Start with [Troubleshooting](guide/troubleshooting.md).

The [Panic page](panic.md) covers red tracks, empty crates, a drive that will not mount, and a library that looks different after an update. Restore from the app is **Backups**, then **Review restore**.

[Is my library safe?](is-my-library-safe.md) describes restore, undo, snapshots, and the outside-change watcher. Those work. The [check before a gig](guide/gig-check.md) is in the app.

## For developers

The pages above are the user guide. The code reference, the GitHub setup, and the related-tracks file format stay in the repository and are linked from the **For developers** section of this site. They are not part of the DJ guide.
