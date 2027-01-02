# Playlist drift

**Playlist drift** compares Device Library (`export.pdb`) with OneLibrary (`exportLibrary.db`) on a rekordbox stick. It writes nothing on the stick or in the library.

The note under the heading says **Read-only. Compares Device Library playlists with OneLibrary playlists on this stick. Nothing on the stick is written.**

The intro says **Compares Device Library (export.pdb) with OneLibrary (exportLibrary.db). A playlist that exists in only one library, or whose tracks differ, is named. Plug this stick into rekordbox 7.3 before the gig. crateCraft does not sync or rewrite the stick.**

## Compare playlists

1. Open crateCraft.
2. Click **Gig** in the drawer, then **Playlist drift**.
3. Type the stick path in **Stick**.
4. Click **Compare playlists**.

If the path is empty, the page says **Choose a stick to compare.** and does not ask the server.

When the two libraries list the same playlists and tracks, the page says **The two libraries list the same playlists and tracks.**

When they differ, the page names each playlist and says whether it is only in Device Library, only in OneLibrary, or has different tracks. The report says **Plug this stick into rekordbox 7.3 before the gig.** There is no merge button.

A missing or unreadable library file is named and does not pass.

The report names the OneLibrary players from the research note: CDJ-3000X, CDJ-1500X, XDJ-AZ, XDJ-AN, OPUS-QUAD, and OMNIS-DUO. Those players need a rekordbox convert step. The list is unverified on a captured stick.

The report also says the crateCraft export hunch is unverified: whether an export ever lands both libraries on a stick without rekordbox.

**Compare playlists** stays on while Serato is open.

If the page cannot reach the library server, it says **Couldn't reach the library server. Check it's running, then try again**.
