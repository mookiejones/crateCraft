# Live Update

<figure>
  <img alt="The Live Update view listing Friday / Warmup as heavy with Live Update on, Quiet with it off, and Late with an unknown flag." src="images/features/live-update.png">
  <figcaption>Example data. Warmup is heavy. Late has no Live Update flag, so it stays listed and is left alone.</figcaption>
</figure>

```mermaid
flowchart TD
  open["Health, then Live Update"] --> read["Read each smart crate's flag"]
  read --> known["On or off: rule count and match count"]
  read --> unknown["Flag missing: list it, invent nothing"]
  known --> heavy["Heavy when Live Update is on and the crate is large"]
  heavy --> plan["Turn off, then Confirm off"]
  plan --> back["Read the flag back"]
  back --> undo["Undo puts the snapshot back"]
```

**Live Update** is under **Health**. It lists every smart crate's Live Update flag, how many rules it has, and how many tracks it last matched. Checking the list writes nothing.

A heavy crate has Live Update on and either 8 or more rules or 1,000 or more matches. Serato re-checks that crate as the library changes.

**Turn off** and **Turn on** show the plan for the crates you checked. Nothing is written until you confirm. Quit Serato first. A crate whose flag cannot be read stays on the list and is not changed.

crateCraft reads the flag back. If it did not stick, the snapshot is put back and the page says so.

**Undo Live Update** puts that snapshot back.

A smart crate this app writes starts with Live Update off. In **New crate from a preset**, check **Live Update** when Serato should re-check that one crate.

**Check again** reloads the list. Use it after another program syncs the library. That check does not write.
