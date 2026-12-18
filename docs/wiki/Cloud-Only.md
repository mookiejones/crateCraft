# Cloud-only

**Cloud-only** is under **Gig**. It lists tracks whose audio is not fully on this computer. The list does not download them and does not change the library.

Example data. Friday has four tracks on this computer, one dataless iCloud file, one file in a cloud folder this check does not fully know, and one missing file. The missing file stays under Missing files. The unknown file is not counted as on this computer. The line says **1 track is only in iCloud**. **Download** reads that file after you confirm. A file that is still only in the cloud after the read is named. A local file is skipped.

```mermaid
flowchart LR
  library["Library paths"] --> stat["Stat only"]
  stat --> local["On this computer"]
  stat --> cloud["Cloud-only"]
  stat --> missing["Missing"]
  stat --> unknown["Not checked"]
```

**Ready** shows the same cloud-only paths on their own step, separate from missing files. An unplugged drive is named there too, and is not a missing file. Quit nothing to read the list. **Download** on that step reads each cloud-only file until it is on this computer. Nothing is read until you confirm. The read does not move, rename, or retag the file, and it does not write a second copy. A placeholder is not copied onto a stick or into an export. The Rekordbox and M3U loss report names a track that is still cloud-only.

When Optimize Mac Storage is on, a note says macOS can remove local copies after you download them. The note shows once. **Dismiss** hides it on this computer and does not change the Serato library. When crateCraft cannot tell whether the switch is on, it does not say the switch is on.
