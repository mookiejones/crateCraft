# Library guard

On launch, crateCraft warns when the library looks empty or moved. The warning also names a drive that is not connected, and it says when the library file cannot be read. A failed read is not called empty.

The check writes nothing. It is not a menu item under Health.

## What you see

The dialog names the last good copy when a snapshot exists.

**Restore this copy** shows the plan. Nothing is written until you confirm. Quit Serato first.

**Confirm restore** puts that last good copy back. Restore can rewrite the Serato tags (cue points, beatgrid, autotags) inside each audio file, and removes Serato tags the snapshot didn't have. The audio stream is hash-checked before and after; if it would change, the file is left as it was.

**Use this folder** remembers a folder that looks like a Serato library. The files stay where they are. A folder that looks like a different library is not selected.

**Retry** checks again. **Close** writes nothing.

An unplugged drive is named. Close and Retry are the only buttons for that warning, and for a file that cannot be read, unless a subcrate is hidden because its parent file is missing. Then **Recreate parent (empty)** is the first choice. It writes only the missing empty parent files after a snapshot and does not change the child.
