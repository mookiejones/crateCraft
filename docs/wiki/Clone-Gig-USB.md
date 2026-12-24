# Clone a gig USB

**Clone to a second USB** is on **Check drive**, under **Gig**. Clone the chosen stick onto a second USB, or copy ticked crates or playlists. Preview first.

Example data. Stick GIG holds the Openers crate and one track. USB2 is empty. Preview lists one track. Clone copies the track, the crate, and the databases. The GIG stick stays as it was. A second stick named OTHER already has another library: clone stays off until confirm, then OTHER is snapshotted. Undo clone puts OTHER back.

```mermaid
flowchart LR
  pick["Pick source stick"] --> preview["Preview"]
  preview --> confirm["Confirm"]
  confirm --> snap["Snapshot target"]
  snap --> copy["Copy and verify"]
```

The source stick is never written. The laptop library is not changed. Cues, grids, and artwork stay in the copied audio files. Ratings and comments stay in the copied databases. Path prefixes in crate files, `database V2`, and `export.pdb` are rewritten for the target stick. Preview first. Clone stays off until that preview. A different library on the target needs a separate confirm. A selective copy writes the source database, so tracks that stay on the target can drop out of that database until undo. Copying only some playlists leaves the source playlist database off the target. A full clone leaves extra files already on the target. A shortcut on the target is refused. An archive drive is refused. A target without enough free space is refused. A failed verify puts the previous target bytes back. Undo clone previews first and keeps a file added after the clone.
