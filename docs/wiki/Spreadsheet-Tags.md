# Spreadsheet tags

**Spreadsheet tags** is under **Health**. Export a crate, or All tracks, to CSV or Excel. Tick each cell you want written back. Quit Serato DJ Pro before Apply. Cue points stay in the audio files.

Example data. A Friday crate has two tracks. The sheet lists a relative path, the track id, and the tags. One genre cell is changed to House. Apply writes that cell. A file whose size changed since the export is listed and left as it was.

```mermaid
flowchart LR
  crate["Crate or All tracks"] --> export["CSV or Excel"]
  export --> ticks["Tick each cell"]
  ticks --> apply["Apply"]
  apply --> library["Library tags"]
```

The path column has no drive letter, no network-share root, no Mac or Linux volume prefix, and no leading slash. Those prefixes are removed on every computer. Genre, Comment, and Grouping stay one cell. A cell that starts with `=`, `+`, `-`, or `@` is escaped on export. Apply writes the database only. A failed check puts the library back.
