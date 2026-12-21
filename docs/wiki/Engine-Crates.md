# Engine crates

<figure>
  <img alt="The Engine crates view listing Warmup as missing, Peak as stale, and Quiet already in sync, plus a missing database V2." src="images/features/engine-crates.png">
  <figcaption>Example data. Warmup has no older crate file. Peak's file does not match the library. Quiet already matches.</figcaption>
</figure>

```mermaid
flowchart TD
  open["Health, then Engine crates"] --> read["Compare library crates with Subcrates and database V2"]
  read --> missing["Missing or stale: list the crate"]
  read --> match["Already matches: leave it"]
  missing --> plan["Repair, then Confirm repair"]
  plan --> back["Read the rebuilt files back"]
  back --> undo["Undo puts the snapshot back"]
```

**Engine crates** is under **Health**. It lists crates in the library that are missing or stale in the older `_Serato_/Subcrates` `.crate` files and `database V2`. Those are the files Engine DJ's Serato import reads. Checking the list writes nothing.

Whether Serato 4 or 5 still writes those files for a new crate is unverified. This check does not launch Serato.

**Repair** shows the plan. Nothing is written until you confirm. Quit Serato first. Only the missing or stale files are rebuilt. The library database stays as it is. Only a crate that already exists in the library is written.

crateCraft reads the rebuilt files back. If they do not match, the snapshot is put back and the page says so.

**Undo repair** puts that snapshot back.

**Check again** reloads the list. That check does not write.
