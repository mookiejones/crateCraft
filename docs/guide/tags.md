# Track details

Open a track from any list except History. The right side shows the title, the artist, BPM, key, and length. A blank value shows a dash.

![An open track in the sample library. The form, related tracks, cues, and other copies are on the right.](../media/track.png)

The picture was taken on the sample computer, so reveal reads **Reveal in file manager**. On a Mac it reads **Reveal in Finder**. On Windows it reads **Reveal in File Explorer**. A color Serato stored outside the named list shows as a hex value, such as `#ff0000` in this sample.

The lock line repeats the status under **Library**. When it says Serato is quit, the form can be saved. [Safety and backups](safety.md) is the full rule.

## What Save track writes

**Save track** writes the library database. It does not rewrite the audio file. Finder, File Explorer, and other tag editors are separate. Cue points stay in the file. The section **Cue points** says **Read from the audio file. These are not written back.** Pads show when the file has a cue, in Serato's pad colors. A cue that already has a color keeps it. An unused pad among those still shows its number and color, and reads **Empty**. A track with no cues, loops, or beatgrid says **No cue points**. A beatgrid still shows when there are no cues. **Beatgrid** says **View only. This app does not rewrite the beatgrid.** A grid this parser cannot read is flagged **Suspect beatgrid** with the reason. An MP3 is read from its ID3 tag. A FLAC is read from its Vorbis comment. An M4A or MP4 is read from its Serato atom. Cue colors and the beatgrid come from that same read.

If the file is missing, that section says **The file is not on disk, so cues cannot be read.** and does not invent pads. If the file has no Serato markers and no beatgrid, it says **No cue points**.

## Fields you can edit

| Field | Notes |
| --- | --- |
| Title, Artist, Album, Genre, Year | Song text stored by Serato |
| Composer, Remixer, Label, Grouping | Song text stored by Serato |
| Key, BPM, Emoji, Comments | BPM has to be a number from 0 to 999 |
| Color | None, Red, Orange, Yellow, Green, Blue, Purple, Pink, or Custom when Serato stored another color |
| Rating | Not rated, or 1 to 5 stars |
| Beatgrid locked | A tick locks the beatgrid flag in the library |

1. Change the fields you want.
2. Click **Save track**.

To rewrite one of those text fields on many tracks at once, check two or more rows on [Crates](crates.md). **Review**, then **Apply**. Check **Write to files too** to also write ID3 and MP4. On a Mac, Finder tags, colors, and the quarantine flag stay on those files.

The bar says **Saved.** If BPM is not a number, the page says **BPM needs a number.** A value outside 0 to 999 says **BPM needs to be between 0 and 999.**

Other groups under the form, such as **Song**, **File**, and **Status**, are for reading. **Search copies** is closed until you open it. Those lines are copies Serato keeps for search. They are not a second set of fields to type into.

## Buttons under the form

| Button | Action |
| --- | --- |
| **Reveal in Finder** on a Mac, **Reveal in File Explorer** on Windows | Shows the audio file. The button stays off when the file is not on disk. |
| **Send to Prepare** or **Remove from Prepare** | Adds or removes the track in Prepare. See [Prepare](prepare.md). |
| **Relocate** | Opens a dialog labeled **Path to the audio file**. Confirm saves that path on the library row. The page says **File location saved.** |
| **Remove from library** | Confirm in the dialog. The audio file stays on disk. The track leaves the library and its crates. |

**Relocate** updates the path Serato has stored. It does not move the file. To move the file and update the path together, use [Files](files.md).

## Other copies

When another track has the same title, artist, and length within 4 seconds, **Other copies** lists it. Click a file name to open that copy. **Use in crates** puts that copy in every crate this track is in, at the same position. Both can stay. [Duplicates](duplicates.md) is the view for merging them.

## Related tracks

The **Mixes well with** section is on every track that has a file path. [Related tracks](related.md) explains links, suggestions, and the live view.
