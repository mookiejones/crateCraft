# Carried tags

**Carried tags** fills a blank BPM, key, or cue list from a rekordbox collection XML. The source and the match method stay on this computer, next to settings. Recording that provenance does not write the Serato library.

The note under the heading says **Fill a blank BPM, key, or cue list from a rekordbox collection. A weak artist + title + length match is labelled and is not applied unless you include it. Quit Serato and rekordbox first.**

This view covers the whole space. Checking the list does not write anything.

## Fill blank values

1. Open crateCraft.
2. Click **Health** in the drawer, then **Carried tags**.
3. Type the full path of a rekordbox collection `.xml` file in your user folder.
4. Click **Check again**. The report says **filled from** that file and names the match: path, path tail, or artist + title + length.
5. A weak artist + title + length match is labelled. Leave **Include weak matches** off unless you want those rows.
6. Tick **Include** on each track you want filled. A track you leave out stays as Serato has it.
7. Click **Apply fills**. The page shows the plan. Nothing is written until you confirm.
8. Click **Confirm apply**. Quit Serato and rekordbox first.

crateCraft saves a snapshot, writes only blank fields, and reads them back. If a value does not read back, the snapshot is put back and the page says so. A BPM, key, or cue list Serato already has stays. A WAV file is not given cues. The report says those cues were left alone, and the file stays as it was.

A later apply on the same track keeps the earlier filled BPM, key, or cues on the record.

**Restore filled values** puts back only the values crateCraft filled. Quit Serato first. A value you changed afterwards stays. Original Serato values stay.

**Undo last write** puts that snapshot back, including the record of what was filled.

The Rekordbox export loss report also says **filled from** the collection for a carried value that is still in the library.

When nothing blank can be filled, the report says **No blank BPM, key, or cues can be filled from that collection.**

While Serato has the library open, **Apply fills** and **Restore filled values** stay off. **Check again** still runs.
