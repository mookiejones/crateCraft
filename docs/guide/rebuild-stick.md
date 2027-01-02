# Rebuild stick

**Rebuild stick** is on **Ready**. After a successful USB stick preset write, the last good layout is saved on this computer. Use it when the gig stick is gone and you have a blank USB.

1. Open crateCraft.
2. Click **Gig** in the drawer, then **Ready**.
3. Apply a USB stick preset at least once so a layout is saved.
4. Under **Rebuild stick**, pick the saved layout and a blank gig or backup stick. An archive is not listed.
5. Click **Preview rebuild**. The list shows the files that would be written, the saved filesystem and this stick's filesystem, and any source tracks that are missing locally. Nothing on the stick changes.
6. Click **Rebuild stick** and confirm. Quit Serato DJ Pro and rekordbox first. Writes stay inside `_Serato_`, `PIONEER`, and the music folder saved with the layout. APFS, NTFS, and a read-only stick are refused. Each new file is read back before it replaces the previous bytes. The stick is never formatted.
7. **Undo rebuild** puts the stick back if it has not changed since.

The original stick is not needed. Clone to a second USB still needs the source stick. A path that is the Serato library folder, or that contains it, is refused. Preview names each missing local track once. A crate whose every track is missing is not written. Rebuild does not replace the saved layout. A failed write puts the previous stick bytes back.
