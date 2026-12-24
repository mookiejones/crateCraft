# Rekordbox stick databases

**Rekordbox stick databases** is on **Check drive**, under **Gig**. It copies `export.pdb`, `exportExt.pdb`, `exportLibrary.db`, and `exportSyncCore.db` before a stick write. Restore follows rekordbox's order: delete the sync file, then put back the export files the snapshot saved. A stick that only has the Device Library files can still restore.

Example data. Friday holds those four files. Snapshot copies them beside crateCraft's settings. After rekordbox 7.3 syncs the stick, Restore deletes `exportSyncCore.db` and puts the snapshotted export files back. The bytes are read again. Audio files are not copied or restored by this path.

```mermaid
flowchart LR
  stick["Stick databases"] --> snap["Snapshot the four files"]
  snap --> sync["Delete exportSyncCore.db"]
  sync --> back["Put the snapshotted export files back"]
```

Quit Serato DJ and rekordbox first. Restore and Undo each ask for confirm. Restore checks the snapshot hashes, takes a fresh library snapshot, and can be undone. A cancelled restore leaves the stick as it was. When rekordbox's `DeviceLibBackupPreMerge` folder exists, it is offered as an extra restore source. It is never the default, and crateCraft does not write that folder. An unplugged drive is named and is not treated as a missing file. When crateCraft writes `export.pdb` or `exportLibrary.db`, leftover `exportSyncCore.db` and its `-wal` and `-shm` files are removed after the snapshot. The three export databases stay. The loss report names that removal and says to plug the stick into rekordbox 7.3 once. Whether a leftover sync file resurrects, deletes, or renames playlists is unverified.
