# Engine crates

**Engine crates** lists crates in the library that are missing or stale in the older `_Serato_/Subcrates` `.crate` files and `database V2`. Engine DJ's Serato import reads those files. Checking the list writes nothing.

The note under the heading says **Lists crates in the library that are missing or stale in the older Subcrates files and database V2 that Engine DJ's Serato import reads. Check again writes nothing. Repair rebuilds only those files. The library database stays as it is. Quit Serato first. Whether Serato 4 or 5 still writes those files for a new crate is unverified.**

This view covers the whole space.

## Repair missing or stale files

1. Open crateCraft.
2. Click **Health** in the drawer, then **Engine crates**.
3. The list names each crate that is missing, stale, or unreadable in those older files, and whether `database V2` is missing or stale.
4. Click **Repair**. The page shows the plan. Nothing is written until you confirm.
5. Click **Confirm repair**. Quit Serato first. Only those files are rebuilt. The library database stays as it is.

crateCraft reads the rebuilt files back. If they do not match, the snapshot is put back and the page says so.

**Undo repair** puts that snapshot back.

**Check again** reloads the list. That check does not write.

When every crate already matches, the report says **Every crate already matches the older Subcrates files and database V2.**
