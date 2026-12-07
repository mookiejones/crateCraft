# Cull

**Cull** is under **More** on the crate row. It walks the selected crate one track at a time so you can hear a short preview, then mark the tracks you want in a crate named Cull.

Cull adds those tracks to the Cull crate. It does not delete files, and it does not remove them from this crate. Cues, tags, and the audio stay as they are.

## Walk the crate

1. Select a crate. **All tracks** is not a crate.
2. Click **More**, then **Cull**.
3. Read the track. **Keep** leaves it out and moves on. **Cull** marks it and moves on. The count shows how many are marked.
4. **Back** returns to the previous track. **Keep** on a track you already marked takes it off the list.

**Confirm** stays off until at least one track is marked. **Cancel** and Esc close the dialog and write nothing.

## Previews

The three preview buttons play the open track. They do not change the file.

| Button | What you hear |
| --- | --- |
| **Intro** | The track from the start. |
| **32 bars** | The first 32 beats, from the start. The length comes from the beatgrid, or from the stored BPM when the beatgrid has none. The button stays off, and the dialog says why, when there is no usable BPM. |
| **Drop** | The hot cue whose name contains drop. If none of the names match, the last hot cue. The button stays off, and the dialog says why, when the track has no hot cue. |

## Save the batch

This writes the library. Quit Serato DJ Pro first.

1. Mark the tracks.
2. Click **Confirm**.

The app creates a crate named Cull in this space when that name is not already there. When a crate named Cull is already there, the marked tracks are added to it. A second confirm with nothing new does not write. An empty list does not write.

**Undo** in the same dialog puts the library back to before that write when nothing else has changed since. Quit Serato first.
