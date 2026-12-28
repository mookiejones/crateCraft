# Crates

The navigation highlights the open section. On a window 980 pixels wide or narrower the rail starts mini; use the menu button to open labels. The crate list, track grid, and details share the window so Title, Artist, and BPM stay readable. A saved list width cannot hide the crate list or the details. The crate list header holds the space menu. Search and the field menu sit above the crate actions. Scroll sideways inside the track grid to reach more columns; the search controls and track details stay in place.

<figure>
  <img alt="Crates with Deep House selected and the open track's crate checkboxes." src="images/features/crates.png">
  <figcaption>Example data. Deep House is open, and the track's crate checkboxes are on the right. The space menu is drawn here as an expanded list. In the app it is the native dropdown.</figcaption>
</figure>

```mermaid
flowchart TD
  space["Space: Library, Video, Apple Music, Prepare"] --> crates["Crates"]
  crates --> all["All tracks"]
  crates --> one["One crate"]
  one --> tracks["Checkbox, Play, Title, Artist, BPM, Key, Energy, Genre, Added, Last, Plays, Time"]
  tracks --> tick["Tick a crate on the track"]
  tools["New, Rename, Delete, More"] --> quit["Quit Serato DJ Pro first"]
```

The track list puts a checkbox first, then **Play**. **Title** is the name. A small mark on the title says **Prepped** when the file has cues, Serato has analysed it, and the file is here. **Not prepped** names the missing piece. **Not checked** means that piece could not be checked, and that row is not shown as prepped. Nothing is written. Headers stay over the cells when you scroll. Drag a header edge to resize. The column menu can hide a column. A library larger than 100 tracks pages 100 at a time.

Check two or more rows to rewrite one text field on those tracks. Choose the field, type the value, click **Review**, then **Apply**. Apply stays off until Review matches, the library is writable, and at least one row would change. Check **Write to files too** to also write ID3 and MP4. On a Mac, Finder tags, colors, and the quarantine flag stay on those files. Quit Serato DJ Pro first. History has no checkboxes.

**Crates** is the list on the left. The first row is **All tracks**. That row is the whole space. It is not a crate you can rename. A crate whose tracks are all on a drive that is not plugged in says **Not connected** and is dimmed. Those tracks are not missing. A track row shows **streaming**, **drive offline**, **file missing**, **no path**, or **unknown** in words, with a tip. Color is not the only signal. The words are checked again each time the list loads and are not saved. **New** has **Overwrite a crate with the same name**, and it starts off.

The space menu shows **Library**, **Video**, **Apple Music**, and **Prepare**. Each space has its own crates. Switching space returns you to **All tracks**. The address bar keeps the open view and crate (`#library/crates` for All tracks). Refresh and Back restore that screen.

**Find a crate** keeps a parent visible when a nested name matches. **Order** is Serato's own order. **Name** is alphabetical. **Added** is the date the crate was created. A long crate list scrolls inside that pane. Collapsing the navigation drawer leaves crate names in the main column.

**Pin crate** under **More** keeps a crate in a **Pinned** strip above the crate list for one-click jumps on a gig night. **×** beside a pin, or **Unpin crate**, takes it off the strip. The crate stays. Pins are saved on this computer for this library and space, survive a restart, and do not write Serato, so they work while Serato is open. A pinned crate deleted in Serato drops off the strip.

**New**, **Rename**, and **Delete** stay on the crate action row. A chip on that row names the live library and each complete snapshot. **Color**, **Preset**, **Tree**, **Sync folder**, **Local copy**, **Auto cues**, **Cull**, **Swap streaming**, **Venue repeats**, **Pin crate**, **Leave crate alone**, and the rest sit under **More**. **Leave crate alone** keeps that crate out of a bulk rename, a folder move, and a duplicate merge, including the five-item sample. The receipt lists it. Stored tracks in a smart crate stay too. **Split**, **Save view**, and **Export** sit under **More** above the track list. **Export** previews the M3U. Tracks on the **Never export** list are named and left out. **Include Never export tracks this time** puts them in that one file.

Quit Serato DJ Pro before **New**, **Rename**, **Color**, or **Delete**. When Serato is open, a notice under the top bar says edits stay off.

