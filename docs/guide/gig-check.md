# Ready

**Ready** is a read-only gig check. It scores the library and lists what is holding it back. It does not change the library, the crates, or the audio files. If Serato DJ Pro is open, Ready asks you to quit first so today's crates are included. **Continue anyway** still runs the check, and the report says it may be missing today's crates. **Not now** leaves the check unrun. Quit Serato and press **Check again** so the next check reads the crates Serato writes when it quits.

## Run the check

1. Open crateCraft.
2. Click **Gig** in the drawer, then **Ready**.
3. Click **All tracks** to check the space, or click one crate to check that crate and the crates inside it. The sheet heading names the view. **Scope** under it shows All tracks or the crate. **All tracks** on that chip checks the whole space.
4. Walk the six steps: **Drives**, **Missing files**, **Cloud-only**, **Streaming**, **Empty crates**, and **Since last gig**. Each step says **Step N of 6**. One button names the thing to do, such as **Locate missing files**. **Back** returns to the previous step. **Exit gig check** leaves the check. Lists sit in groups you can open and close. Tab to a group heading, then Enter or Space to hide or show it.
5. Read the score on each step. It shows the number out of 100, such as **72/100**, and **✓ Ready** or **✕ Not ready**. Color is not the only signal. **Ready** means the score is at least 70 and nothing below is a hard stop. **Not ready** means do not treat the crate as ready to play.
6. The last screen says whether you are ready for the gig, the score, the crate, and the time of the check. **Check again** after you plug a drive back in or move a file. The new check reads the drives again. A drive that is plugged in is not still called **drive offline**. The report stays up while the new check runs. If the page cannot reach the library server, it says **Couldn't reach the library server. Check it's running, then press Check again**.

## Safe to update?

**Safe to update?** sits under the score on every step. It does not change the score. It does not update Serato, macOS, Windows, or firmware.

**Yes** means this Serato version, this system, and the connected hardware are on the cleared list.

**Not cleared** means do not update before the gig. macOS 27 needs Serato DJ Pro or Lite 5.1.0 or newer. Hardware Serato still marks as in testing is not cleared.

**Unknown** means this check cannot say the combo is safe. Unknown does not turn **✕ Not ready** on by itself. When no connected hardware is listed, the answer stays Unknown.

When Serato has a newer version that crateCraft has not checked yet, the answer is Unknown and the line names it. Serato 5.2.0 has been checked. Its library header is the same user_version 203 as Serato 5.1.0, and writes stay on when Protect Library is off. A later release that has not been checked still makes the answer Unknown and names that version. If you update to one of those, crateCraft stays read-only until that library has been checked. Your crates and cues are not changed by that.

A line can also say a Serato or system release came out in the last 7 days. That warning can show even when the answer is Yes. Wait until after the gig.

**Serato downloads**, **macOS 27 hardware note**, and **Lexicon DJ software updates** open those pages in the browser. crateCraft does not download Serato and does not read the Lexicon page.

## Older deck

**Player** sits next to **Check again**. **Not chosen** is the default. That choice does not warn.

Pick **XDJ-1000MK2** when that deck will play this library. When the space has 10,000 tracks or more, Ready shows a warning on every step. The warning names TIME, HOT CUE BANK, FILE NAME, and BITRATE. Those four root categories have no precomputed list, so that deck may scan every track and freeze. In rekordbox, open **Preferences › Category** and set those four to **Inactive**.

The count is every track in the space. A crate you selected does not shrink the count. A library under 10,000 tracks shows no warning. An empty library shows no warning. **Not chosen**, **Common club players**, and every other player in the list show no warning. The warning names only the XDJ-1000MK2.

This check does not change rekordbox. It does not write a USB stick. The score does not drop because of this warning.

## USB stick presets

**USB stick presets** sits on Ready. Save a named pack, such as **Black tie** or **House party**: the crates, the music folder on the stick, whether to write Serato crates and rekordbox playlists, and player settings remembered on this computer. **Preview stick write** lists what would change and writes nothing. **Clear playlists already on the stick** starts off. Apply asks before clearing. Cancel leaves those playlists. A playlist with the same name is updated in place. With no earlier record of that write, tracks already on the stick stay, and a track missing from that playlist is not added back. Writes stay inside `_Serato_`, `PIONEER`, and the music folder you chose. Other folders on the stick stay. An archive drive is refused. The stick is never formatted. APFS, NTFS, and a read-only stick are refused. Preview warns on exFAT and on FAT32 with a GUID map. Quit Serato and rekordbox first. **Undo preset write** puts the stick back if it has not changed since. **Finish last write** continues a write that stopped before verify.

