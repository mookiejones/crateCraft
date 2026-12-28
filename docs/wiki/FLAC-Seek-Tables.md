# FLAC seek tables

**FLAC seek tables** is under **Gig**. The list names FLAC files that have no seek table. **Add seek tables** writes a 10-second table into padding the file already has, after you confirm. Confirm lists each file. Only those files are written, and only when they have not changed since the preview. File size, modified time, and the audio stay the same. A file with too little padding is named and left alone. Undo refuses if a file changed after the write. An archive-role drive is never written.

Example data. A Friday crate has `plain.flac` with padding and no seek table. The list names that file. Confirm writes the table into the padding. The file size does not change.

```mermaid
flowchart LR
  flac["FLAC with no seek table"] --> list["Listed, read-only"]
  list --> confirm["Confirm"]
  confirm --> padding["Table written into padding"]
```

The check is read-only until you confirm. Quit Serato DJ Pro before a write. Undo puts the saved copies back. An archive drive is not written. When a stick is scanned, a file whose name starts with a dot, such as a macOS `._` file, is not treated as a track.
