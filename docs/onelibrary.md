# OneLibrary USB export: research note (#542)

This note is research. crateCraft does not write OneLibrary today, and this
change does not add a writer. It records what a OneLibrary stick holds, what
crateCraft could write safely, and what it refuses until real captures exist.

## What OneLibrary is

OneLibrary is the portable library format that AlphaTheta and Algoriddim use
for USB and SD media. rekordbox calls the same layout Device Library Plus. The
CDJ-3000X, CDJ-1500X, XDJ-AZ, XDJ-AN, OPUS-QUAD, and OMNIS-DUO read it, and djay
Pro 6 can write it ([What is OneLibrary?][algoriddim]). rekordbox 7 writes it
beside the legacy `export.pdb` on the same stick.

## Layout as reported

These facts come from secondary sources: a reverse-engineering gist, the
pyrekordbox project, and issue threads in other DJ tools. None of them is an
AlphaTheta specification. crateCraft has not confirmed any of them on a stick it
captured.

- The database is `PIONEER/rekordbox/exportLibrary.db`. The legacy
  `PIONEER/rekordbox/export.pdb` and the `PIONEER/USBANLZ` analysis files sit
  beside it ([0xdevalias gist][gist]).
- `exportLibrary.db` is SQLite encrypted with SQLCipher 4. Reported settings are
  4096-byte pages, PBKDF2-HMAC-SHA512 with 256,000 iterations, and AES-256
  ([gist][gist], [EngineX-OS #216][enginex]).
- Sources disagree on the key. One says it is fixed and shared. Others say it is
  not the `master.db` key and was recovered separately ([gist][gist]).
- Waveforms, cues, loops, and beatgrids are reported to live in per-track
  `ANLZ*.DAT`, `.EXT`, and `.2EX` files under `PIONEER/USBANLZ`, which the
  database rows point at ([pyrekordbox][pyrekordbox]).
- pyrekordbox opens the file with `sqlcipher3`, a compiled dependency
  ([libdjinterop #191][libdjinterop]).

## What crateCraft could write later

Only after rekordbox and djay captures from a real stick are in
`tests/fixtures/` and a player has read a crateCraft stick back:

- Tracks, playlists, and playlist folders built from Serato crates and
  subcrates, with the names the #204 loss report already checks.
- Hot cues A–H, memory cues, and loops from `tags.py` (the same reader the
  rekordbox XML export uses).
- Static beatgrids. A dynamic grid only when a capture shows how rekordbox stores
  one.
- Audio copied byte for byte under the stick's music folder, hash-checked, then
  published through the #202 USB safe-write path.

## What crateCraft refuses

- Encrypting or writing `exportLibrary.db` with a key that came from reverse
  engineering. The format belongs to AlphaTheta, and a wrong page would leave a
  stick the booth cannot read.
- Writing `ANLZ` files or waveform bytes it cannot read back and compare with a
  rekordbox-made stick.
- Inventing database rows, GEOB bytes, or analysis data it cannot verify.
- Adding a compiled SQLCipher dependency. The server stays on the Python
  standard library plus the pinned list in `requirements.txt`.
- Writing to the live Serato library or to master audio files. A OneLibrary
  export writes only the removable drive.

## Blocked on

- A rekordbox 7 OneLibrary stick and a djay Pro 6 OneLibrary stick, exported
  from a synthetic library, captured into `tests/fixtures/` (`needs-usb`,
  `needs-rekordbox`, `needs-djay`).
- A booth player, or rekordbox itself, reading back a stick crateCraft wrote.
- A decision on the SQLCipher dependency.

Until then, use **Rekordbox** on Crates to write `rekordbox.xml`, import it in
rekordbox, and export the stick from rekordbox. That convert step is what the
#204 export dialog names for the OneLibrary players above. **Stick check**
names those players. **Playlist drift** reads `export.pdb` and
`exportLibrary.db` on a stick and names playlists that differ, including a
playlist that exists in only one library. It does not write either file. The
reader is first-party. It does not vendor rekordlib. Stick cleanup stays off
and lists `.DS_Store`, `Thumbs.db`, and AppleDouble files before deleting.

[algoriddim]: https://help.algoriddim.com/topic/using-djay/what-is-onelibrary
[gist]: https://gist.github.com/0xdevalias/b803476793b56f7c45e6361799168eb0
[enginex]: https://github.com/Cd1s/EngineX-OS/issues/216
[pyrekordbox]: https://github.com/dylanljones/pyrekordbox
[libdjinterop]: https://github.com/xsco/libdjinterop/issues/191