## Rebuild stick

**Rebuild stick** sits on Ready. After a successful USB stick preset write, the last good layout is saved on this computer. Pick that layout and a blank gig or backup stick. **Preview rebuild** lists the files that would be written and names source tracks that are missing locally. The original stick is not needed. APFS, NTFS, and a read-only stick are refused. The stick is never formatted. See [Rebuild stick](rebuild-stick.md).

## Lost and found

**Lost and found** sits on Ready. Tick **Write a lost-and-found file**, enter a name and phone (or other contact), and pick a gig or backup stick. Preview first. The file is written only after you confirm the stick. An existing `LOST AND FOUND.txt` stays until you confirm a replace. The library and the export databases are not changed. See [Lost and found](lost-and-found.md).

## Tonight crates

**Tonight crates** sits next to **Check again** on Ready. One confirm builds ready-to-play crates under **`_crateCraft generated` / `Tonight`**: **Newest adds**, **Most played**, and one crate per decade from the year field. Quit Serato DJ Pro before confirm. A re-run replaces only that Tonight folder and the crates inside it. Crates you made yourself stay put. An empty plan does not write. **Undo tonight crates** puts the library back to before that write. It is refused if anything else changed since, and it does nothing until you confirm. Quit Serato first.

The same check from a terminal, in the repository directory:

```bash
python3 gig_check.py
```

`--crate` is a crate id, or `all`. `--space` selects the space. The default space is Serato Library. `--target` is a player id, or `unknown`. The default is `unknown`. `xdj-1000mk2` is the only id that can show the older-deck warning. The command prints the report. It does not write a file.

## Library still readable

Ready re-parses `database V2`, the crate files, and a sample of Serato tags. A file that does not parse is listed once under **Parse problems**, with the crate name, `database V2`, or the track. A track stored relative to your home folder is included in that sample. **Show** opens that crate or track. The check does not repair the file and does not change the audio.

**Restore last good snapshot** opens the usual restore plan for the newest snapshot that still parses. Quit Serato first. Nothing is written until you confirm. A snapshot is saved before the restore, and the restore can be undone. The usual restore keeps a crate added after that snapshot. If that crate still does not parse, Ready names it again.

If there is no good snapshot, Ready says so and does not write. **Open Salvage** goes to Backups if you want to rebuild a partly readable file instead of restoring.

## Holding it back

The list under **Holding it back** is each reason the score is not 100.

| What you see | What to do |
| --- | --- |
| **Not ready**, and a drive name, with the words **drive offline** | Plug that drive in, then **Check again**. Tracks on it are not listed as missing files. The drive is named once. |
| **Not ready**, and missing files, with the words **file missing** | Each missing path is listed under **Missing files**. The drive is connected and the file does not open. [Missing files](missing.md) is where you point a track at a file that moved. |
| **Not ready**, and tracks with **no path** | The track has no file path and no drive location. Those lines stay on the missing step and are not mixed into the missing-file list. |
| **Not ready**, and cloud-only files | The path is in the library, but the audio is not fully on this computer. **Download** on [Cloud-only](cloud-only.md) reads each file after you confirm. The list itself does not download them. A cloud placeholder is not a missing file. |
| A file that could not be checked, with the word **unknown** | The check cannot tell whether the audio is on this computer, so it is not counted as local and it is not a missing file. An unsupported cloud folder is never treated as local. Nothing was changed. |
| A streaming track, with the word **streaming** | Apple Music tracks play only while you are logged in to Apple Music. They are counted on their own, not as missing files. |
| An empty crate | The line is **Serato may delete this crate when it closes.** Put a track in the crate if you want to keep it. Serato's own clean-up note describes empty crates disappearing after quit, and that note does not name a version. The Serato DJ 4.0 crate page does not say they are deleted. |
| **No snapshot in the last 7 days** | The score drops. A snapshot from the last 7 days does not drop it. |
| **No snapshots yet** | Nothing has been saved to compare with this library, so there is no list of what changed. The score still drops, because there is no snapshot from the last 7 days. Open **Backups** and click **Take a backup**. |
| **Snapshots could not be read.** | The snapshot store beside the library did not open. The score drops as if there were no recent snapshot. Open **Backups** to see what is wrong. |

A missing drive, or a missing file in the crate you selected, is **Not ready** even when the number would otherwise pass.

## Loudness in this crate

