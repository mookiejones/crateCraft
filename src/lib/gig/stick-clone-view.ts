/**
 * Pure helpers for the stick-clone panel (#644).
 */

import type { StickCloneReport } from "../api-types";
import { t } from "../i18n";

export type StickCloneMode = "clone" | "copy";

/**
 * True when dest names a folder.
 */
export function hasStickCloneDest(dest: string): boolean {
  return dest.trim().length > 0;
}

/**
 * Status line from a stick-clone report.
 */
export function stickCloneStatusText(report: StickCloneReport | null): string {
  if (!report) return "";
  if (report.verified) return t("stickClone.verified");
  if (report.preview && report.snapshot_id && report.extra_count !== undefined) {
    return t("stickClone.undoPreview", { count: report.extra_count ?? 0 });
  }
  if (report.preview) {
    const bits = [
      t("stickClone.status", {
        tracks: report.track_count ?? 0,
        bytes: report.bytes ?? 0,
        free: report.free_bytes ?? 0,
      }),
    ];
    if (report.different_library) bits.push(t("stickClone.different"));
    if (report.no_space) bits.push(t("stickClone.noSpace"));
    if ((report.skip_count ?? 0) > 0) {
      bits.push(t("stickClone.skipped", { count: report.skip_count ?? 0 }));
    }
    if ((report.failed_count ?? 0) > 0) {
      bits.push(t("stickClone.failed", { count: report.failed_count ?? 0 }));
    }
    return bits.join(" ");
  }
  return "";
}

/**
 * True when this preview matches the plan about to be written.
 */
export function stickClonePreviewMatches(
  report: StickCloneReport | null,
  dest: string,
  mode: StickCloneMode,
): boolean {
  if (!report?.preview || !report.fingerprint) return false;
  if ((report.dest ?? "").trim() === "") return false;
  if (report.mode && report.mode !== mode) return false;
  return dest.trim().length > 0;
}
