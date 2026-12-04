/**
 * Auto-cue batch sentences and request bodies (#111). Pure.
 *
 * The server owns the template and every write. This module only words the
 * preview and builds POST /api/auto-cues bodies.
 */

import { t } from "../i18n";

export type AutoCueStatus =
  | "ready"
  | "has_cues"
  | "no_beatgrid"
  | "too_short"
  | "missing"
  | "unsupported"
  | "corrupt"
  | "protected";

export interface AutoCuePad {
  index: number;
  start_ms: number;
  name: string;
  color: string;
}

export interface AutoCueTrack {
  id: number;
  name: string;
  artist: string;
  status: AutoCueStatus;
  cues: AutoCuePad[];
}

export interface AutoCuesReply {
  crate: number;
  tracks: AutoCueTrack[];
  counts: Record<AutoCueStatus, number>;
  ready: number;
  limit: number;
  template: string[];
  preview?: boolean;
  written?: boolean;
  snapshot_id?: string | null;
  written_ids?: number[];
}

/**
 * Whether Add cues can run.
 *
 * @param reply Last preview, or null while loading.
 * @returns True when at least one track is ready and the batch fits.
 */
export function autoCuesCanApply(reply: AutoCuesReply | null): boolean {
  return reply !== null && reply.ready > 0 && reply.ready <= reply.limit;
}

/**
 * One-line summary of the preview.
 *
 * @param reply Preview reply.
 */
export function autoCuesSummary(reply: AutoCuesReply): string {
  if (reply.ready === 0) return t("autoCues.none");
  if (reply.ready > reply.limit) return t("autoCues.tooMany", { ready: reply.ready, limit: reply.limit });
  return t("autoCues.summary", { ready: reply.ready, total: reply.tracks.length });
}

/**
 * Why other tracks are left alone, or an empty string when none are.
 *
 * @param reply Preview reply.
 */
export function autoCuesSkipped(reply: AutoCuesReply): string {
  const counts = reply.counts;
  const other =
    counts.too_short + counts.missing + counts.unsupported + counts.corrupt + counts.protected;
  if (counts.has_cues + counts.no_beatgrid + other === 0) return "";
  return t("autoCues.skipped", {
    cued: counts.has_cues,
    gridless: counts.no_beatgrid,
    other,
  });
}

/**
 * Pad names and times for one ready track, such as `Start 0:00 · +16 bars 0:32`.
 *
 * @param track Ready track.
 * @param label Formats milliseconds.
 */
export function autoCuesLine(track: AutoCueTrack, label: (ms: number) => string): string {
  return track.cues.map((cue) => `${cue.name} ${label(cue.start_ms)}`).join(" · ");
}

/**
 * POST body for preview or a confirmed apply.
 *
 * @param action `preview` or `apply`.
 * @param space Library space.
 * @param crate Crate id.
 */
export function autoCuesBody(
  action: "preview" | "apply",
  space: string,
  crate: number,
): Record<string, unknown> {
  return action === "apply"
    ? { action, space, crate, confirm: true }
    : { action, space, crate };
}
