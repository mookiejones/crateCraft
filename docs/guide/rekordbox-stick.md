# Rekordbox stick databases

**Rekordbox stick databases** sits on **Check drive**. It copies the rekordbox files on a USB stick before crateCraft writes that stick, and it can put those files back in the order rekordbox documents for version 7.3.

The four files are `export.pdb`, `exportExt.pdb`, `exportLibrary.db`, and `exportSyncCore.db`. A snapshot copies them beside crateCraft's settings. The stick is not written by Snapshot.

Restore deletes `exportSyncCore.db` and its `-wal` and `-shm` files, then copies back the export files the snapshot saved and removes an export file the snapshot did not have. A stick that only has `export.pdb` and `exportExt.pdb` can still restore. crateCraft checks the snapshot hashes before it writes. Quit Serato DJ and rekordbox first. Restore and Undo each ask for confirm. A fresh library snapshot is taken when `master.sqlite` exists. Undo puts the bytes from before the restore back.

**Audio files are not copied or restored by this path.**

When crateCraft writes `export.pdb` or `exportLibrary.db`, leftover `exportSyncCore.db` and its `-wal` and `-shm` files are removed after the snapshot. The three export databases stay. The loss report names that removal and says to plug the stick into rekordbox 7.3 once. Whether a leftover sync file resurrects, deletes, or renames playlists is unverified.

When rekordbox's `DeviceLibBackupPreMerge` folder exists, Check drive offers it as an extra restore source. On a Mac that folder is `~/Library/Application Support/Pioneer/rekordbox6/DeviceLibBackupPreMerge`. On Windows it is `%APPDATA%\Pioneer\rekordbox6\DeviceLibBackupPreMerge`. The extra source starts off. crateCraft never writes that folder.

## Snapshot and restore

1. Click **Gig**, then **Check drive**, and pick the stick.
2. Click **Snapshot databases**.
3. Click **Preview restore**. The stick is not changed.
4. Click **Restore databases**, then confirm.
5. Click **Undo restore** and confirm if you need the previous stick files.

A drive that is not plugged in is named. It is not treated as a missing file.
