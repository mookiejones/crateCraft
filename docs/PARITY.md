# Feature matrix

Internal planning note for crateCraft. English only. It is not the DJ guide, and it does not change the app. The rows are original. They are not a copy of another project's matrix.

## Work order

Finish gig readiness (v2.1) first. After that gate, take the open rows below. Do the parent map as separate issues. Do not ship the parent as one change.

## Matrix

| Feature | crateCraft status | Issue |
| --- | --- | --- |
| Gig-night checks: ready score, stick, checklist, decks that refuse a file | Shipping on the v2.1 line. This gate comes before the open rows. | v2.1 |
| One library that also writes Rekordbox, Traktor, VirtualDJ, Engine DJ, and djay | Rekordbox XML export is shipped, with a loss report. The other apps are not written. | #72 |
| Smart crates and crate trees from BPM, key, and genre | Presets and trees ship for the rules crateCraft can express. Mixed history rules stay a normal crate. | #26, #31 |
| A crate that stays in step with a music folder | Shipped. Add-only by default. Files that are not already in the library are skipped. | #210 |
| A local-only copy of a crate that still contains streaming tracks | Shipped. Streaming rows stay in the original crate. | #116 |
| A greyed-out streaming row pointed at a local file | Shipped for Beatport and Beatsource when the path does not open. | #71 |
| Cover art for tracks that have none | Shipped. The lookup writes a JPEG or PNG only after confirm, with Serato quit. | #32 |
| A cue template on tracks that have no cues yet | Shipped. Tracks that already have a cue are left alone. | #111 |
| Player queue and beat jump | Open. | #403 |
| Attention list on Health Overview | Open. | #404 |
| Acoustic-fingerprint duplicate groups | Open. Metadata duplicates already group title, artist, and length. | #405 |
| Named tag recipes on the selection | Open. | #406 |
| Per-track play timeline in the detail pane | Open. Play stats already summarise a date range. | #407 |
| Crate list tools: prefix, sort, shuffle, occurrence, merge | Open. | #408 |
| A column header that searches that field | Open. The search box already takes field words such as `bpm:` and `key:`. | #409 |
| Undo the last crateCraft library writes as one step | Partial. Snapshot restore can put a backup back. A single undo of the last writes is open. | #410 |
| Incoming-tracks review tray | Open. | #411 |
| Fill blank BPM and key from a local analyzer | Open. | #412 |
| Edit the library fields in one dialog | Partial. Checking two or more rows opens a field bar. One dialog for every field is open. | #413 |
| Map of the remaining jobs | Open parent. Ship the children, not this row as one change. | #402 |
