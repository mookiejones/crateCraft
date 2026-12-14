# Library guard

On launch, crateCraft warns when the library looks empty or moved. The warning is not under Health.

```mermaid
flowchart TD
  open["crateCraft opens"] --> check["Compare the library with the last good copy"]
  check --> ok["Looks the same"]
  check --> empty["Looks empty or moved"]
  check --> unread["Could not read the file"]
  check --> offline["Drive is not connected"]
  empty --> plan["Restore this copy shows the plan"]
  plan --> confirm["Confirm restore"]
  confirm --> back["The last good copy is put back"]
```

Example data.

| What you see | What it means |
| --- | --- |
| Last good copy: before the gig | A snapshot exists |
| The drive GIGSTICK is not connected | The library drive is unplugged |

A subcrate whose parent crate file is missing is listed as hidden in Serato. **Recreate parent (empty)** is the first choice, before **Restore this copy**. It writes only the missing empty parent files after a snapshot and does not change the child.

**Restore this copy** shows the plan. Nothing is written until **Confirm restore**. Quit Serato first.

Restore can rewrite the Serato tags (cue points, beatgrid, autotags) inside each audio file, and removes Serato tags the snapshot didn't have. The audio stream is hash-checked before and after; if it would change, the file is left as it was.

**Use this folder** remembers that folder as the library. The files stay where they are. A folder that looks like a different library is not selected.

**Retry** checks again. **Close** writes nothing. A file that cannot be read is not called empty.
