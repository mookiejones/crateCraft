# Playback

Play a track that is already in the library. The sound stays on this computer. The request uses the track's library id.

Double-click a row, press **Enter**, or click **Play**. **Enter** on the list plays the selected track. **Enter** on a focused row plays that row. The list Play button and the detail Play button share one player. Click **Play** on the playing track to pause. Click **Play** on another row to start that track. Both buttons show Play or Pause.

After a track loads, the top bar is the deck. In a wide window it shows a zoomed waveform, a whole-track overview, pads 1–8, and **Play**, the title, and the time in the blank next to the pads, between the Serato chip and Help. Click a pad that has a cue to jump there. Empty pads do nothing. Zoom sits on the wave. A window narrower than 980px keeps **Play**, the title, a 32px wave, and the time. Pause keeps that bar. It hides again when there is no current track. When a track ends, the next row in the list starts.

The detail pane lists cue times under **Cue points**. Chips jump to each section. A track with no cues, loops, or beatgrid says **No cue points**. **Hide** keeps that section closed on the next track.

The waveform in the top bar is the same SWF1 view. Lows are red, mids are green, and highs are blue. Click or drag it to move through the track.

If the file has no waveform, the bar says **Waveform unavailable for this format**. The track still plays.

**Play** and **Pause** are one button. Its name changes with the state. Hover a player control, or tab to it, and a note names the action. A filled cue pad's note names the jump and the cue. The pad nearest the playhead is marked. **W**, **Space**, **Left**, and **Right** are written there when they apply.

**W** or **Space** plays or pauses. When nothing is playing, it starts the selected track. It does nothing while you are typing in a field. **Alt+E** or **Left** moves 5 seconds back. **Alt+R** or **Right** moves 5 seconds forward. **1** through **8** jump to that cue pad. They do not set or delete a cue. The other playback keys are in [Keyboard shortcuts](Keyboard-Shortcuts).

Playback does not change the audio file and does not add a history row. If the track is not in the library, or the file is missing, the bar says **Not in the library or file missing**. If the window cannot play the file, the bar says **This file cannot be played in this window.**

Music behind a shortcut folder still plays, including when that folder points at another disk. A shortcut that points at a file outside the folder named in the library does not.

The server builds a waveform for the same library id. WAV, AIFF, FLAC, MP3, and OGG are decoded here. M4A, AAC, and ALAC are decoded by the Mac or Windows audio system. On Linux they need ffmpeg already installed on this computer. This app does not include ffmpeg. Without a decoder the waveform is unavailable and the track still plays. A 60-minute stereo 44.1 kHz WAV is analyzed in 7.9 seconds and cached next to the app settings. The Serato folder and the audio file are not changed.

## Key changes

Serato keeps one key per track, and a song that modulates gets an average. Under the cue points in the track detail pane, **Key changes** shows where the key really sits.

1. Open a track.
2. Click **Show key changes**.

The first time, crateCraft listens to the file on this computer, which takes a few seconds. Each key is listed with its start and end time, its Camelot code, and its name, next to the key Serato stores. While that track plays, the line **Now playing in** names the key at the playhead. **Analyse again** forgets the saved result and listens again.

The results are kept in `key-timelines.json` beside crateCraft's settings, and a file is listened to again only when it changes. Serato's key field, the library, and the audio file are not changed. A key change shorter than 16 seconds is folded into the key around it.

## Preview from the crate list

The **Preview** column in a crate list is a small waveform. Click a point to hear the track from there. Keys 1 to 9 jump to 10% to 90%. It uses crateCraft's waveform cache, so a track that has never been opened shows a flat line until it has been. Nothing is written to the audio file or to Serato.

**More › Sort by sound** orders the open list so each track sounds most like the one before it, starting from the selected track. Tracks with no cached waveform go to the end. **More › Undo sound sort** puts the previous sort back. The order is only on screen.
