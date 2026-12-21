# Library still readable

After another app writes the Serato folder, **Gig › Ready** re-parses `database V2`, the crates, and a sample of Serato tags. A file that does not parse is listed once under **Parse problems**, with **Show**. A track stored relative to your home folder is included in that sample.

Example data. Crate House is cut off, so Ready names House. The last snapshot that still parses is Before Friday.

```mermaid
flowchart TD
  change["Outside change"] --> parse["Re-parse crates, database V2, and a sample of tags"]
  parse --> clean["Nothing flagged"]
  parse --> named["Each problem named once"]
  named --> show["Show"]
  named --> restore["Restore last good snapshot"]
  restore --> confirm["Confirm after Serato is quit"]
  named --> none["No good snapshot"]
  none --> salvage["Salvage stays optional"]
```

The check does not repair a file and does not change audio. **Restore last good snapshot** uses the usual restore plan. Quit Serato first. A snapshot is saved before the restore, and the restore can be undone. The usual restore keeps a crate added after that snapshot. If that crate still does not parse, Ready names it again.

If there is no good snapshot, Ready says so and does not write. **Open Salvage** is only the other choice, on Backups.
