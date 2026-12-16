# Safety and backups

Quit Serato DJ Pro before you change the library. Serato and this app must not write the same database at the same time.

## How you know edits are on

When Serato is open, a notice under the top bar says edits stay off. That notice is hidden when writes are on. The page checks again every few seconds while the window is visible, and **Check again** next to the notice asks right away. After Serato quits, the line updates without a reload. If another reason still blocks writes (for example an unknown Serato version), that reason shows instead of the old open message.

| Notice | What it means |
| --- | --- |
| No notice under the top bar | Saves, crate edits, merges, and file changes are allowed. |
| A sentence that names Serato and says **Edits stay off until it quits.** | Serato still has the library. Buttons that write stay off. Quit Serato, or press **Check again**. |
| **Serato DJ Pro has the library open. Edits stay off until it quits.** | The database is locked. Quit Serato, then press **Check again** (or wait a few seconds). |
| A sentence about Serato version, Protect Library, or a schema mismatch | Serato is quit, but writes stay off for that reason. The notice names it. |

A failed save shows the error in a snackbar at the bottom of the page. An error that could not put a file back names only that file (for example `master.sqlite`) and says to open the local log from **Settings**, or read the operation log on **Backups**. The full path stays in that local log.

Saving a related-track link is the exception. That link is stored beside the app settings, not in Serato's library, so it can be saved while Serato is open. Writing those links into a Serato crate still waits until Serato has quit. [Related tracks](related.md) explains the difference.

## What a save changes

A track field save writes Serato's library database and does not rewrite the audio file. Cue points, loops, flips, and the beatgrid live in the audio file. **Apply** under Cue points writes hot cues 1–8 into Markers2 after a snapshot while Serato is quit. On a Mac, Finder tags, colors, and the quarantine flag stay on that file. If one of those cannot be kept, Apply names it and leaves the file unchanged. Loops and the beatgrid stay view-only. A normal Save track does not write cues.

File changes in the [Files](files.md) view are different. Rename and move carry the audio file, cues included, to a new name or folder, and then update the path in the library. Replace can copy cue points onto the new file when that is safe. Delete moves the audio file to the Trash. Read that page before you use it.

## Snapshots

The first time you finish setup, **Take a safety snapshot** saves a copy of the library data before you change anything. If Serato DJ is open, that step says **Close Serato DJ to continue** and checks again on its own.

The first time a newer crateCraft opens your library, it saves another snapshot before it changes anything, and only while Serato DJ Pro is closed. That snapshot is named `before update to vX`. If Serato is still open, that snapshot is not saved and edits stay off until you quit Serato and open crateCraft again. If that copy cannot be saved, edits stay off. To go back one version, install the previous disk image or the previous Windows installer, then restore that snapshot. Quit Serato DJ Pro first. The newer copy stays on disk until the older app is open. Opening crateCraft does not delete the other copy.

When crateCraft changes the shape of what it writes, it saves a snapshot named `before write format N` before that change, and only while Serato DJ Pro is closed. If that change does not finish, the snapshot stays and edits stay off. Quit Serato DJ Pro, open **Backups**, and restore that snapshot. A later library is not overwritten until you confirm.

