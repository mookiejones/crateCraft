# USB stick presets

**USB stick presets** is on **Ready**. Save a named pack of crates and a stick layout, then preview before anything is written.

1. Open crateCraft.
2. Click **Gig** in the drawer, then **Ready**.
3. Under **USB stick presets**, type a name such as **Black tie**.
4. Tick the crates for that pack. Choose a gig or backup stick. An archive is not listed.
5. Leave **Clear playlists already on the stick** off unless you mean to clear them.
6. Click **Save preset**. The stick is not written.
7. Click **Preview stick write**. The list shows playlists already on the stick, how many playlists would be updated in place, how many would be added, and the files that would be written. Tracks on the **Never export** list are named and left off. **Include Never export tracks this time** puts them on that one write. Nothing on the stick changes. A second write updates a playlist with the same name. It does not create **Openers (1)**.
8. Click **Apply preset**. If the stick already has playlists, the page asks whether to clear them. **Leave them in place** keeps playlists this preset is not writing, and updates a playlist whose name already matches. **Clear those playlists** removes playlist files inside `_Serato_` and `PIONEER/Playlists` only. Other folders stay. The stick is never formatted. A track you removed from that playlist on the stick stays out.
9. **Undo preset write** puts the stick back if it has not changed since.
10. If a write stops before it verifies, **Finish last write** continues that journal.

Quit Serato DJ Pro and rekordbox before Apply. Writes stay inside `_Serato_`, `PIONEER`, and the music folder you chose. APFS, NTFS, and a read-only stick are refused. Preview warns on exFAT and on FAT32 with a GUID partition map, and names kept and skipped tracks. Player settings saved with the preset stay on this computer. Existing settings on the stick are left as they are. The rekordbox USB database stays. When the layout includes rekordbox playlists and the stick already has `export.pdb` or `exportLibrary.db`, Apply snapshots those files and then removes leftover `exportSyncCore.db` and its `-wal` and `-shm` files. `export.pdb`, `exportExt.pdb`, and `exportLibrary.db` stay. Preview names that removal and says to plug the stick into rekordbox 7.3 once. Whether a leftover sync file resurrects, deletes, or renames playlists is unverified.
