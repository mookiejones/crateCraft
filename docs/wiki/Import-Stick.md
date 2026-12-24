# Import stick

<figure>
  <img alt="Import stick listing the Friday crate from a Serato stick, with Preview import before any copy." src="images/features/import-stick.png">
  <figcaption>Example data. A stick named GIG holds the Friday crate with fresh.mp3. Preview names the copy folder. The stick is not written.</figcaption>
</figure>

**Import stick** is under **Gig**. Point crateCraft at a Serato or rekordbox USB stick. Crates and playlists are listed. Duplicates are matched by fingerprint and tags. Only new files are copied into the folder you choose, keeping the stick folder layout. Crates are recreated under **From stick**. Serato cues and grids stored in the audio file travel with the copied files. Rekordbox cues and grids kept in `PIONEER/USBANLZ` are not carried.

Example data. A stick named GIG holds the Friday crate with fresh.mp3. The library already has same-a.mp3 with the same bytes. Preview lists Friday, marks same-a as a fingerprint match, and names `/Music/From stick/Music/fresh.mp3` only when that file is new. Confirm copies the new file. The stick is not written.

```mermaid
flowchart LR
  list["List crates"] --> preview["Preview matches"]
  preview --> copy["Copy only new files"]
  copy --> crates["Recreate From stick crates"]
```

Quit Serato first. A rekordbox stick also needs rekordbox quit. An existing file in the copy folder is refused. A matched library file keeps its cues unless you tick **Carry cues onto matched tracks that have none** and that file has no cues. **Undo import** puts the snapshot back.
