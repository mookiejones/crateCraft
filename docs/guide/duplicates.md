# Duplicates

**Duplicates** lists tracks that share a title, artist, and length within 4 seconds. The note says **Same title, artist, and length within 4 seconds. Select a copy, then merge the others into it.**

![The Duplicates view. Two sample tracks share a title, artist, and length, and Merge copies is in the left rail.](../media/duplicates.png)

Empty titles and empty artists are left out of the groups. A track more than 4 seconds longer or shorter is not the same recording.

A file that rekordbox, Engine DJ, Traktor, VirtualDJ, or djay still uses is not moved to the Trash. Turn Trash off to merge the library rows and keep that file. The kept copy still joins the crates. Merge is refused while one of those apps is open.

Open a track to see **Other copies**. Each line shows the file, the bitrate, the play count, and the crates. A missing copy says **missing**. Click a file name to open that copy. **Use in crates** puts that file in every crate the open track is in, at the same position. Both files can stay. **Merge copies** folds the group into one library row and can move the other files to the Trash.

While the scan is running, the list says **Reading duplicates**.

!!! note "Merge copies and version 0.1.1"
    The Duplicates list is in release v0.1.1. The **Merge copies** button was added after that release. [Install](install.md) explains which download includes it.

## Watch a merge

The recording has no sound. It is about 28 seconds. It shows three copies of one track, the plan for keeping `same-a.mp3`, and the library after the other two copies leave. The Trash box stays off, so the audio files stay on disk.

<video controls preload="metadata" playsinline width="960" poster="../media/duplicate-merge-poster.jpg">
  <source src="../media/duplicate-merge.mp4" type="video/mp4">
  <a href="../media/duplicate-merge.mp4">Play the duplicate merge recording</a>.
</video>

[Play the recording](../media/duplicate-merge.mp4) if the player above does not start.

## Merge copies

Quit Serato first. The **Merge copies** button stays off while Serato has the library. You can still open the dialog from a track only when edits are allowed.

1. Click **Health** in the drawer, then **Duplicates**.
2. Select the copy you want to keep.
3. Click **Merge copies** in the track pane, or the **Merge copies** button above the track list.
4. Under **Copy to keep**, select the file to keep. Each choice shows the file name, the play count, and the crates.
5. Read the plan. It lists crates the kept copy will join, fields that will be filled, history rows that will point at the kept copy, and how many copies will leave the library.
6. Leave **Move the other audio files to the Trash** off unless you want those files in the Trash.
7. Click **Merge copies**. If the Trash box is on, the button reads **Merge and move files to Trash**. When more than five copies would leave the library, the button reads **Run 5-item sample**.

When more than five copies would leave, the receipt names those five. **Accept full run** writes the rest. **Cancel** leaves that sample. **Restore sample** puts those copies back, including audio that went to the crateCraft trash, and asks again if the library changed after the sample. Five copies or fewer still merge on one click. **Cancel** then writes nothing.

**Leave crate alone** under **More** keeps that crate's tracks in the library. Stored tracks in a smart crate stay too. The receipt lists each one as **Left alone**. The sample does not remove them.

![The Merge copies dialog on the sample library. One file is selected to keep, the Trash box is off, and Cancel is available.](../media/merge.png)

The bar then names the file you kept. One example shape is **Merged 2 copies into same-a.mp3.** A warning can follow when a drive database was not updated. Plug that drive in and open Serato so it can catch up. The sentence starts with **Saved in the main library.**

## What the plan keeps

The kept file stays the kept file. Its path, size, bitrate, sample rate, and length do not change.

| Item | Rule |
| --- | --- |
| Crates | The kept track is added to every normal crate any copy was in. A crate it is already in stays in its current position. Smart crates are left to their rules. |
| Empty text and an empty BPM | Filled from the first other copy that has a value. |
| Play count and rating | The higher value is kept. |
| Color | White is filled from the first colored copy. |
| Date added | The earliest time is kept. |
| Beatgrid lock | Copied only when the beatgrid frames are copied onto the kept file. |
| History | Plays that pointed at a removed copy now point at the kept copy. The played name stored on the history row is left as it was. |

## Cue points

Cue points live in the audio file. Merge copies the richest cues, loops, and flips onto the file you keep when both files use the same container, for example MP3 to MP3. If the file you keep already has a beatgrid, that grid stays. If it has none, merge copies a beatgrid from a duplicate, preferring a locked grid. The beatgrid lock follows that grid copy.

The plan names the file those frames come from. After the merge, the bar says they were copied.

When the frames cannot be copied, the plan warns you. That happens when the files use different containers, or when rewriting the tag would not be safe. The warning names the other file and says the markers stay there. It ends with **Keep that copy instead if you need its cues.**

1. Click **Cancel** if you need the cues on the other file.
2. Select that file under **Copy to keep**.
3. Read the new plan.
4. Click **Merge copies** only when the kept file is the one with the cues you need.

## Trash

**Move the other audio files to the Trash** is off by default. The note says **Off by default. Files go to the crateCraft trash for 7 days. Restore them from Backups. They are not permanently deleted until that window ends.** The merge is refused when the remaining verified copies would drop below **Verified copies before delete** in Settings. Unplugged or untrusted drives, and a snapshot whose hash check failed, do not count.

The box stays off, and stays disabled, when a duplicate file is missing, is the same file as the one you are keeping, or cannot be moved safely. The line **Audio files stay on disk.** means the merge will not touch the files.

A moved file goes to the crateCraft trash for 7 days. **Removed items** on **Backups** has **Restore**, **Cancel removal**, and **Remove permanently**. Remove permanently waits until the window ends. A file another DJ app still uses is not purged. The library row for that copy is already gone.
