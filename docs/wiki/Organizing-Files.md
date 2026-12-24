# Organizing files

<figure>
  <img alt="The Files view reviewing a rename. The folder path is under /tmp/slm-example." src="images/features/organizing-files.png">
  <figcaption>Example data. Paths that start with /tmp/slm-example are example paths. The dialog is reviewing a rename.</figcaption>
</figure>

```mermaid
flowchart TD
  files["Organize files"] --> tick["Tick a file"]
  tick --> action["Rename, Rename from tags, Move to folder, Upgrade file (keep cues), or Delete"]
  folder["Move this folder"] --> dest["Choose the destination"]
  action --> review["Review this change"]
  dest --> review
  review --> confirm["Confirm, or Move to Trash"]
  confirm --> disk["The audio file is moved, renamed, or trashed"]
  disk --> crates["Crates follow the new path"]
```

**Organize files** browses folders on this computer. The first folder is **Home**. These actions can move, rename, and trash audio files. Cue points stay inside the file that moves. Crates, history, and **Prepare** follow the new path.

Quit Serato DJ Pro first. Every change opens **Review this change** as a centered dialog over the folder list. The dialog says **Nothing is changed until you confirm.**

| Action | What happens to the audio file |
| --- | --- |
| **Rename** | One file gets a new name in the same folder. Click **Review**, then **Confirm**. |
| **Rename from tags** | Selected files, or one crate's files, become **Artist - Title** plus the extension. Library tags first, then file tags. Skipped files stay listed. More than five files writes a five-item sample first. **Accept full run** writes the rest. |
| **Move to folder** | The ticked files move. Pick the folder, click **Move here**, then **Confirm**. More than five files writes a five-item sample first. A move to another drive copies, checks the size, then removes the original. |
| **Move this folder** | The folder in the path line moves. More than five files writes a five-item sample first. Home, a whole drive, the library folder, and a backup folder are refused. |
| **Upgrade file (keep cues)** | One library track points at a different file. The old file stays on disk. Cue points are copied only when the dialog says that is safe. |
| **Delete** | The track leaves the library and its crates. **Move to Trash** puts the audio file in the Trash on a Mac, or the Recycle Bin on Windows. Two files count as the same recording when the title and artist match and the lengths are within 4 seconds. A duplicate-group delete is refused when fewer than **Verified copies before delete** remain (Settings). A file that rekordbox, Engine DJ, Traktor, VirtualDJ, or djay still uses is not moved. A unique file delete is not gated that way. |

**Leave folder alone** keeps that folder out of a bulk rename or move, including the sample. The receipt lists it as **Left alone**. A folder with no tracks is listed the same way and stays put. **Leave crate alone** under **More** does the same for a crate. **Rename** one file and **Delete** still confirm once.

**Cancel** writes nothing before a sample. After a sample, **Cancel** leaves those files. **Restore sample** puts them back. A shortcut cannot be selected. A missing library file can leave the library, and nothing goes to the Trash, because the file is not on disk.

A successful move also updates related-track links. [Related tracks](Related-Tracks).

Serato stems (files ending in `.serato-stems` beside a track) move, rename, and go to the Trash with their track. The **Stems** crate is pointed at the new path, or the track is taken out of it, in the same change. If a stems file already has the new name, nothing moves. **Remove from library** and a duplicate **Merge** also take the removed copy out of the Stems crate. **Ready** under **Gig** lists stems with no track, and the Rekordbox report says stems are not carried. The Stems crate location has not been checked against Serato DJ Pro 4 or 5 yet.

On a Mac, external drives need **Files and Folders > Removable Volumes**. The steps are on [Install on a Mac](Install-macOS). An unplugged drive is not in the folder list. It is not deleted from the library. [Backups and restore](Backups-and-Restore) marks that drive unavailable.

**Check drive** on a removable Serato root, and **Check drive** under **Gig**, reads that drive. It does not write. An unplugged drive is named and is not treated as a missing file. Under **Gig**, pick the drive at the top. The **Problem** column names the fault. **Clone to a second USB** clones that stick onto a second USB, or copies selected crates or playlists, without writing the source stick or the laptop library. Preview first. **Back up this stick** copies that stick's music and `_Serato_` folder to another drive or a mounted disk image. The source stick is never written. Opening Check drive shows the last backup for that stick, and a warning when the stick database is older than the tracks stays after a verified copy. A same-size file is copied again when the contents differ. A name that is the same letters, with the accents composed or split, counts as that same file. Each copy is verified before the stick is marked backed up. If a folder cannot be read, the line says so and the stick is not marked backed up. **Review stick cues** lists cues that are on the stick and not in the library. It writes nothing. **Import empty pads** copies those cues into empty pads only. A cue you already have stays. The stick file is not changed. **Copy smart crates** and **Restore smart crates** on that same screen write the rules and a track snapshot. **Rekordbox stick databases** copies the four rekordbox files and can restore them in rekordbox's order. Audio files are not copied or restored by that path. See [Rekordbox stick databases](Rekordbox-Stick). **Check drive** itself still only reads.
