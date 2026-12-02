# Stale stick

**Stale stick** compares an already-exported stick with the current crates. It writes nothing on the stick or in the library.

The note under the heading says **Read-only. Compares this stick with the current crates. Nothing on the stick or in the library is written.**

The intro says **Compares this stick with the current crates. Checks export.pdb, OneLibrary, and _Serato_. A format that is not on the stick is not checked and does not pass. Nothing on the stick or in the library is written.**

## Compare a stick

1. Open crateCraft.
2. Click **Gig** in the drawer, then **Stale stick**.
3. Type the stick path in **Stick**.
4. Click **Compare stick**.

If the path is empty, the page says **Choose a stick to compare.** and does not ask the server.

When every crate track is on the stick, the page says **Every crate track is on the stick.**

When some are missing, the page says **{count} tracks are not on the stick.** Each missing track names a reason: the source drive is not connected, the file is not on this computer, it was added or changed after this export, the name or the size cannot be stored on this stick, or it is not on this stick.

Coverage names `export.pdb`, `OneLibrary`, and `_Serato_`. A format that is not on the stick is **Not checked**. A format that was read is **Checked**. A format that is not checked does not pass.

**Compare stick** stays on while Serato is open.

If the page cannot reach the library server, it says **Couldn't reach the library server. Check it's running, then try again**.
