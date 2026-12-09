# Play a track

Play a file that is already in the library. The app streams it from this computer. It does not upload the file, write to it, or add a Serato history row. The request uses the track's library id. A filesystem path is not accepted.

1. Click a track.
2. Double-click the row, press **Enter**, or click the play button on the row. **Enter** on the list plays the selected track. **Enter** on a focused row plays that row. In the detail pane, click **Play**. The list Play button and the detail Play button share one player. Click **Play** on the playing track to pause. Click **Play** on another row to start that track. Both buttons show Play or Pause.
3. After a track loads, the top bar is the deck. In a wide window it shows a zoomed waveform, a whole-track overview, pads 1–8, and **Play**, the title, and the time in the blank next to the pads, between the Serato chip and Help. Click a pad that has a cue to jump there. Empty pads do nothing. Zoom sits on the wave. A window narrower than 980px keeps **Play**, the title, a 32px wave, and the time. Pause keeps that bar. It hides again when there is no current track.

When a track ends, the next row in the list starts. The last row stops.

Cue points from the file sit on pads 1–8 in the top bar. Click a pad that has a cue to jump there. Empty pads do nothing. The detail pane lists cue times under **Cue points**. There you can rename, recolor, move, delete, set at the playhead, and swap hot cues 1–8; **Apply** writes the audio file after a snapshot while Serato is quit. On a Mac, Finder tags, colors, and the quarantine flag stay on that file. Chips jump to each section. A track with no cues, loops, or beatgrid says **No cue points**. **Hide** keeps that section closed on the next track. The name shows in that list. Hover a filled pad, or tab to it, and the note names the jump and the cue. The pad nearest the playhead is marked. A screen reader still hears Cue point and the number. A track with no cues has empty pads.

The waveform in the top bar is the same SWF1 view. Lows are red, mids are green, and highs are blue. The brighter core is the sustained level. The fainter edge is the peak. Click it, or drag, to move through the track. Zoom sits on the wave in a wide window.

If this computer cannot build a waveform for the file, the bar says **Waveform unavailable for this format**. The track still plays.

**Play** and **Pause** are one button. Its name changes with the state.

**W** or **Space** plays or pauses. When nothing is playing, it starts the selected track. It does nothing while you are typing in a field. **Alt+E** or **Left** moves 5 seconds back. **Alt+R** or **Right** moves 5 seconds forward. **1** through **8** jump to that cue pad. They do not set or delete a cue. The other playback keys are in [Keyboard shortcuts](shortcuts.md).

If the track is not in the library, or the file is missing, the bar says **Not in the library or file missing**. If this window cannot decode the file, the bar says **This file cannot be played in this window.**

MP3, M4A, AAC, ALAC, FLAC, WAV, AIFF, and OGG are the types the server will send.

The server can also build a frequency-colored waveform for that same library id. WAV, AIFF, FLAC, MP3, and OGG are decoded on this computer. M4A, AAC, and ALAC are decoded by the audio system on a Mac or a Windows PC. On Linux they are decoded when ffmpeg is already installed. This app does not include ffmpeg. If the file still cannot be read, the waveform says it is unavailable and playback still works. A 60-minute stereo 44.1 kHz WAV is analyzed in 7.9 seconds. The result is cached beside the app settings, not inside the Serato folder, and the audio file is not changed. Cue points on pads 1–8 can be edited from the detail pane through **Apply**. Loops and the beatgrid are still view-only.

Music that lives behind a shortcut folder still plays, including when that folder points at another disk. A shortcut that points at a file outside the folder named in the library does not.

## Key changes

Serato keeps one key per track, and a song that modulates gets an average. Under the cue points in the track detail pane, **Key changes** shows where the key really sits.

1. Open a track.
2. Click **Show key changes**.

The first time, crateCraft listens to the file on this computer, which takes a few seconds. Each key is listed with its start and end time, its Camelot code, and its name, next to the key Serato stores. While that track plays, the line **Now playing in** names the key at the playhead. **Analyse again** forgets the saved result and listens again.

The results are kept in `key-timelines.json` beside crateCraft's settings, and a file is listened to again only when it changes. Serato's key field, the library, and the audio file are not changed. A key change shorter than 16 seconds is folded into the key around it.
