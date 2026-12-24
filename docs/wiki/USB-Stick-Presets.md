# USB stick presets

**USB stick presets** is on **Ready**, under **Gig**. Save a named pack of crates and a stick layout. Preview first. Clearing playlists already on the stick stays off until you confirm.

Example data. Black tie packs the Openers crate onto a gig stick named GIG. The stick already has a Friday crate and a notes file. Preview lists Friday. Apply with Cancel leaves Friday and the notes file. Confirming clear removes Friday and writes Openers. An archive stick named Shelf is refused, and nothing on Shelf changes.

```mermaid
flowchart LR
  save["Save preset"] --> preview["Preview"]
  preview --> ask["Ask before clear"]
  ask --> write["Write DJ folders only"]
```

Tracks on the **Never export** list stay off the stick. Preview names each one and the rule. **Include Never export tracks this time** puts them on that one write.

Quit Serato and rekordbox first. Writes stay inside `_Serato_`, `PIONEER`, and the music folder you chose. The stick is never formatted. Undo puts the stick back if it has not changed since. Player settings saved with the preset stay on this computer. Existing settings on the stick are left as they are.
