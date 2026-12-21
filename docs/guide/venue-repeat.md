# Venue repeat guard

Tag a History session with a venue, flag tracks in a gig crate that already played there, and build a **Fresh for** crate of prep tracks not played there lately.

Serato History stays read-only. Venue tags live in crateCraft, beside settings.

## Tag a session

1. Open **Music**, then **History**.
2. Click a session.
3. Type the venue or residency. When a booking file is on this computer, **Fill from a booking** can put that venue in the box.
4. Click **Save venue**.

A session with no saved venue shows **Untagged**. crateCraft does not guess a venue from the session name. **Clear venue** removes the tag. History rows and play counts stay as Serato recorded them. Saving a tag does not write the library, so it works while Serato DJ Pro is open.

## Flag repeats

1. Open **Crates** and select the gig crate.
2. Click **More**, then **Venue repeats**.
3. Type or pick the venue.

Each track already played at that venue shows the last-played date. Plays from untagged sessions are left out. This view does not write a crate.

## Fresh for venue

**Lately** starts at 90 days. **Build Fresh crate** writes `Fresh for` and the venue under `_crateCraft generated`. The crate holds tracks from the open crate that were not played at that venue inside that window. Quit Serato DJ Pro first. Confirm takes a snapshot, then writes. An empty plan does not write. **Undo Fresh crate** puts that snapshot back when the library still matches.

[History](history.md) is where sessions are listed. [Crates](crates.md) is where the gig crate is selected.
