# Prep for gig

**Prep for gig** is under **Gig**. Remember a role for each drive. An archive is never written, formatted, or a sync destination. Prep runs a snapshot, then sync, then a check, then eject, and stops when a step fails. Prep flags a missing parent crate as hidden in Serato and does not change the ready score.

Example data. A stick named GIG is remembered as Gig. The source folder has two new files and one file that already matches the stick. Sync copies the two and leaves the match. Prep then checks the stick and ejects it. An archive named Shelf is refused, and nothing on Shelf changes.

```mermaid
flowchart LR
  roles["Remember role"] --> snap["Snapshot"]
  snap --> sync["Sync"]
  sync --> check["Check"]
  check --> eject["Eject"]
```

The saved role is the one on the drive, not a role typed into the request. A sync that cannot tell which copy is newer stops before any file is replaced. A failed step leaves the previous copy in place.
