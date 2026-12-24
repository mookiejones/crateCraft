# Set spacing

**Gig › Ready**, with a crate selected, warns when that set holds two versions of the same song, such as the original and a remix or edit, and when the same artist sits on two tracks in a row.

1. Select a crate in Crates.
2. Open **Gig › Ready**.
3. Read **Set spacing**.

A song is the same when the artist matches and the titles match after remix, edit, and mix words are set aside. Two copies of the same title are not treated as versions. A blank artist is skipped. Same-artist neighbours are read in crate order and do not jump from one crate into the next.

The line under **Holding it back** takes 0 points and never makes the crate **Not ready** on its own. Nothing is removed, hidden, or reordered. No review crate is written.

**All tracks** skips this check. A whole space has no set order.

This is not **Venue repeats**. That guard flags tracks already played at a venue. See Venue-Repeat-Guard.

`python3 gig_check.py --crate ID` prints the same block.
