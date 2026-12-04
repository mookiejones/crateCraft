# djay view

**djay view** shows what djay Pro's **External Apps** view will list from your Serato library, and what it leaves out. Use it before a set when you play from djay.

The check only reads. It does not write the Serato library, djay's library, or your audio files.

## Run the check

1. Open crateCraft. Serato can stay open. This check does not write.
2. Click **Gig** in the drawer, then **djay view**.
3. Leave **All tracks** selected to check crates and tracks. Click one crate to also read that crate's cues.
4. Click **Check again** to run it again.

The same check from a terminal, in the repository directory:

```bash
python3 djay_view.py
```

`--crate` is a crate id. It also reads that crate's cues. The command prints the report and does not write.

## What the report lists

| What you see | What it means |
| --- | --- |
| **In Serato Video** | djay reads only the Serato Library space. A Serato Video crate is not shown. |
| **Every track in it is hidden from djay** | The crate is shown, but empty. |
| **No stored file path** | djay skips a track that has no stored path. |
| **AIFF or WAV cues** | djay reading cues from these files is not confirmed. Check the track in djay. |
| **The track is hidden from djay** | Its cues are hidden too. |

**Cues: N files read, M offline or missing** counts the files in that crate. A file on an unplugged drive is not read and is not called missing.

If the page says djay may show crates empty, your library stores crate members in a column djay Pro 6.0.1 does not query. That is not confirmed in djay yet. Open one crate in djay to see.

## What djay reads

djay reads title, artist, album, genre, comments, grouping, composer, year, key, length, bitrate, sample rate, date added, rating, play count, and cues from Serato. It does not read BPM, colour, label, remixer, or the beatgrid.

The rules come from djay Pro 6.0.1 for macOS. Another djay version may read more or less.