| Button | What you do |
| --- | --- |
| **New** | Type **New crate name**. The crate is created inside the one you had selected. **All tracks** puts it at the top. **This stick is from another library** starts off. Leave it clear and a stick from another library is left as it was. Check it, then confirm, and the app saves a copy of that stick's crates before it writes. |
| **Rename** | Type **Rename crate**. The tracks stay. |
| **Color** | Type one of `none`, `red`, `orange`, `yellow`, `green`, `blue`, `purple`, `pink`. |
| **Delete** | Confirm in the dialog. Nested crates go too. The tracks stay in the library. |
| **Preset** | Choose Mixes with a key, BPM range, Not played lately, or Custom rules. Preview, then Create crate. When the rules fit, this is a live smart crate with Live Update off. Check **Live Update** when Serato should re-check it. Mixed AND/OR, play history, and a crate limit stay a copy crate whose name ends in ⟳. |
| **Tree** | Choose BPM bands, Keys, Genres, or Genre families. Preview, then Create tree. Empty subcrates are not made. Optional **Only tracks in** limits to the selected crate. |
| **Sync folder** | Type a folder path. Preview, then confirm. Library tracks whose files sit in that folder are added. Files that are not in the library stay skipped. Optional subcrates map each subfolder to a child crate. Optional full remove takes out members a sync put there whose files left that crate's folder; a track you added in Serato stays. A track you removed in Serato after a sync is not added back. |
| **Local copy** | Preview, then **Make local copy**. The new crate holds only the local tracks. Streaming tracks stay in the original. Tracks on the Never export list stay out, and the preview names them. The copy sits under `_crateCraft generated` / `Local copies`. A crate that is already local, all streaming, or already a generated copy is not written. |
| **Cull** | Hear one track at a time. **Keep** leaves it out. **Cull** marks it. **Confirm** adds the marked tracks to a crate named Cull. Files stay, and the tracks stay in this crate. Quit Serato first. |
| **Swap streaming** | Preview streaming rows in this crate. A local file matches only when the artist and title are the same, including text in brackets, and the length is within 2 seconds. Two matches are left alone. If the crate already holds the local file, the streaming row stays. **Swap streaming** writes after confirm. Crate order stays. **Undo** puts the crate back. Quit Serato first. |

There is no drag and drop. This app does not move an existing crate to a new parent. **New** does not make a smart crate. **Preset** writes one when the rules fit what Serato stores. You can still make one in Serato, then edit the rules here.

A smart crate shows **smart**. You cannot tick it in the track's crate list. Putting a crate inside it says **A smart crate cannot contain another crate.** Adding a track by hand says **Smart crates choose their tracks from rules.**

**Local copy** under **More** makes a crate of the local tracks in the selected crate. Streaming tracks stay in the original. The copy is named with `local` under `_crateCraft generated` / `Local copies`. Quit Serato first. A re-run replaces only that copy.

**Tonight crates** on **Ready** (under Gig) builds **Newest adds**, **Most played**, and by-decade crates under `_crateCraft generated` / `Tonight`. Quit Serato first. A re-run replaces only that Tonight folder. Crates you made yourself stay put. **Undo tonight crates** puts the library back to before that write when nothing else has changed since. Confirm first. Quit Serato first.

**Ready** can warn when this space has 10,000 tracks or more and **Player** is **XDJ-1000MK2**. TIME, HOT CUE BANK, FILE NAME, and BITRATE have no precomputed list, so that deck may freeze. In rekordbox, set those four to Inactive under Preferences › Category. The check does not change rekordbox or a USB stick. It names only that deck.

**Copy smart crates** on **Check drive** writes the rules and the current tracks into that drive's `_Serato_` folder. On another computer, click **Restore smart crates**, then **Restore**. A rule that cannot be rebuilt becomes a normal crate named in the preview. Quit Serato first.

To put a song in a crate, open the track, find **Crates**, and tick a normal crate. The audio file stays where it is. Moving, renaming, or trashing the file is [Organizing files](Organizing-Files).

**Use in crates** puts another track in every normal crate this one is in, at the same position. Both tracks can stay, or you can then take this one out of those crates. Smart crates and the space list stay as they are. The audio files stay. Merge copies is the tool that folds duplicates into one library row.
