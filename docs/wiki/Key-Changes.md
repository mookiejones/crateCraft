# Key changes

**Key changes** is under **Health**. It lists a key crateCraft wrote that no longer matches the library. Checking the list writes nothing.

```mermaid
flowchart TD
  open["Health, then Key changes"] --> read["Compare the remembered key"]
  read --> same["Still matches"]
  read --> changed["Library or file key differs"]
  changed --> plan["Restore shows the plan"]
  plan --> confirm["Confirm restore"]
  confirm --> back["The written key is put back"]
```

Example data.

| Track | Written key | Library key |
| --- | --- | --- |
| Ada — Night Drive | 8A | 1A |

**Disagree only** hides a key that still matches.

**Restore** shows the plan for the keys you included. Nothing is written until **Confirm restore**. Quit Serato first. Cue points, the beatgrid, and the audio stay. A key you leave out stays as Serato has it.

**Undo restore** puts that snapshot back. Quit Serato first. If Serato changed the file after the restore, undo is refused and the page says why.

The other fix is **Re-scan File Info** in Serato. This check does not launch Serato.

Use **Check again** to reload the list.
