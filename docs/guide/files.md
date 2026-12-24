# Organize files

**Organize files** browses folders on this computer. Rename, move, replace, and delete update Serato's library so crates, history, and Prepare stay on the track. Cue points stay inside the audio file.

The note under the view buttons says **Files on disk. Cue points stay in the audio file. Crates follow the path.**

![The Files view in a sample Music folder. Both files are marked In library. Rename, move, replace, and delete sit along the bottom.](../media/files.png)

The path in the picture is the sample computer's Music folder. Yours will be a folder on your computer. The buttons stay off until you tick a file. **Move this folder** moves the folder in the path line, so it does not need a tick.

!!! note "Files and version 0.1.1"
    Files was added after release v0.1.1. [Install](install.md) explains which download includes it.

Quit Serato DJ Pro before any of these actions. The buttons stay off while Serato has the library. [Safety and backups](safety.md) covers the backup that runs before the first write. A file change copies the database again before it touches a file.

## Browse

1. Click **Organize files**.
2. The first screen lists the music folders Serato uses. The name is the folder or volume, such as **Music**. When two folders share that name, the parent is added, such as **Music (GIGDRIVE)**. The path sits underneath the name. A drive is not listed again when one of those folders is already on it. A folder whose drive is unmounted is greyed out, says **Drive not connected**, and does not open. **Refresh** reads the drives again after you plug one in. **Browse elsewhere…** still cannot open the computer, `/Volumes`, or a bare drive.
3. Click a name to open it. The path line starts at that name. **Up** does not go above it.
4. Click a folder name to open it. The button reads **Open** plus the folder name.
5. Click **Up** to go to the parent folder, until you are back at the music folder.
6. Click **Refresh** to read the folder again.

**Search files** is on that bar. Type a name to look through the folder you have open, including folders inside it. A few letters are enough. The path sits beside the name. Clearing the field shows the folder again. **Browse elsewhere…** is the small link at the end of that bar. It is not the first thing you see. It opens the rest of the computer. **Music folders** in that same place comes back.

If Serato has no music folders yet, the page says **No music folders yet** and offers **Run setup**.

Files have a checkbox. A file that is in the library shows **In library**. A shortcut is labeled **shortcut** and cannot be selected. Folders are listed before files. A long folder still scrolls to the last name.

The line at the bottom of the rail counts the files in the folder, or the music folders on the first screen.

## Check a portable drive

**Check drive** is on the first Organize files screen, beside a removable folder that has a Serato library, and under **Gig**. **Music** on the internal disk does not get the button. A folder you have already opened does not get it either. The check reads the drive that folder sits on, including the `_Serato_` folder at the top of the drive. It does not write. A drive that is not plugged in is named. It is not treated as a missing file and it is not deleted.

1. Click **Organize files**, or click **Gig** in the drawer, then **Check drive**.
2. On Organize files, on a row such as **Music (GIGDRIVE)**, click **Check drive**. Under **Gig**, pick a connected drive that has a `_Serato_` folder.
3. The note says **This only reads the drive. Nothing is copied or deleted.** While the check runs, the line says **Checking this drive.** On Organize files the title is **Portable drive**. Under **Gig**, pick the drive at the top; problems sit in a table whose **Problem** column names the fault.
4. Read the result. On Organize files, **Close** leaves the dialog. Nothing was copied or deleted.

**Stick check**, under **Gig** and on Crates before **Export**, times a sample of tracks and reads those bytes again. It also shows the partition map, the file system, and free space. A red line means the stick is slow or failing. It does not format the drive, including a drive that holds a Time Machine backup or a `_Serato_` folder. [Stick check](stick-check.md) is the full page.

