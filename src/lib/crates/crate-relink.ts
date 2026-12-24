/**
 * Copy and request bodies for swapping streaming crate rows (#646).
 *
 * The server owns matching and every write. This module only words the
 * preview and builds POST /api/crate-relink bodies.
 */

import { t } from "../i18n";

export type CrateRelinkReason =
  | "exact"
  | "no_match"
  | "ambiguous"
  | "already_present"
  | "no_duration"
  | "drive_mismatch";

export interface CrateRelinkCandidate {
  id: number;
  title: string;
  artist: string;
  length_ms: number | null;
}

export interface CrateRelinkRow {
  membership_id: number;
  list_order: number | null;
  stream_id: number;
  title: string;
  artist: string;
  service: string;
  stream_ms: number | null;
  local_id: number | null;
  local_title: string | null;
  local_artist: string | null;
  local_ms: number | null;
  reason: CrateRelinkReason;
  candidates: CrateRelinkCandidate[];
}

export interface CrateRelinkCrate {
  crate: number;
  name: string;
  rows: CrateRelinkRow[];
  swaps: CrateRelinkRow[];
  order: number[];
}

export interface CrateRelinkReply {
  ok?: boolean;
  preview?: boolean;
  written?: boolean;
  undone?: boolean;
  space?: string;
  crates?: CrateRelinkCrate[];
  swap_count?: number;
  snapshot_id?: string | null;
  warning?: string;
  queued?: boolean;
}

/**
 * Whether Apply can run.
 *
 * @param reply Last preview, or null while loading.
 */
export function crateRelinkCanApply(reply: CrateRelinkReply | null): boolean {
  return reply !== null && (reply.swap_count ?? 0) > 0;
}

/**
 * One-line summary of the preview.
 *
 * @param reply Preview reply.
 */
export function crateRelinkSummary(reply: CrateRelinkReply): string {
  const count = reply.swap_count ?? 0;
  if (count === 0) return t("crateRelink.none");
  return t("crateRelink.summary", { count });
}

/**
 * Why one streaming row was not chosen.
 *
 * @param row Preview row.
 */
export function crateRelinkReason(row: CrateRelinkRow): string {
  if (row.reason === "exact") {
    return t("crateRelink.exact", {
      title: row.local_title || row.title,
      artist: row.local_artist || row.artist,
    });
  }
  if (row.reason === "ambiguous") return t("crateRelink.ambiguous");
  if (row.reason === "already_present") return t("crateRelink.already");
  if (row.reason === "no_duration") return t("crateRelink.noDuration");
  if (row.reason === "drive_mismatch") return t("crateRelink.drive");
  return t("crateRelink.noMatch");
}

/**
 * POST body for preview or apply.
 *
 * @param action preview or apply.
 * @param space Space name.
 * @param crate Crate id.
 */
export function crateRelinkBody(
  action: "preview" | "apply",
  space: string,
  crate: number,
): Record<string, unknown> {
  if (action === "apply") {
    return { action, confirm: true, space, crate };
  }
  return { action, space, crate };
}
