/**
 * Pure helpers for Backup laptop on Backups (#519).
 */

import { hasKey, t, type MessageKey } from "../i18n";
import type { LaptopSyncReport } from "../api-types";

export type LaptopSyncDirection = "to-drive" | "to-mac";

/**
 * True when the drive field has a path.
 *
 * @param drive Path typed in the panel.
 * @returns True when the field is not blank.
 */
export function hasSyncDrive(drive: string): boolean {
  return drive.trim().length > 0;
}

/**
 * Status line from a shuttle report.
 *
 * @param report Latest preview or copy, or null before Preview.
 * @returns Localized counts and free space, or an empty string.
 */
export function syncStatusText(report: LaptopSyncReport | null): string {
  if (!report) return "";
  const line = t("laptopSync.status", {
    new: Number(report.new_count) || 0,
    changed: Number(report.changed_count) || 0,
    trash: Number(report.trash_count) || 0,
    rewrites: Number(report.rewrite_count) || 0,
    drive: Number(report.drive_free_bytes) || 0,
    mac: Number(report.mac_free_bytes) || 0,
  });
  if (report.drive_ok === false || report.mac_ok === false) {
    return `${line} ${t("laptopSync.noSpace")}`;
  }
  return line;
}

/**
 * Localized skip reason. Unknown reasons use the generic sentence.
 *
 * @param reason Server reason code.
 * @returns A sentence.
 */
export function syncReasonText(reason: string): string {
  const key = `laptopSync.reason.${reason}`;
  if (hasKey(key)) return t(key as MessageKey);
  return t("laptopSync.reason.unknown");
}