**Backups** in the sidebar keeps hash-checked copies of the library database, the crates on each drive (including a drive's `_Serato_` folder and `database V2`), and the Serato cue, beatgrid, and autotag data stored inside MP3, FLAC, M4A, and AIFF files. If Serato DJ Pro is open, **Take a backup** asks you to quit first so today's crates are included. **Continue anyway** still saves the backup from the files on disk, and the page says it may be missing today's crates. **Not now** does not save one. Quit Serato and click **Take a backup** again so the next backup reads the crates Serato writes when it quits. The music itself is not copied. **Prune** on a row moves that snapshot to **Removed items** on Backups for 7 days after a confirm, only when enough verified copies remain (the live library plus other complete snapshots). **Hold** keeps **Prune** from removing that backup until you **Release** and confirm. **Label** names it, up to 80 characters. **Compare** lists crates added, removed, and changed between two backups and writes nothing. A line on Backups says backups on this drive are lost if the drive dies. Keep a copy on another drive. This app does not check Time Machine or APFS snapshots. **Restore** puts it back. **Cancel removal** keeps it. **Remove permanently** waits until the window ends. Unplugged or untrusted drives, and a snapshot whose hash check failed, do not count. Settings **Verified copies before delete** is how many must remain (2 unless you change it). A chip on Crates names the live library and each complete snapshot. **Save the saved key** sits beside **Take a backup** and starts off. When it is on, that backup also stores the AcoustID key saved on this computer. The key stays on this computer. Leave it off to keep the key out of the backup. A row that includes a key says **Includes a saved key**.

Above the list, Backups shows how far your crates are safe, one bar for each backup, and crates a backup still has that the live library does not. **Restore** on that list makes a new crate. It does not replace a crate you still have. If the name is already used, the new crate is called the same name with (restored). Audio files and the cues inside them stay as they are. A drive that is not plugged in is unavailable, not deleted. Open **Review restore**. **Restore** keeps crates and tracks you added after that backup. **Exact rewind** puts the backup back without them.

**Checkpoint** on Backups saves a backup before you open Lexicon, rekordbox, or Engine DJ. Pick the tool, then **Checkpoint**. Automatic checkpoint stays off. A tool that is running is not treated as a write, and seeing a write before it happens is not confirmed. **Changes since checkpoint** lists crates that were renamed, emptied, or added, and tracks that moved. That list does not change the library. **Put back this crate** puts that crate's tracks back and keeps tracks you added after the checkpoint. **Put back all** keeps crate files you added after the checkpoint and puts existing crate files back to the checkpoint. Quit Serato and that tool first. Put back all also stops if Lexicon, rekordbox, or Engine DJ is open. A snapshot is saved before the write, and the files are read back.

**Backup laptop** on the same page copies this Mac onto a drive whose role is backup, then that drive onto the other Mac. It is one way. Preview shows new, changed, and Trash counts, free space on the drive and on this Mac, and `/Users` names that would change. Nothing is copied until you confirm. Quit Serato first. An archive drive is refused. Only files crateCraft itself copied can go to the Trash.

**Music files** on the same page copies library audio to a second drive or NAS. Type the backup folder, then **Preview**. **Copy** writes files that are missing or whose size or hash differs. A same-name file is copied again when the size or hash does not match. Cue points stay in the audio because the copy is byte-for-byte. **Restore to this computer** copies dest files back and skips a laptop file that is newer. **Make crate** saves tracks that exist only on this laptop. **Relink missing** points missing rows at dest files. Dest cannot be the Serato folder, the Serato library, or a music folder.

**Protect BPM**, **Protect key**, and **Protect cues** in Settings keep those values when a save or a duplicate merge would change them. Turn a switch off when you want that field to change. **Gig Lock** in Settings queues crate and track edits while you gig. The list sits on Backups. **Preview**, then **Apply**, after Serato is closed and Gig Lock is off. If Serato also changed that crate, both copies stay: the live crate as Serato left it, and a sibling named from crateCraft with the day and time. Each applied change can be undone for 30 days.

**Batch** on Backups queues tracks and crates from more than one view. Preview shows the first item and writes nothing. Apply adds them to one crate under one snapshot. Undo puts that whole batch back. Quit Serato first.

**Salvage** on Backups rebuilds a damaged database V2 or .crate from the records that still read and from the newest backup whose track list starts with those records. Analyze and Preview write nothing. Replace asks you to confirm, saves a snapshot, and swaps the file only after the rebuild checks out. Quit Serato first. Undo puts that snapshot back. A file outside a `_Serato_` folder is refused.

Quit Serato DJ Pro before you restore. If Serato DJ is still running, restore stops and the page tells you to quit it first. That check runs again before the database, the crates, and the audio files are replaced. Restore can rewrite the Serato tags (cue points, beatgrid, autotags) inside each audio file, and removes Serato tags the snapshot didn't have. The audio stream is hash-checked before and after; if it would change, the file is left as it was. **Review restore** on a snapshot row shows what would change: crates, tracks in a crate, deleted crates, and the cue and beatgrid differences for each file. When this snapshot came from a crateCraft write, **What changed** names the files that write touched. A cue change names the file and, for a pad that would change, the time and name before and after. It also lists crate files the library database has not heard of. Serato 4 and 5 delete those files the next time Serato opens. Restore writes them into the library as well as putting the files back, so the crates are still there after that launch. If the library has no Serato Library space, those files are put back but not registered, and the plan says Serato may remove them on the next launch. A crate file whose snapshot copy could not be read is listed as skipped and is not registered. The rest of the restore still finishes. Nothing is written until you confirm. The plan says how many later crates and tracks will be kept. It also says how many of this backup's tracks are already in this library. If none are, restore waits until you confirm again. The page says: This backup looks like it's from a different library or drive. If fewer than one in a hundred are here, the page shows the counts and restore can continue. That comparison changes nothing. **Restore** keeps them. A time that cannot be read is kept, and the plan says kept, could not tell. **Exact rewind** is a separate button and names what it removes. Cue edits live in the audio files, and the plan does not say they were kept. Checkboxes choose **Library database**, **Drive crates**, and **Cues and beatgrids**. **Saved key** appears only when that backup has one. Choosing none does not restore. Restoring only the saved key leaves the library as it is. After a restore that writes a receipt, the page asks what was missing. **View receipt** names the parts and whether the read-back matched. It does not show the key. **Dismiss** closes without saving a note. **Save note** keeps the note on this computer. The database is not written while Serato is running. Confirm saves a new snapshot first, so the restore can be undone from the list. While it runs, Restore shows a spinner and progress, and **Cancel** stops it before the files are replaced. A toast names success, skipped crate files, a failure, or a cancel, with **Undo** and **View details**. The AppBar tray lists that write on every page. If the app stops in the middle of a restore, the next time it opens it puts that saved snapshot back. After a restore writes the files, it checks them against the snapshot. When no crate was registered, the database files must match the snapshot byte for byte. When crates were registered, the library rows must be the snapshot's rows plus those crates. If they do not match, it puts the saved snapshot back. The Snapshots page lists each edit and each restore, including one that could not be put back. That line is not shown as a success.

A drive that is not plugged in is shown as unavailable. Its crates and tracks stay in the snapshot. They are not treated as deleted, and a restore does not remove them.

Health, Gig, and other read-only checks copy the library first, so they do not change the Serato folder and do not trip that notice. If something else changes the Serato folder while this app is open, including Lexicon, the app saves a snapshot after that change and offers **Review undo**. That restore puts back the previous snapshot. It cannot put back a copy from before the other program wrote, because that moment was not captured. A crate or track save also stops when the library files changed on disk after they were loaded. The page asks **Write anyway?** Confirm retries the same save. Cancel leaves the library as it is. The log names Lexicon when a Lexicon process is running, or when Lexicon's own folder was updated at the same time. The app does not open files inside `_Serato_/Lexicon/` or `_Serato_/Export Backups/`, and it does not include them in a snapshot or a restore.

When Serato analyzes Spotify tracks, the banner says how many. BPM, key, beatgrid, and waveform stay out of Review restore until Include Spotify analysis is checked. A cue or crate change in the same moment stays listed. The app does not undo that analysis by itself. It does not call Lexicon the writer of those Spotify tracks. Review undo still puts the whole previous snapshot back, including analysis this list hid.

Each snapshot records the Serato version and build when those can be read from the app. On a Mac that is the app bundle. On Windows it is the Serato DJ program under Program Files, or the registry. If Serato's version or build changes, one new snapshot is saved of the library as it is then. If the version cannot be read, or it is not a plain number such as `4.1.0`, the snapshot says unknown and is still saved, and writes and restores stay off until a version can be read. An unreadable preferences file is treated the same way.

## Serato 5

On Serato 5.0, Serato 5.1.0, and Serato 5.2.0, writes and restores run when Protect Library is off. A Serato 5.1.0 or 5.2.0 library whose schema does not match the checked version stays read-only. The status line says why if they stay off. Under that line, **Library generation** says Serato 4, Serato 5, or Version unknown, and opens a note that says whether that came from the newest session log in `_Serato_/Logs`, from the installed Serato, or because no log was found. A log that does not name a dotted version is treated as unknown, and writes stay off. If the installed Serato version cannot be read, a session log does not turn writes back on. A missing Logs folder leaves the installed version in place.

Protect Library is read from the Mac preferences key `library_protect`. On means it is set. Off means it is cleared. If the preference cannot be read, it is treated as unknown. On and unknown block writes and restores. Off allows crate and database writes through the same check-and-rollback path as Serato 4. Lucid and Flexible beatgrid storage still has no confirmed file layout, so this app does not parse or write those bytes. Snapshots can still be taken and read. Serato 5.0 still keeps crates in `database V2` inside `_Serato_`, and those files are included in the snapshot. Protect Library does not lock that file; the block is the preference, not a file lock.

## Automatic backups

A library edit does not add a `Backups` folder beside `master.sqlite`. The app keeps the pre-write copy in its own data folder, checks the edit, and puts that copy back when the check fails. When a crate edit also updates a drive's crate file, that file is in the same pre-write copy. If the library check fails, the drive file is put back too. If only the drive file fails, the library save stays and a notice names that drive.

After the save is committed, the app reads a copy of the database, including a `-wal` file when one is present. It does not open the live database for that check. If the rows or the file hashes are not the change you asked for, the app puts the pre-write copy back and checks those hashes. That copy, the write journal, and the operation note are kept in this app's data folder, not in Serato's library folder. Serato 5 uses that same rollback when Protect Library is off. If the copy cannot be saved because the disk is full, the save does not run. The Snapshots page lists each of these notes.

1. Quit Serato DJ Pro.
2. Open crateCraft.
3. Make one small edit you can stand to keep, if you want a fresh copy before a larger change.
4. Close crateCraft.
5. Open it again before the larger change.

The copy is a folder next to `master.sqlite`:

`Library/Backups/serato-web-YYYYMMDD-HHMMSS`

`YYYYMMDD` is the date. `HHMMSS` is the time on this computer. When a folder for that same second already exists, the name ends with `-02`, then `-03`, up through `-99`. A later number is a later copy from that second. Sorting the folder names keeps them in the order they were made. The folder contains `master.sqlite`. It also contains `root.sqlite` when that file was beside the library. When a drive is connected, it also contains a `drives` folder. Each drive has its own directory there, and that directory has only that drive's `_Serato_` crates and `database V2`. An unplugged drive is named in `drives.json` and is not copied. A drive that is plugged in later is copied the next time the library is saved. The copy stays on this computer. Nothing is written on the external drive. If there is not enough disk space, the copy is refused and the library is not changed. A finished folder also contains a file named `COMPLETE`. That file is JSON. It lists a SHA-256 hash for every other file in the folder. A restore of this folder is checked against those hashes.

Do not restore a folder whose name ends with `-failed` or `-failed-` and digits, such as `-failed-02` or `-failed-100` (any capitalization). Do not restore a hidden folder whose name ends with `.partial`. Do not restore a folder that contains a file named `INCOMPLETE`. Those copies did not finish. Leave them where they are.

An older folder that has `master.sqlite` but no `COMPLETE` file is **legacy, unverified**. The snapshot list does not offer it. A restore pointed at that folder checks `master.sqlite` on a copy first and stops unless that check is exactly ok.

A file change in the Files view copies the database first as well. During the change, the app also writes `Library/Backups/file-ops-journal.json`. That file is removed when the change finishes. Leave it alone.

The backup is the database and the drive's `_Serato_` crates, not your audio. A backup does not contain your music files. `Recording`, `DJ Sessions`, `Export Backups`, and `Lexicon` are not included.

## Restore an older database copy by hand

The snapshot list is the restore to use. The steps below are only for a `serato-web-` folder made by the first save in a session. Restoring that folder replaces the live library database with an older copy. Tracks you added after that copy are not in it. Cue points inside audio files are not in that folder.

1. Quit Serato DJ Pro.
2. Quit crateCraft. Close the window.
3. Open the [library folder](install.md#where-serato-keeps-the-library).
4. Open `Backups`.
5. Open a `serato-web-` folder that contains `COMPLETE`. A suffix `-02` through `-99` is a later copy from that same second. Skip a name that ends with `-failed` or `-failed-` and digits (any capitalization), a hidden name that ends with `.partial`, and a folder that contains `INCOMPLETE`. An older folder with no `COMPLETE` file is legacy, unverified. Do not use it unless you mean to, and stop if its check does not come back ok.
6. Copy the current `master.sqlite` to a different folder, so you still have it.
7. If `root.sqlite` is in the library folder, copy that file aside too.
8. Copy `master.sqlite` from the backup folder into the library folder. Replace the current file.
9. If the backup folder contains `root.sqlite`, copy that file into the library folder the same way.
10. Open Serato DJ Pro and check the crates.

Use `master.sqlite` and `root.sqlite` from the same backup folder. The two files are a pair.

## Before you merge or delete files

Read the review in the dialog. **Cancel** writes nothing. The Trash options are off until you turn them on. A duplicate merge moves files to the crateCraft trash on Backups for 7 days. Restore them from **Removed items**. They are not deleted forever until that window ends, and a file another DJ app still uses is not removed. Organize files still uses the Trash on a Mac, or the Recycle Bin on Windows.

## Edits checked against Serato

Adding a track to a crate, renaming a crate, and deleting a crate are each checked against what Serato shows after the same edit, before that kind of edit is turned on. An edit that has not been checked, or that does not match, stays off, and the message names it and the fields that differ. Reordering tracks in a crate is not offered yet for that reason. The checks so far come from published notes about the Serato format, not from a capture of Serato DJ itself.

