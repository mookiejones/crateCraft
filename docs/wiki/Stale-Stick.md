# Stale stick

**Stale stick** is under **Gig**. It compares an already-exported stick with the current crates. It writes nothing on the stick or in the library.

Example data. A stick has `_Serato_` and does not have `export.pdb`. Friday is missing one track that was added after the export. The report names that track, says `_Serato_` was checked, and says `export.pdb` was not checked.

```mermaid
flowchart LR
  stick["Read the stick"] --> crates["Read the crates"]
  crates --> report["Dated report"]
```

A format that is not on the stick is not checked and does not pass. The dated report is saved beside settings. Compare stays on while Serato is open.
