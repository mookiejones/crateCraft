# Stick check

**Stick check** is under **Gig**. It also sits on Crates, before **Export**. It times a sample of tracks on the gig drive and reads those bytes again.

Example data. A Friday stick reads eight tracks in a short sample. One file fails the second read. The line turns red and says **Dying stick**. The partition map says GUID, the file system says exFAT, and free space is named. Nothing on the stick is changed.

```mermaid
flowchart LR
  drive["Gig drive"] --> sample["Timed sample"]
  sample --> back["Read those bytes again"]
  back --> red["Red when slow or a read fails"]
```

**Not checked** on the coverage line (`export.pdb`, OneLibrary, `_Serato_`) is never a pass. CDJ-3000X, XDJ-AZ, and OPUS-QUAD need OneLibrary. This check does not build that stick. Formatting is not offered, including when the drive holds a Time Machine backup or a `_Serato_` folder.
