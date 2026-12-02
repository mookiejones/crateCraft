# Spreadsheet tags

**Spreadsheet tags** exports a crate, or the whole library, to a CSV or XLSX file, then writes back only the cells you accept. Quit Serato first. The write goes through the same library path as a crate edit. Audio files stay as they are.

The note under the heading says **Export tags, then accept each cell. Writes the library, not the audio. Quit Serato first.**

This view keeps the crate list. **All tracks** exports the library. A selected crate exports that crate.

## Export, edit, and accept

1. Open crateCraft.
2. Click **Health** in the drawer, then **Spreadsheet tags**.
3. Click **Export CSV** or **Export XLSX**. The file is named `tag-export.csv` or `tag-export.xlsx`.
4. Edit cells in a spreadsheet. Leave Genre, Comment, and Grouping as one cell each. Do not split them.
5. Click **Import a spreadsheet** and pick that file. Each changed cell is a checkbox.
6. Tick the cells you want. A row whose file changed since the export stays listed and cannot be ticked.
7. Click **Apply**. Apply stays off when nothing is ticked, when no sheet is loaded, or while Serato has the library open.

Paths in the sheet are relative to the drive or the music folder. The sheet does not contain an absolute path. A Windows drive letter, a network-share root, and a Mac or Linux volume prefix are removed on every computer.

A cell that starts with `=`, `+`, `-`, or `@` is escaped so a spreadsheet does not treat it as a formula. Import puts the original text back.

Accepting Camelot alone writes that Camelot code into Key. When you accept both Key and Camelot, Key wins.

## What Apply writes

Apply writes the accepted cells into the library database. A row whose file size or modified time changed is skipped. An empty tick list writes nothing. Cue points stay in the audio files. The files themselves are not rewritten.

If the write cannot be verified, the library is put back and the page says so.

If the page cannot reach the library server, it says **Couldn't reach the library server. Check it's running, then try again**.

When the sheet matches the library, the report says **No cells differ from the library.**
