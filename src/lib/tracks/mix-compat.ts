/**
 * Mix-compatibility words and the request URL (#543). Pure.
 *
 * The server ranks and caches; this module only words each row.
 */

import { formatNumber, t, type MessageKey } from "../i18n";

export type MixKeyRelation = "same" | "relative" | "adjacent";
export type MixTempoRelation = "tempo" | "half" | "double";

export interface MixSuggestion {
  asset_id: number;
  path: string;
  title: string;
  artist: string;
  bpm: number | null;
  key: string;
  length_ms: number | null;
  score: number;
  key_relation: MixKeyRelation;
  tempo_relation: MixTempoRelation;
  tempo_delta: number;
}

export interface MixCompatReply {
  path: string;
  cached: boolean;
  built_at: number | null;
  suggestions: MixSuggestion[];
}

const KEY_WORDS = {
  same: "mixCompat.keySame",
  relative: "mixCompat.keyRelative",
  adjacent: "mixCompat.keyAdjacent",
} as const satisfies Record<MixKeyRelation, MessageKey>;

/**
 * GET /api/mix-compat URL for one track.
 *
 * @param path Track path or portable id.
 * @param space Library space.
 * @param crate Crate id to limit candidates, or null for the whole space.
 */
export function mixCompatUrl(path: string, space: string, crate: number | null): string {
  const params = new URLSearchParams({ path, space });
  if (crate !== null) params.set("crate", String(crate));
  return `/api/mix-compat?${params.toString()}`;
}

/**
 * Why one track mixes, such as `Relative key · 1.6% tempo · 88% match`.
 *
 * @param row Server row.
 */
export function mixReason(row: MixSuggestion): string {
  const key = t(KEY_WORDS[row.key_relation]);
  let tempo: string;
  if (row.tempo_relation === "half") tempo = t("mixCompat.halfTime");
  else if (row.tempo_relation === "double") tempo = t("mixCompat.doubleTime");
  else tempo = t("mixCompat.tempo", { delta: formatNumber(row.tempo_delta) });
  return `${key} · ${tempo} · ${t("mixCompat.score", { score: row.score })}`;
}
