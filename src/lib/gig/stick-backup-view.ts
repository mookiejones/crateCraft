/**
 * Pure helpers for the stick backup panel on Check drive (#481).
 */

import { t, type MessageKey } from "../i18n";
import type { StickBackupReport } from "../api-types";

const WARNING_KEYS: Readonly<Record<string, MessageKey>> = {
  stale: "stickBackup.stale",
  unreadable: "stickBackup.unreadable",
};

/**
 * Warning line in the active language.
 *
 * Known `warning_codes` are translated. A report without those codes
 * keeps the English sentence the server sent.
 */
export function stickBackupWarningText(report: StickBackupReport): string {
  const codes = report.warning_codes;
  if (Array.isArray(codes)) {
    const lines: string[] = [];
    for (const code of codes) {
      if (typeof code !== "string") continue;
      const key = WARNING_KEYS[code];
      if (key) lines.push(t(key));
    }
    if (lines.length > 0) return lines.join(" ");
  }
  return typeof report.warning === "string" ? report.warning : "";
}

export type StickBackupAction = "preview" | "copy";

/**
 * True when the dest field has a folder path.
 */
export function hasStickBackupDest(dest: string): boolean {
  return dest.trim().length > 0;
}

/**
 * Status line from a stick-backup report.
 *
 * Keeps the stale-database warning and last-backup line after a verified
 * copy so Check drive still shows them.
 */
export function stickBackupStatusText(report: StickBackupReport | null): string {
  if (!report) return "";
  const parts: string[] = [];
  if (report.written && report.verified) {
    parts.push(t("stickBackup.verified"));
  } else if (report.written && report.verified === false) {
    parts.push(t("stickBackup.failed"));
  } else if (
    typeof report.fat_tolerance === "boolean" ||
    report.copy != null ||
    report.mismatch != null
  ) {
    parts.push(
      t("stickBackup.status", {
        copy: Number(report.copy_count) || 0,
        skip: Number(report.skip_count) || 0,
        mismatch: Number(report.mismatch_count) || 0,
      }),
    );
  }
  const warning = stickBackupWarningText(report);
  if (warning) parts.push(warning);
  const last = report.last_backup;
  if (last && typeof last.dest === "string" && typeof last.at === "string") {
    parts.push(
      t("stickBackup.last", {
        dest: last.dest,
        date: last.at.slice(0, 10),
      }),
    );
  }
  return parts.join(" ");
}
