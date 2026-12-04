/**
 * Key timeline requests and words (#540).
 *
 * GET /api/key-timeline reads the local cache only. POST `analyze` decodes
 * the file once and caches the result beside settings; POST `rebuild`
 * forgets it. The Serato key field is never written.
 */

import { postJSON, readJSONOr } from "../api";
import { t } from "../i18n";

export interface KeySegment {
  start: number;
  end: number;
  key: string;
  name: string;
  confidence: number;
}

export interface KeyTimelineReply {
  available: boolean;
  cached?: boolean;
  duration?: number;
  segments?: KeySegment[];
  changes?: number;
}

const NOT_YET: KeyTimelineReply = { available: false };

/** `m:ss` for a time in seconds. */
export function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

/**
 * The segment playing at `seconds`, or null.
 *
 * @param segments Timeline, in order.
 * @param seconds Playhead.
 */
export function segmentAt(segments: readonly KeySegment[], seconds: number): KeySegment | null {
  if (!Number.isFinite(seconds)) return null;
  for (const segment of segments) {
    if (seconds >= segment.start && seconds < segment.end) return segment;
  }
  const last = segments.at(-1);
  return last && seconds >= last.end ? last : null;
}

/** One row: `1:00–2:00 · 10B · D major`. */
export function segmentLine(segment: KeySegment): string {
  return t("keyTimeline.row", {
    start: clock(segment.start),
    end: clock(segment.end),
    key: segment.key,
    name: segment.name,
  });
}

/** Summary above the rows. */
export function timelineSummary(reply: KeyTimelineReply, seratoKey: string): string {
  const segments = reply.segments ?? [];
  if (!segments.length) return t("keyTimeline.none");
  if (segments.length === 1) return t("keyTimeline.single", { key: segments[0]!.key, serato: seratoKey || "—" });
  return t("keyTimeline.changes", { count: segments.length - 1, serato: seratoKey || "—" });
}

export async function fetchTimeline(id: number, space: string): Promise<KeyTimelineReply> {
  const params = new URLSearchParams({ id: String(id), space });
  const response = await fetch(`/api/key-timeline?${params.toString()}`);
  return response.ok ? readJSONOr<KeyTimelineReply>(response, NOT_YET) : NOT_YET;
}

export function analyzeTimeline(id: number, space: string): Promise<KeyTimelineReply> {
  return postJSON<KeyTimelineReply>("/api/key-timeline", { action: "analyze", id, space });
}

export async function redoTimeline(id: number, space: string): Promise<KeyTimelineReply> {
  await postJSON("/api/key-timeline", { action: "rebuild", id, space });
  return analyzeTimeline(id, space);
}
