# USB stick presets

**USB stick presets** is on **Ready**, under **Gig**. Save a named pack of crates and a stick layout. Preview first. Clearing playlists already on the stick stays off until you confirm.

Example data. Black tie packs the Openers crate onto a gig stick named GIG. The stick already has a Friday crate and a notes file. Preview lists Friday, and counts Openers as added. A second Apply updates Openers in place. It does not write Openers (1). Apply with Cancel leaves Friday and the notes file. Confirming clear removes Friday and writes Openers. An archive stick named Shelf is refused, and nothing on Shelf changes.

```mermaid
flowchart LR
  save["Save preset"] --> preview["Preview"]
  preview --> ask["Ask before clear"]
  ask --> write["Write DJ folders only"]
```

Tracks on the **Never export** list stay off the stick. Preview names each one and the rule. **Include Never export tracks this time** puts them on that one write.

Quit Serato and rekordbox first. Writes stay inside `_Serato_`, `PIONEER`, and the music folder you chose. The stick is never formatted. APFS, NTFS, and a read-only stick are refused. exFAT, and FAT32 with a GUID partition map, are named on the preview. A track already on the stick stays when its hash matches. Preview names kept and skipped tracks. If a write stops before it verifies, **Finish last write** continues it. A playlist whose name already matches is updated in place. The write does not create Openers (1). Preview counts updated and added playlists. A track you removed from that playlist on the stick stays out. Undo puts the stick back if it has not changed since. Player settings saved with the preset stay on this computer. Existing settings on the stick are left as they are. The rekordbox USB database stays. When the layout includes rekordbox playlists and the stick already has `export.pdb` or `exportLibrary.db`, Apply snapshots those files and then removes leftover `exportSyncCore.db` and its `-wal` and `-shm` files. `export.pdb`, `exportExt.pdb`, and `exportLibrary.db` stay. Preview names that removal and says to plug the stick into rekordbox 7.3 once. Whether a leftover sync file resurrects, deletes, or renames playlists is unverified.
