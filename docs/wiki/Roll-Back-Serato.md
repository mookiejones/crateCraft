# Roll back Serato

**Roll back Serato** is under **Gig**. Quit Serato DJ Pro, snapshot both databases and every connected drive's `_Serato_` folder, read the Flexible-only warning, then open Serato's archive download. crateCraft does not uninstall or downgrade Serato.

Example data. One track has no classic Beatgrid this app can read, so it is listed. The snapshot has not been saved yet, so the archive link stays hidden.

```mermaid
flowchart LR
  quit["Quit Serato"] --> warn["Flexible-only warning"]
  warn --> snap["Snapshot"]
  snap --> archive["Serato archive"]
```

Serato says that an earlier version uses the previous Beatgrid, and that a track with only a Flexible Beatgrid shows no Beatgrid. That note covers grids, not edits made in the newer version, so the snapshot still runs first. A downgrade is not called safe for Flexible-only tracks. Lucid and Flexible beatgrid storage is not parsed.

The snapshot copies `master.sqlite`, `root.sqlite` when it is present, and each connected drive's `_Serato_` folder. A shortcut at `root.sqlite`, at a drive's `_Serato_` folder, or at a crate file inside that folder does not count as a finished snapshot. After a finished snapshot, **Refresh** reads the warning again and leaves the archive link visible.
