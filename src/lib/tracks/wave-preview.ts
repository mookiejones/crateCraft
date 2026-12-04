/**
 * Waveform thumbnails for the crate list and the click-to-preview maths (#541).
 *
 * Thumbnails come from GET /api/waveform/thumb, which reads only the local
 * waveform cache and never decodes audio. A track with no cached waveform
 * has no thumbnail. Nothing is written.
 */

import { readJSONOr } from "../api";

export interface WaveThumb {
  available: boolean;
  duration_ms: number;
  points: number[];
}

const EMPTY: WaveThumb = { available: false, duration_ms: 0, points: [] };
const thumbs = new Map<string, Promise<WaveThumb>>();

/**
 * Where a click on the thumbnail starts playback.
 *
 * @param fraction Click position from 0 (left edge) to 1 (right edge).
 * @param durationMs Track length in milliseconds.
 * @returns Seconds, clamped so playback never starts past the last second.
 */
export function previewSeconds(fraction: number, durationMs: number): number {
  if (!Number.isFinite(fraction) || !Number.isFinite(durationMs) || durationMs <= 0) return 0;
  const clamped = Math.min(1, Math.max(0, fraction));
  const seconds = (clamped * durationMs) / 1000;
  const last = Math.max(0, durationMs / 1000 - 1);
  return Math.round(Math.min(seconds, last) * 10) / 10;
}

/**
 * Fetch, once per id and space, the cached-waveform thumbnail.
 *
 * @param id Track id.
 * @param space Library space.
 */
export function loadThumb(id: number, space: string): Promise<WaveThumb> {
  const key = `${space}\u0000${id}`;
  let pending = thumbs.get(key);
  if (!pending) {
    const params = new URLSearchParams({ id: String(id), space });
    pending = Promise.resolve()
      .then(() => fetch(`/api/waveform/thumb?${params.toString()}`))
      .then(async (response) => (response.ok ? readJSONOr<WaveThumb>(response, EMPTY) : EMPTY))
      .catch((): WaveThumb => EMPTY);
    thumbs.set(key, pending);
  }
  return pending;
}

/** Forget fetched thumbnails, so a newly cached waveform shows up. */
export function resetThumbs(): void {
  thumbs.clear();
}