With a crate selected, Ready compares each track's loudness with the rest of that crate. A track 6 LU or more quieter or louder than the crate's middle value is listed under **Loudness in this crate** and adds one line to **Holding it back**. That line takes 1 point per track, at most 4, and is never **Not ready** on its own.

The first time, nothing is measured yet, so nothing is flagged. Click **Measure loudness** to read the audio of the tracks that have no value yet. It can take a few seconds per track. The values are kept in `loudness-cache.json` beside crateCraft's settings and are measured again only when a file changes. The audio files, Serato, and the stick are not changed.

A crate needs at least three measured tracks before anything is compared. When half the crate or more sits far from the middle, nothing is flagged. Structure flags (a long intro in a crate of cold opens) need section analysis, which is not built yet; the block says so.

`python3 gig_check.py --crate ID --loudness` prints the same block.

## Set spacing

With a crate selected, Ready lists two versions of the same song in that crate, such as the original and a remix or edit, and the same artist on two tracks that sit next to each other. The warning is under **Set spacing**. It also adds one line to **Holding it back**. That line takes 0 points and is never **Not ready** on its own.

The check reads titles, artists, and crate order. It does not remove, hide, or reorder a track, and it does not write a crate. **All tracks** does not run this check, because a whole space has no set order. This is not the venue repeat guard, which flags tracks already played at a venue.

`python3 gig_check.py --crate ID` prints the same block.

## What changed

**Check drive** sits beside this check in the same rail group. Pick a connected drive that has a `_Serato_` folder. The report is read-only. An unplugged drive is named and is not treated as a missing file. **Lossless masters** writes WAV or AIFF copies of lossless masters onto a gig or backup stick. The masters stay in the library. A file that cannot be turned into that format is named and left out. A shifted beatgrid puts the stick back. See [Lossless masters](lossless-masters.md). **Rekordbox stick databases** snapshots the four rekordbox files and restores them in official order. Audio is not covered. See [Rekordbox stick databases](rekordbox-stick.md). **Clone to a second USB** clones that stick onto a second USB, or copies selected crates or playlists, without writing the source stick or the laptop library. Preview first. **Back up this stick** copies the stick's music and `_Serato_` to another drive or disk image without writing the stick. A folder that cannot be read is not marked backed up. **Review stick cues** and **Import empty pads** sit under the report. Review writes nothing. Import copies cues into empty pads and does not replace a cue you already have. See [Check a portable drive](files.md#check-a-portable-drive) and [Back up this stick](files.md#back-up-this-stick).

**Cloud-only** sits beside this check in the same rail group. It lists tracks whose audio is still in the cloud, and files the check could not prove are on this computer. The list does not download them. **Download** reads each cloud-only file after you confirm. See [Cloud-only](cloud-only.md).

**Tempo drift** sits beside this check in the same rail group. It lists tracks whose tempo wanders or that look live, so you can give them a flexible beatgrid. It needs a crate. See [Tempo drift](tempo-drift.md).

**BPM check** sits beside this check in the same rail group. It flags a stored BPM that is about half or double the rest of the crate, then **×2** or **÷2** writes only that BPM after you confirm. The beatgrid is left alone. It needs a crate. See [BPM check](bpm-check.md).

**FLAC seek tables** sits beside this check in the same rail group. It lists FLAC files with no seek table. **Add seek tables** writes a table into existing padding after you confirm. See [FLAC seek tables](flac-seek.md).

**Won't play** sits beside this check in the same rail group. Pick a CDJ or XDJ, or Common club players. The list names tracks that player will refuse, with a reason and what to do. A file that could not be read stays unknown. The check only reads headers. See [Won't play](wont-play.md). **djay view** lists the crates, tracks, and cues djay Pro will leave out. It only reads. See [djay view](djay-view.md). **Prep for gig** sits in that same group. See [Prep for gig](prep-for-gig.md). **Stale stick** compares an already-exported stick with the current crates and writes nothing. See [Stale stick](stale-stick.md). **Playlist drift** compares Device Library playlists with OneLibrary playlists on a rekordbox stick and writes nothing. See [Playlist drift](playlist-drift.md).

When a snapshot exists, **Since last gig** lists crates, cues, beatgrids, and tags that differ from the latest one. Title, artist, BPM, and key show the old value and the new value. The snapshots are the ones in **Backups**. The check compares the library copy and the cues and beatgrids saved in that snapshot with the library now. **Revert** opens the restore plan for that snapshot. Confirm stays off while Serato is running. The plan is a dry run; nothing is written until you confirm. With no snapshot, that section says **No snapshots yet**.
