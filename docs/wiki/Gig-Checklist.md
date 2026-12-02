# Gig checklist

**Checklist** is under **Gig**. It walks week-out, day-before, and tonight steps. A box ticks only when a check on this computer already passed. Confirm the decks and pack a spare stick stay yours.

Example data. Stick check read a sample and the bytes matched, so Read-back matched is ticked. Stale stick has not been run, so Export is current stays open and says export.pdb was not checked. Prep for gig stopped before eject, so that step stays open. Nothing is written to the library or the stick.

```mermaid
flowchart LR
  saved["Saved checks"] --> list["Checklist"]
  list --> manual["Confirm the decks"]
```

The list works offline. It does not upload the library, format a stick, or run Stick check, Stale stick, or Prep for gig again. Refresh only reads what those checks already saved.
