# Export to Rekordbox

> **Status: preview.** Rekordbox XML export is in the app ([PR #39](https://github.com/mookiejones/crateCraft/pull/39) is merged). The export is one-way. It does not write the Serato library back.

<figure>
  <img alt="The Download rekordbox.xml dialog over Crates, with Memory cues on and Hot loops off." src="images/features/export-to-rekordbox.png">
  <figcaption>Example data. Memory cues is on, Hot loops is off, and the loss report is in the dialog.</figcaption>
</figure>

```mermaid
flowchart TD
  crates["Select Crates, then a crate or All tracks"] --> button["Rekordbox"]
  button --> boxes["Memory cues, Hot loops, Leave third-party cues out, key notation in the dialog"]
  boxes --> report["Loss report in the dialog"]
  report --> download["Download rekordbox.xml"]
  download --> rb["Rekordbox: Preferences, Advanced, Database, rekordbox xml"]
  rb --> usb["Export the USB in Rekordbox"]
```

**Rekordbox** reads the library and the Cue points in the audio files. It writes `rekordbox.xml`. It does not change the library or the audio files. If Serato DJ Pro is open, **Rekordbox** asks you to quit first so today's crates are included. **Continue anyway** still opens the report, and the dialog says the file may be missing today's crates. **Not now** does not open it. Quit Serato and click **Rekordbox** again so the next export reads the crates Serato writes when it quits. A streaming track is left out of the file, and the loss report names it. A track on the **Never export** list is left out, and the loss report names the rule. **Include Never export tracks this time** includes them for that one download. A track that is still only in the cloud is left out, and the loss report names it. The placeholder is not copied onto a stick or into an export folder. It does not write a USB, Device Library Plus, or OneLibrary. A composed spelling and a decomposed spelling of the same path are one track in the XML.

The dialog shows a table of what carries over to rekordbox and what does not. It names CDJ-3000X, CDJ-1500X, XDJ-AZ, XDJ-AN, OPUS-QUAD, and OMNIS-DUO as needing OneLibrary, and says those players need a rekordbox convert step: import `rekordbox.xml`, then export the USB from rekordbox. crateCraft does not write OneLibrary. That player list is from the research note and is unverified on a captured stick. An optional stick path compares Device Library and OneLibrary playlists and flags a playlist that exists in only one library.

The dialog counts playlists updated in place and playlists added. Names and folder paths stay as they are. A second export does not create a Playlist (1) copy. The dialog also names a crate that uses an emoji or a non-Latin script, a beatgrid marker that was moved or could not fit, a cue kept once because another cue was at the same millisecond, and memory cues past 32. When crateCraft filled a blank BPM, key, or cue list from a rekordbox collection, the loss report says **filled from** that file and names the match method. Those names stay in the file when they were kept. The check does not write the library. The file downloads after you confirm.

A WAV track keeps its key in the XML `Tonality` field. The WAV file is not rewritten to fix a key tag. When the export includes WAV tracks that have a key, the loss report says how many: **N WAV tracks: key comes from the XML, not the file tag.** A documented rekordbox 7.2.19 test did not read key tags from WAV files. This page does not claim that a later rekordbox reads those tags. Import the XML, or write optional **AIFF** copies on **Check drive**. Those copies leave the WAV masters as they are.

1. Select **Crates**.
2. Select the crate, or **All tracks** for the whole space.
3. Click **Rekordbox**.
4. In the dialog, leave **Memory cues** on if CDJ screens should see those cues. **Hot loops** starts off. The help line reads **Uses a free hot-cue pad.** **Leave third-party cues out** starts off. Turn it on to leave identified third-party cues, such as Mixed In Key energy cues, out of `rekordbox.xml`. The name match is unverified. A cue whose name does not match stays. The dialog names each cue left out. Your library and audio files stay as they are.
5. Leave **Key as stored**, or choose **Camelot key** or **Classical key**.
6. Read the dialog **Download rekordbox.xml?**
7. Click **Download** for the full `rekordbox.xml`. **Download changes only** first shows that report. Click it again to save `rekordbox-changes.xml` with the tracks whose fields changed since the last export. **Cancel** writes nothing. The full download stays available. With no earlier export, the changes-only file lists no tracks.

Changes only compares track fields, cues, and the beatgrid. Adding or removing a track in a crate, or renaming a crate, is not a track-field change. The dialog says that our test file shows Import to Collection = Yes updates the key and the comment and keeps cues, grids, and playlists. No changes nothing. That sentence is from a test file, not a live rekordbox run.

Subcrates become nested playlist folders. A crate that has tracks and subcrates becomes a folder, and its own tracks are a playlist of the same name inside that folder. Smart crates become ordinary playlists. Their rules are not copied. The dialog names each rule **Exact**, **Approximate**, or **Impossible**. **Location contains** is **Impossible** and is not rewritten as filename contains. **Freeze today's tracks** writes the tracks Serato had stored. Clear that box and the playlist is empty. A difference between the stored count and the tracks in that playlist is named. That count is not from Rekordbox.

In Rekordbox 6 and 7 the import is **Preferences**, **Advanced**, **Database**, **rekordbox xml**. A track already in the collection stays as it is until you select the tracks in that list, choose **Import to Collection**, and answer **Yes** to **load information from imported library**. That replaces cues, the beatgrid, and tags in Rekordbox.

The same sentences are in [Moving between Serato and Rekordbox](https://github.com/mookiejones/crateCraft/blob/main/docs/coming-from-rekordbox.md). That page keeps **Status: preview.**

From the project folder, the same file and the same report:

```bash
python3 rekordbox.py -o rekordbox.xml
```

### Export again without undoing rekordbox edits

Each confirmed download is remembered next to the app settings. Before the next export, in rekordbox choose **File > Export Collection in xml format**, save it somewhere in your user folder, then paste that file's full path into **rekordbox collection since the last export**. A file outside your user folder, or one that is not `.xml`, is refused. The dialog then compares three ways, with the last export as the base:

- A playlist entry, cue, or tag you removed in rekordbox since the last export stays out.
- A cue or tag you changed only in rekordbox keeps the rekordbox value.
- A value changed in both Serato and rekordbox keeps the rekordbox value, and the dialog names it. Nothing is merged.

A track or playlist that rekordbox does not have is exported as before. The collection file is only read. With no earlier export, the dialog says nothing was compared and this export is remembered for next time.
