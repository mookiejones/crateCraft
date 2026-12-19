# Venue repeat guard

<figure>
  <img alt="A History session tagged Thekla, and a gig crate listing a track last played there." src="images/features/venue-repeat-guard.png">
  <figcaption>Example data. Friday is tagged Thekla. Same already played there on 1 Dec 2026.</figcaption>
</figure>

```mermaid
flowchart TD
  session["History session"] --> tag["Save venue in crateCraft"]
  tag --> store["venue-sessions.json, beside settings"]
  crate["Gig crate"] --> flags["Flag repeats, read-only"]
  store --> flags
  flags --> fresh["Build Fresh for venue"]
  fresh --> quit["Quit Serato DJ Pro first"]
  quit --> written["Fresh for venue under _crateCraft generated"]
  written --> undo["Undo puts that snapshot back"]
```

**Venue repeats** keeps a residency from hearing the same prep tracks too soon. Tag each History session with a venue. crateCraft stores that tag. Serato History stays as it was.

1. Open **Music**, then **History**.
2. Click a session.
3. Type the venue, or fill it from a booking when a booking calendar is on this computer.
4. Click **Save venue**.

A session with no venue shows **Untagged**. The session name is not used as a venue.

## Flag repeats in a gig crate

1. Open **Crates** and select the gig crate.
2. Click **More**, then **Venue repeats**.
3. Type or pick the venue.

Tracks already played at that venue are listed with the last-played date. This list does not write the library.

## Fresh for venue

**Build Fresh crate** writes `Fresh for` plus the venue under `_crateCraft generated`. Members are tracks in the open crate that were not played at that venue in the last 90 days, or the number of days you set. Quit Serato first. Confirm writes one snapshot. **Undo Fresh crate** puts that snapshot back when the library still matches.

| System | File |
| --- | --- |
| Mac | `~/Library/Application Support/crateCraft/venue-sessions.json` |
| Windows | `%APPDATA%\crateCraft\venue-sessions.json` |

That folder is **crateCraft**. It is not `Serato/Library`. [Where Serato data lives](Where-Serato-Data-Lives).
