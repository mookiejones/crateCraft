# Roll back Serato

**Roll back Serato** snapshots the library, warns about Flexible-only beatgrids, and then points at Serato's official archive. crateCraft does not uninstall or downgrade Serato.

The note under the heading says **Read-only until you confirm the snapshot. Serato is not uninstalled.**

## Use the helper

1. Quit Serato DJ Pro.
2. Open crateCraft.
3. Click **Gig** in the drawer, then **Roll back Serato**.
4. Read the Flexible-only warning. A track with only a Flexible Beatgrid shows no Beatgrid in an earlier Serato. That downgrade is not called safe for those tracks.
5. Click **Snapshot the library** and confirm. The snapshot copies `master.sqlite`, `root.sqlite` when it is present, and each connected drive's `_Serato_` folder. A shortcut at `root.sqlite`, at a drive's `_Serato_` folder, or at a crate file inside that folder does not count as a finished snapshot.
6. After the snapshot finishes, open **Serato archive download**.

**Refresh** reads the warning again. It does not save a snapshot. After a finished snapshot, the archive link stays visible.

If Serato is still open, **Snapshot the library** stays off and the page says to quit Serato first. Nothing is copied.

Serato's note about earlier versions covers grids. It does not cover edits made in the newer version. Snapshot first even when you have read that note.

Discontinued hardware last supported on Serato DJ Pro 2.5.5 also uses that archive.

If the page cannot reach the library server, it says **Couldn't reach the library server. Check it's running, then try again**.