| What you see | Meaning |
| --- | --- |
| **Ready to leave the laptop.** | Nothing needs fixing. The next line can say **Every crate track on GIGDRIVE is on this drive.** A drive with no crates says **This drive has no crates.** |
| **Not ready. Fix these on the laptop first.** | Fix the list on the laptop, then copy the files to the drive. The next line counts them, such as **12 of 40 tracks are not on this drive.** |
| **This drive is not connected. Nothing was deleted.** | The drive is unplugged. The row can also say **Drive not connected**. Plug it in and click **Refresh**, then **Check drive** again. |
| **This drive could not be read.** | The check could not read that drive. |
| **This drive could not be checked.** | The page could not reach the check. |

The list under that line names each problem. Fix it on the laptop. The check does not rename, copy, or delete the file.

| Label | What to do |
| --- | --- |
| **Not on this drive** | The track is on the laptop. Copy it onto the drive. |
| **Missing** | The file was not on the drive and was not found on this computer. Restore it on the laptop, then copy it. |
| **Smart Crate** | The check names a smart crate because its rules do not resolve on the drive. **Copy smart crates** writes the rules and the current tracks. On the other computer, click **Restore smart crates**, then **Restore**. |
| **Unsafe name** | The name is not safe on a Windows drive. Rename it on the laptop, then copy it. |
| **Path too long** | Shorten the name on the laptop, then copy it. |
| **File too large** | The file is over 4 GB on a FAT drive. Shorten it on the laptop, or use an exFAT drive, then copy it again. |

**Review stick cues** and **Import empty pads** sit under that report, on Organize files and under Gig. Review lists cues that are on the stick and not in the library. It writes nothing. Import copies those cues into empty pads only. A cue you already have stays. The stick file is not changed. An unplugged drive stays named. It is not a missing file. The check above still only reads the drive.

## Rekordbox stick databases

**Rekordbox stick databases** sits under **Check drive**. Snapshot copies `export.pdb`, `exportExt.pdb`, `exportLibrary.db`, and `exportSyncCore.db`. Restore deletes the sync file, then puts back the export files the snapshot saved. Audio files are not copied or restored by this path. See [Rekordbox stick databases](rekordbox-stick.md).

## Clone to a second USB

**Clone to a second USB** sits under **Check drive**. It clones the chosen stick onto a second USB, or copies ticked crates or playlists. Preview first. Clone and Copy stay off until that preview. The source stick is never written. The laptop library is not changed. A target that already holds a different library needs a separate confirm, and that target is snapshotted before the write. A selective copy writes the source stick's rewritten database, so tracks that stay on the target can drop out of that database until undo. Each copied file is hash-checked. **Undo clone** previews first and keeps a file added after the clone.

## Back up this stick

**Back up this stick** sits under **Check drive**. It copies the stick's music and `_Serato_` folder to another drive or a mounted disk image. The source stick is never written. This is not **Music files** on Backups (that mirrors the laptop library).

1. Click **Gig**, then **Check drive**, and pick the stick.
2. The line shows the last backup for that stick, or **Not backed up yet**. A stick whose Serato database is older than the tracks on it shows that warning. The warning stays after a verified copy.
3. Type a backup folder on another drive or a mounted disk image. When a backup is already remembered, that folder is filled in.
4. Click **Preview**.
5. Click **Back up**. Each file is hash-checked. A failed verify is shown and the stick is not marked backed up.
6. The line remembers **Last backed up to … on …** for that stick.

Dest cannot be the source stick, the same disk as the stick, a `_Serato_` folder, or the Serato library. A later run skips a file only when the size and the SHA-256 match. On a FAT or exFAT stick, a clock difference of up to 2 seconds still counts as the same file when the hash matches. Different bytes are copied again. A name that is the same letters, with the accents composed or split, counts as that same file, and a changed file replaces the copy already there. If a folder cannot be read, the line says so and the stick is not marked backed up.

## Copy smart crates to the drive

Quit Serato DJ Pro first.

1. Click **Gig**, then **Check drive**, and pick the drive.
2. Click **Copy smart crates**.
3. A file that already uses that name stays. **Replace on drive** writes over it.

On the other computer:

1. Click **Gig**, then **Check drive**, and pick the same drive.
2. Click **Restore smart crates**.
3. Read the preview. Click **Restore**.

A rule that cannot be rebuilt becomes a normal crate. The preview names it. An existing smart crate in this library stays until you confirm. **Check drive** itself still only reads. The same buttons are in the Portable drive dialog on Organize files.

## Read the review first

Every change opens **Review this change** as a centered dialog over the folder list. The dialog says **Nothing is changed until you confirm.**

The list shows the old path, an arrow, and the new path or **Trash**. Library tracks also name their crates.

| Action | How the review starts | Button that writes |
| --- | --- | --- |
| Rename | Type the name, then click **Review** | **Confirm** |
| Rename from tags | The plan loads by itself | **Confirm**, or **Run 5-item sample** when more than five files will change |
| Replace | Type the new path, then click **Review** | **Confirm** |
| Move | The plan loads by itself | **Confirm**, or **Run 5-item sample** when more than five files will change |
| Delete | The plan loads by itself | **Move to Trash** |

**Confirm** stays off until the plan is accepted. **Cancel** closes the dialog. Before a sample, nothing is written. After a sample, **Cancel** leaves those files. **Restore sample** puts them back, and asks again if the library changed after the sample.

**Rename from tags**, **Move to folder**, and **Move this folder** write five files first when more than five would change. Read the receipt. **Accept full run** writes the rest. Five files or fewer still use **Confirm** once. **Rename** one file, **Upgrade file (keep cues)**, and **Delete** still confirm once.

**Leave folder alone** on the folder toolbar keeps that folder out of those bulk changes, including the sample. The receipt lists it as **Left alone**. A folder with no tracks is listed the same way and stays put. **Leave crate alone** under **More** does the same for a crate.

If Serato is open, the dialog shows the same status line as the rail and does not save.

## Rename one file

1. Tick one file.
2. Click **Rename**.
3. Edit **New name**. Keep the extension, such as `.mp3`, unless you mean to change it.
4. Click **Review**.
5. Read the plan. It says how many files will be renamed and that library tracks keep their crates.
6. Click **Confirm**.

Rename one file at a time. The new name stays in the same folder. A name cannot contain a slash or a backslash. The names `.` and `..` are refused. If another file already has that name, nothing is renamed.

A missing file cannot be renamed on its own.

## Rename from tags

Rename many files to **Artist - Title** plus the extension, in the same folder. Library tags are used first. File tags fill a blank artist or title. Crates, history, and Prepare follow the new path. Cue points stay inside the audio file.

From **Organize files**:

1. Tick one or more files.
2. Click **Rename from tags**.
3. Read the plan. Skipped files stay listed. They are not renamed.
4. Click **Confirm**. When more than five files will change, the button reads **Run 5-item sample**. Read the receipt, then click **Accept full run**.

From a crate:

1. Select a normal crate. Smart Crates and All tracks stay off.
2. Click **Rename from tags**.
3. Read the plan.
4. Click **Confirm**. When more than five files will change, the button reads **Run 5-item sample**. Read the receipt, then click **Accept full run**.

A file already named that way, a missing artist and title, a name that is already taken, a shortcut, a missing file, and a file that is not in the library are skipped. The rest of the batch still runs. A slash in a tag becomes a space. Quit Serato DJ Pro first.

## Move files to a folder

1. Tick one or more files.
2. Click **Move to folder**.
3. The page says **Choose the destination folder. Then confirm the move.**
4. Open the destination folder.
5. Click **Move here**.
6. Read the plan.
7. Click **Confirm**. When more than five files will change, the button reads **Run 5-item sample**. Read the receipt, then click **Accept full run**.

**Cancel** next to **Move here** leaves the files where they are.

A move to another drive copies the file, checks the size, then removes the original. Crates stay on the library track. Saved related-track links follow the new path. [Related tracks](related.md) explains those links.

