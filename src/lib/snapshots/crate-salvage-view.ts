/**
 * Pure helpers for the Salvage panel.
 */

import { t } from "../i18n";
import type { SalvageReport } from "./crate-salvage";

/**
 * True when the report has a live record or a backup fill to write.
 *
 * @param report Analyze or preview body. Null before the first read.
 * @returns Whether Replace may run.
 */
export function canApply(report: SalvageReport | null): boolean {
  if (!report) return false;
  return (report.readable?.length ?? 0) > 0 || (report.filled?.length ?? 0) > 0;
}

/**
 * Name a record source for the list.
 *
 * @param source `live` or a snapshot id.
 * @returns The live label, or the snapshot id itself.
 */
export function sourceLabel(source: string): string {
  return source === "live" ? t("crateSalvage.live") : source;
}
