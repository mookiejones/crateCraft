/**
 * Pure labels for lossless stick copies (#521).
 */

import type { StickMastersReport } from "../api-types";
import { t } from "../i18n";

export type StickMasterFormat = "wav" | "aiff";

/**
 * Status line for a preview or a finished write.
 *
 * @param report Server report, or null before the first review.
 * @returns The sentence for the status paragraph.
 */
export function stickMastersStatus(report: StickMastersReport | null): string {
  if (!report) return "";
  if (report.written) return t("stickMasters.wrote", { count: report.count ?? 0 });
  const count = report.count ?? 0;
  const skip = report.skip_count ?? 0;
  if (count === 0 && skip === 0) return t("stickMasters.empty");
  return t("stickMasters.status", { count, skip });
}

/**
 * One track line. The relative stick path is the copy, not the master.
 *
 * @param name Track title.
 * @param rel Path on the stick.
 * @returns The row sentence.
 */
export function stickMastersRow(name: string, rel: string): string {
  return t("stickMasters.row", { name, rel });
}
