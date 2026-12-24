# Import stick

**Import stick** copies new tracks from a Serato or rekordbox USB stick into this library. Preview first. The stick is not written or formatted.

The note under the heading says **Preview first. Only new files are copied. Existing library files and cues stay. The stick is not written or formatted.**

## Import a stick

1. Open crateCraft.
2. Click **Gig** in the drawer, then **Import stick**.
3. Type the stick path in **Stick**, or pick it from **Connected sticks**.
4. Click **List crates**. Crates or playlists appear. Nothing is copied.
5. Check **Copy folder**. New files go there.
6. Click **Preview import**. The page names new files, tracks already in the library, and crates that would be recreated.
7. Quit Serato DJ Pro. For a rekordbox stick, quit rekordbox too.
8. Click **Import stick**. Only new files are copied, keeping the stick folder layout. Crates land under **From stick**. Serato cues and grids travel with those copies.
9. **Undo import** puts the library back if you need to.

If the stick path is empty, the page says **Choose a stick to import.** and does not ask the server.

A track already in the library is matched by file fingerprint, then by title and artist. That library file is not overwritten. An existing file in the copy folder with different bytes stops the import.

**Carry cues onto matched tracks that have none** starts off. Leave it off to keep library cues as they are. Preview and the confirm dialog name those cue copies when the box is on. A preview made with the box off cannot be applied with it on.

Copies keep the stick folder layout under the copy folder. Serato cues and grids stored in the audio file travel with a copied file. Rekordbox cues and grids kept in `PIONEER/USBANLZ` are not carried.
