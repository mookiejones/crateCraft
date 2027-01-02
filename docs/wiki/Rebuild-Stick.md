# Rebuild stick

**Rebuild stick** is on **Ready**, under **Gig**. After a successful USB stick preset write, crateCraft saves that layout on this computer. If the stick dies at the venue, pick the saved layout and write it onto a blank USB. Preview first.

Example data. Black tie was applied to stick GIG. The last good layout is saved beside settings, not on GIG. GIG is gone. USB BLANK is empty. Preview lists the Openers crate, the two tracks, and names Night bus because that file is missing locally. Rebuild copies the tracks that are still here and writes the crate. Undo rebuild puts BLANK back if it has not changed since.

```mermaid
flowchart LR
  export["Successful preset write"] --> save["Save layout on this computer"]
  save --> preview["Preview blank USB"]
  preview --> write["Write through the preset export"]
```

The original stick is not needed. Clone still needs the source stick. The stick is never formatted. APFS, NTFS, and a read-only stick are refused. Each new file is read back before it replaces the previous bytes. An archive drive is refused. A path that is the Serato library folder, or that contains it, is refused. Quit Serato and rekordbox first. Writes stay inside `_Serato_`, `PIONEER`, and the music folder saved with the layout. Preview names each missing local track once. A crate whose every track is missing is not written. Rebuild does not replace the saved layout. A failed write puts the previous stick bytes back.
