/**
 * Preview times and confirm gate for a keep-or-cull pass (#527).
 *
 * The keep-or-cull idea is from SongSwipe (MIT). This module does not
 * reuse that source. Times are computed here for the page tests. The
 * dialog plays the starts the server already returned.
 */

export interface CullCue {
  index: number;
  start_ms: number;
  name: string;
}

export interface CullTrack {
  id: number;
  title: string;
  artist: string;
  path: string;
  intro_seconds: number;
  bars_32_seconds: number | null;
  bars_32_reason: string | null;
  drop_seconds: number | null;
  drop_reason: string | null;
}

export interface CullList {
  ok?: boolean;
  preview?: boolean;
  written?: boolean;
  crate: number;
  space?: string;
  tracks: CullTrack[];
}

export interface CullWrite {
  ok?: boolean;
  preview?: boolean;
  written?: boolean;
  undone?: boolean;
  ids?: number[];
  added?: number[];
  snapshot_id?: string | null;
  cull_id?: number | null;
  created?: boolean;
  name?: string;
}

/** Intro always starts at the beginning of the file. */
export function introSeconds(): number {
  return 0;
}

/**
 * Length of a 32-beat preview, in seconds.
 *
 * A usable BPM is a finite number above 0 and at most 999. Anything else,
 * including a missing BPM, returns null so the control stays off.
 *
 * @param bpm Stored BPM or the last beatgrid marker BPM.
 * @returns `32 * 60 / bpm`, or null when the BPM cannot be used.
 */
export function bars32Seconds(bpm: number | null | undefined): number | null {
  if (typeof bpm !== "number" || !Number.isFinite(bpm) || bpm <= 0 || bpm > 999) return null;
  return (32 * 60) / bpm;
}

function hotCues(cues: readonly CullCue[]): CullCue[] {
  return cues.filter(
    (cue) => typeof cue.index === "number" && Number.isInteger(cue.index) && cue.index >= 0 && cue.index <= 7,
  );
}

/**
 * Start of the drop preview, in seconds.
 *
 * A hot cue whose name contains "drop" wins. Several matches use the
 * lowest pad, then the earlier time. With no such name, the last hot cue
 * is used. Memory cues and an empty pad list return null.
 *
 * @param cues Cue points on the track. Index 0–7 are hot cues.
 * @returns Start time in seconds, or null when there is no hot cue.
 */
export function dropSeconds(cues: readonly CullCue[]): number | null {
  const hot = hotCues(cues);
  if (hot.length === 0) return null;
  const named = hot.filter((cue) => cue.name.toLowerCase().includes("drop"));
  const pool = named.length > 0 ? named : hot;
  const pick = pool.slice().sort((a, b) => {
    if (named.length > 0) return a.index - b.index || a.start_ms - b.start_ms;
    return b.index - a.index || b.start_ms - a.start_ms;
  })[0];
  return pick ? pick.start_ms / 1000 : null;
}

/**
 * Confirm stays off until at least one track is marked.
 *
 * @param count Tracks marked in this pass. Nothing has been written.
 * @returns True when confirm may be pressed.
 */
export function confirmEnabled(count: number): boolean {
  return count >= 1;
}
