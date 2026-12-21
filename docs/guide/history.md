# History

History is the record of tracks Serato has played. Browsing a session is read-only. **Rescue sessions** can restore chosen sessions from a backup or rebuild them as dated crates.

![History for a sample session named Friday. The row shows the deck, whether it played, and the start time.](../media/history.png)

1. Click **Music** in the drawer, then **History**.
2. Click a session in the list. The name is the session name, or **Session** when Serato stored no name. The number is how many tracks were played.
3. Read the rows. The columns are **Title**, **Artist**, **Deck**, **Played**, and **Time**. Time is when the play started. The list starts with the latest play.

The count above the list says **plays**, not tracks.

**Venue** under the session list tags the open session. Type the venue, or fill it from a booking when one is on this computer. A session with no venue shows **Untagged**. The tag stays in crateCraft. History is not edited. [Venue repeat guard](venue-repeat.md) flags repeats in a gig crate and builds a **Fresh for** crate.

A play since local midnight also marks that track, and its linked versions, as [played tonight](played-tonight.md). The play count in Serato stays as it was.

## Open the library track

1. Click a history row.
2. Read **Played**, **Deck**, **Started**, and **File**. **Notes** appears when the entry has notes.
3. Click **Open in library** when the button is there.

**Open in library** switches to the Library space, selects **Crates** and **All tracks**, and opens that track. A history row with no library track has no **Open in library** button.

If the sessions cannot be read, the page says **Could not read history.** If one session fails, it says **Could not read that session.** With no session selected, the list says **Choose a session.**

## Rescue sessions

Use this when a session disappeared after an upgrade or an accidental delete, or when Serato's history import left a gap.

1. Under the session list, open **Rescue sessions**.
2. Click **Scan sources** to list complete backups and snapshots. A Serato 3.x History folder is listed as **Not checked** and is not used for compare.
3. Pick a source, then **Compare** for a per-session diff. Nothing is written.
4. Check the sessions to restore or rebuild. Each row shows the session id, the name, and whether it is only in the source, only in live history, or the two sides disagree. Only-source and disagree rows can be selected.
5. Prefer **Rebuild as crates**. Quit Serato first. Dated crates land under **History rescue (crateCraft)** and do not overwrite a crate you already made.
6. **Restore sessions** writes the checked sessions back into live history only when this Serato version's history schema is checked. A session that is already in live history is skipped, so restoring the same session again does not duplicate it. A refused restore says to rebuild as crates instead. Restore takes a snapshot first and reads the sessions back; a failed verify rolls back.

## Play stats

Play stats is under Music. It lists the most played tracks and artists in a period, and tracks that have not been played for a number of days. The report does not change the library until you confirm an idle crate. Quit Serato before that crate is written.

## DJ Wrapped

DJ Wrapped is on Play stats. It reads Serato history for one local calendar year and draws story-size cards in the window.

1. Open Music, then Play stats.
2. Set Year. The box starts on this year.
3. Click DJ Wrapped.

The cards show plays, played time when the history stored a length, gigs, top tracks, artists, and genres, the usual tempo, the usual keys, first-time plays, the oldest track played, and how many tracks added that year were played. A year with no history shows an empty card. The library and History stay as they are. The cards stay on this computer. Save card or Copy card is your choice. Nothing is posted. The cards show titles, artists, counts, keys, and tempo.

## Example data

| Card | What it shows |
| --- | --- |
| Year | Night Drive, 128 BPM, key 8A |
