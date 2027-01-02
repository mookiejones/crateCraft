# Stick check

**Stick check** is under **Gig**. It also sits on Crates, before **Export**. It times a sample of tracks on the gig drive and reads those bytes again.

Example data. A Friday stick reads eight tracks in a short sample. One file fails the second read. The line turns red and says **Dying stick**. The partition map says GUID, the file system says exFAT, and free space is named. Nothing on the stick is changed.

```mermaid
flowchart LR
  drive["Gig drive"] --> sample["Timed sample"]
  sample --> back["Read those bytes again"]
  back --> red["Red when slow or a read fails"]
```

**Not checked** on the coverage line (`export.pdb`, OneLibrary, `_Serato_`) is never a pass. CDJ-3000X, CDJ-1500X, XDJ-AZ, XDJ-AN, OPUS-QUAD, and OMNIS-DUO need OneLibrary. This check does not build that stick. Formatting is not offered, including when the drive holds a Time Machine backup or a `_Serato_` folder.

**Stick cleanup** stays off. **List files** names `.DS_Store`, `Thumbs.db`, and AppleDouble `._` files. A `._` name without an AppleDouble header stays. Delete stays off until that list is shown, the cleanup box is on, and you confirm. Quit Serato DJ and rekordbox first. Audio, crates, and export databases stay.
