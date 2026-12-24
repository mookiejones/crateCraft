# Lost and found

**Lost and found** is on **Ready**, under **Gig**. Opt in, enter a name and phone (or other contact), pick a gig or backup stick, then preview. The file is written only after you confirm the stick. An existing `LOST AND FOUND.txt` stays until you confirm a replace.

Example data. A gig stick named GIG has a notes file and `export.pdb`. Preview with opt-in off writes nothing. Opt in as Alex Rivera, 555-0100, confirm GIG, and the stick gains `LOST AND FOUND.txt`. The notes file and `export.pdb` stay. If that text file is already there, Cancel leaves it. An archive stick named Shelf is refused.

```mermaid
flowchart LR
  opt["Opt in and enter contact"] --> preview["Preview"]
  preview --> confirm["Confirm the stick"]
  confirm --> write["Write LOST AND FOUND.txt"]
```

This step writes only that text file. The library and the export databases are not changed. Undo puts the previous file back if the stick has not changed since.
