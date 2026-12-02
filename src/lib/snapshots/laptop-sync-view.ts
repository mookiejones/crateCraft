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
  if (report.preview === false) {
    const line = t(report.written ? "laptopSync.written" : "laptopSync.notWritten", {
      failed: Number(report.failed_count) || 0,
      skipped: Number(report.skipped_count) || 0,
    });
    const warning = syncWarningText(report);
    return warning ? `${line} ${warning}` : line;
  }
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
 * Translated location-database warning, or an empty string.
 *
 * @param report Shuttle report.
 * @returns The locale sentence when the copy saved a warning code.
 */
export function syncWarningText(report: LaptopSyncReport | null): string {
  const code = report?.warning_code;
  if (!code) return "";
  const key = `error.${code}`;
  if (hasKey(key)) return t(key as MessageKey);
  return "";
}

/**
 * One listed file and its reason.
 *
 * @param file Display name.
 * @param reason Server reason code.
 * @param failed True for a failed copy, false for a skip.
 * @returns A localized line.
 */
export function syncFileLine(file: string, reason: string, failed: boolean): string {
  return t(failed ? "laptopSync.failed" : "laptopSync.skipped", {
    file,
    reason: syncReasonText(reason),
  });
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
