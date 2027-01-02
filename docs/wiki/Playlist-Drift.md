# Playlist drift

**Playlist drift** is under **Gig**. It compares Device Library (`export.pdb`) with OneLibrary (`exportLibrary.db`) on a rekordbox stick. It writes nothing on the stick or in the library.

Example data. Friday is on both libraries with the same tracks. Saturday is only in `export.pdb`. The report names Saturday and says to plug the stick into rekordbox 7.3 before the gig.

```mermaid
flowchart LR
  stick["Read the stick"] --> compare["Compare the two libraries"]
  compare --> report["Name playlists that differ"]
```

A missing or unreadable library is not a pass. crateCraft does not merge the two libraries. Whether a crateCraft export ever lands both libraries on a stick without rekordbox stays unverified.

The report names CDJ-3000X, CDJ-1500X, XDJ-AZ, XDJ-AN, OPUS-QUAD, and OMNIS-DUO as needing OneLibrary. Those players need a rekordbox convert step. The player list is unverified on a captured stick. A playlist that exists in only one library is named.
