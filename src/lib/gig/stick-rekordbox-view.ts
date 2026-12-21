/**
 * Pure helpers for the rekordbox stick snapshot panel.
 */

import type { StickRekordboxReport } from "../api-types";
import { t } from "../i18n";

export type StickRekordboxSource = "snapshot" | "premerge";

/**
 * Status line for the last snapshot or restore.
 *
 * @param report Latest GET or POST body.
 * @returns Sentence for the live region.
 */
export function stickRekordboxStatusText(report: StickRekordboxReport | null): string {
  if (!report) return t("stickRekordbox.never");
  if (report.status === "not_connected") return t("stickRekordbox.offline");
  if (report.status === "no_rekordbox") return t("stickRekordbox.noFolder");
  if (report.written && report.verified && report.undo_id) return t("stickRekordbox.restored");
  if (report.written && report.verified && report.snapshot_id) return t("stickRekordbox.saved");
  if (report.snapshot_id) return t("stickRekordbox.ready");
  return t("stickRekordbox.never");
}

/**
 * True when PreMerge restore can be offered as an extra source.
 *
 * @param report Status body.
 * @returns True when the folder exists. Never a silent default.
 */
export function stickRekordboxHasPremerge(report: StickRekordboxReport | null): boolean {
  return report?.premerge_available === true;
}