A missing file cannot be moved on its own.

## Move the folder you are in

**Move this folder** moves the folder in the path line, not a ticked file.

1. Open the folder you want to move.
2. Click **Move this folder**.
3. Browse to the destination. Do not open a folder inside the one you are moving.
4. Click **Move here**.
5. Read the plan. It counts the library tracks that keep their crates.
6. Click **Confirm**. When more than five files will change, the button reads **Run 5-item sample**. Read the receipt, then click **Accept full run**.

The home folder, a whole drive, the library folder, and a folder of backups cannot be moved. A folder cannot be moved into itself. Paths for missing tracks inside the folder are still updated.

## Replace a file

Replace points one library track at a different audio file. Crates, history, and the other library fields stay on that track. The old file stays on disk.

1. Tick one file that is **In library**.
2. Click **Upgrade file (keep cues)**.
3. In **New file**, type the full path of the replacement.
4. Click **Review**.
5. Read the plan and the cue note.
6. Click **Confirm**.

Cue points are copied only when that is safe. The dialog tells you which case you are in.

| What the dialog says | What it means |
| --- | --- |
| **Cue points will be copied onto the new file.** | The new file can take Serato's markers. After you confirm, they are copied. |
| **Cue points were copied onto the new file.** | The copy finished. |
| **The new file already has Serato cue points, so they were left as they are.** | The new file keeps its own cues. |
| **The old file has no Serato cue points to copy.** | There was nothing to copy. |
| **The old file is not on disk, so its cue points were not copied.** | The old path has no file to read. |
| **Cue points stay on the old file. This file type cannot take a Serato tag safely.** | The new file was not rewritten. Your cues are still on the old file, which is still on disk. |
| **Cue points could not be copied. The new file was left unchanged.** | The copy failed. The new file was not given a partial tag. |

A plain MP3 can take the markers. Many other kinds of file cannot. When the dialog says the cues stay on the old file, keep that file until you have checked the new one in Serato.

## Delete

Delete removes the track from the library and its crates, and moves the audio file to the Trash. A duplicate-group delete (same title, artist, and length) is refused when fewer than **Verified copies before delete** remain. A unique file delete is not gated that way.

1. Tick one or more files. Do not tick a folder. Folders stay.
2. Click **Delete**.
3. Read the plan. It says the file will move to the Trash and leave the library and its crates.
4. Click **Move to Trash**.

On a Mac, the file goes to the Trash. On Windows, it goes to the Recycle Bin. The button still says **Move to Trash**. Open the Trash or the Recycle Bin to put the file back. The library row is already removed. Restore a [backup](safety.md#restore-an-older-database-copy-by-hand) if you need the library row back as well.

A missing library file can be removed from the library. Nothing is put in the Trash, because the file is not on disk.

Shortcuts are left alone.

## When one file in a batch cannot be moved

That file stays where it is. The list above the file list names the file, the write that was attempted, and the reason. The other files in the batch still finish. **Retry** tries that file again. **Restore** puts the save from before the batch back, including files that finished. If the library changed after that save, Restore asks you to confirm before it overwrites that later change.

## What the app will not change

These are refused before anything is written:

- `master.sqlite`, `root.sqlite`, and the files beside the database that Serato uses while it is open.
- Anything inside `Library/Backups`.
- A shortcut.
- A rename or a move onto a name that is already taken. The whole batch is refused.
- The library folder, your home folder, or a disk root, when the action is **Move this folder**.

## If a change is interrupted

Closing the app in the middle of a file change leaves a journal at `Library/Backups/file-ops-journal.json`.

1. Quit Serato DJ Pro.
2. Open crateCraft again.

The app finishes the change or puts the files back. If the journal and the library do not match, the next save is refused. The message is **An interrupted file change does not match the library. Restore the copy in Library/Backups.** Follow [Restore a backup](safety.md#restore-an-older-database-copy-by-hand). Do not delete the journal by hand before you restore.
