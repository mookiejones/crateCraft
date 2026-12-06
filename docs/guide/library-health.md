# Library health report

**Library health** is a one-page count of problems in the library database and in audio files on disk. The counts are read-only, so you can run the report while Serato DJ Pro is open. **Remove duplicate cues** is a separate confirmed write. It needs Serato quit. It does not change crates or the library database.

**Keep one path** is another confirmed write. Review lists the extra spelling first. It runs only after you confirm, and only while Serato is quit. A snapshot can undo it. The audio file stays. The extra library row is removed.

The report is **Health** in the drawer, then **Overview**. It is not the same as [Ready](gig-check.md), which scores drives, streaming tracks, empty crates, and snapshots.

![The Overview report. Accordion sections list counts and sample tracks. Check again is above the sections.](../media/health-overview.png)

## Run the report

1. Open crateCraft.
2. Click **Health** in the drawer, then **Overview**.
3. Click **All tracks** to check the space, or click one crate to check that crate and the crates inside it. The sheet heading names the view. **Scope** under it shows All tracks or the crate. **All tracks** on that chip checks the whole space.
4. Click **Check again** to refresh. Opening the view also runs the report.

A crate change, a space change, or **Reload** runs the report again.

If the page cannot reach the library server, it says **Couldn't reach the library server. Check it's running, then press Check again**.

The same report from a terminal, in the repository directory:

```bash
python3 library_health.py
```

`--crate` is a crate id. `--space` selects the space. The default space is Serato Library. The command prints JSON. It does not write a file.

## What the report lists

| What you see | What it means | Where it opens |
| --- | --- | --- |
| **Missing files** | The library row has Serato's missing flag. | [Missing files](missing.md) |
| **No BPM** | BPM is blank or zero. | The track in Crates |
| **No key** | Key is blank. | The track in Crates |
| **No beatgrid** | The audio file has no Serato BeatGrid frame. An unreadable grid still counts as present. Missing or unplugged files are skipped. | The track in Crates |
| **No artwork** | The audio file has no ID3 picture, FLAC picture block, or MP4 cover. Missing or unplugged files are skipped. | The track in Crates |
| **Suspicious cues** | The audio file has more than 64 cue points, or 8 or more cue points at one time. Missing or unplugged files are skipped. A track can be listed even when every cue is at a different time. | **Review duplicate cues**, then **Remove duplicate cues** |
| **Empty genre** | Genre is blank. | The track in Crates |
| **Not in a crate** | The track is in the space and not in any crate. Hidden when a crate is selected. | The track in Crates |
| **Unused files** | Audio files in the same music folders as library tracks that are not in the library. Hidden when a crate is selected. | [Organize files](files.md) |
| **Duplicate groups** | Same title, artist, and length within 4 seconds. A crate that holds one copy still lists the group. | [Duplicates](duplicates.md) |
| **Same file, two spellings** | The library has both a composed and a decomposed spelling of one path. | **Review path spellings**, then **Keep one path** |
| **Quality** | Format, bitrate, and peak read from the file for tracks in this scope. A missing or unreadable file stays blank. **Not a problem** hides that line until the file size, the time, the bitrate, or the peak changes. **Show dismissed** brings those lines back. Neither one changes the audio, the cues, or the library. | This report |
| **Suspect quality** | Fake 320s and lossless files that look lossy-sourced. The count lives on that view because it decodes audio. | [Suspect quality](bitrate-check.md) |

Each section is an accordion. Open it to see a sample of up to 100 rows. The count is the full number. This page is a report, not a track list.

Damaged audio files stay on [Damaged files](file-scan.md). Fake 320s stay on [Suspect quality](bitrate-check.md). The report always includes **Open Suspect quality**.

**Review crates** sits with **Not in a crate** and **Unused files**. It lists library tracks that are in no crate, and audio files in those music folders that Serato never imported. **Fill review crates** asks first. It writes **Not in a crate** and **Not in the library** under `_crateCraft generated`, saves a snapshot, and can undo that write. **Not in the library** is an empty crate. The audio stays where it is and is not imported. **Reveal** shows a library track, or a file this scan listed, in Finder or File Explorer. Quit Serato before the fill.
