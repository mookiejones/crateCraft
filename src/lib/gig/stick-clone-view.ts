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
  if (report.preview) {
    return t("stickClone.status", {
      tracks: report.track_count ?? 0,
      bytes: report.bytes ?? 0,
      free: report.free_bytes ?? 0,
    });
  }
  return "";
}
