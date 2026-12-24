# FLAC seek tables

**FLAC seek tables** lists FLAC files that have no seek table. CDJs and XDJs use that table to jump to a cue. A remuxed or tagged file often has none.

The check is read-only. **Add seek tables** writes a seek point every 10 seconds into padding the file already has. File size, modified time, and the audio stay the same, so a stick does not need a new export for that change. A file with too little padding is named and left alone.

## Run the check

1. Open crateCraft.
2. Click **Gig** in the drawer, then **FLAC seek tables**.
3. Click one crate, or **All tracks** on the Scope chip.
4. Click **Check again**. Files with no seek table sit in a table.

Quit Serato DJ Pro before **Add seek tables**. Confirm lists each file and writes only those files, and only when they have not changed since the preview. **Undo seek tables** puts the saved copies back, and refuses if a file changed after the write. An archive-role drive is never written.

When a stick is scanned, a file whose name starts with a dot, including a macOS `._` file, is skipped and is not reported as a track.

The same check from a terminal, in the repository directory:

```bash
python3 flac_seek.py
```

`--crate` is a crate id. `--space` selects the space. `--drive` scans a stick. The command prints the report. It does not write a file.
