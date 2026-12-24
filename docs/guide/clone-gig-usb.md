# Clone a gig USB

**Clone to a second USB** sits under **Check drive**. It clones the chosen stick onto a second USB, or copies ticked crates or playlists. Preview first.

The source stick is never written. The laptop library is not changed. Preview first. Clone and Copy stay off until that preview. A target that already holds a different library needs a separate confirm, and that target is snapshotted before the write. A selective copy writes the source stick's rewritten `database V2` or playlist database, so tracks that stay on the target can drop out of that database until undo. Copying only some playlists leaves the source playlist database off the target, so a playlist whose tracks were not copied is not listed. A full clone copies the source files and leaves extra files already on the target. Each copied file is hash-checked. A shortcut on the target is refused. **Undo clone** previews first, puts the cloned files back, and keeps a file added after the clone.

See [Check a portable drive](files.md#check-a-portable-drive).
