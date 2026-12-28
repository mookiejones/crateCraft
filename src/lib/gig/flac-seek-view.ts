/**
 * Pure labels for the FLAC seek-table report.
 */

import { t } from "../i18n";
import { state } from "../state";
import type { FlacSeekFile } from "../api-types";

export interface FlacSeekViewRow {
  id: string;
  title: string;
  file: string;
  status: string;
  canFix: boolean;
}

/**
 * Scope chip for the open crate or the whole space.
 *
 * @returns Label shown above the report.
 */
export function flacSeekScopeLabel(): string {
  if (state.activeCrate === "all") return t("gig.wholeSpace");
  const crate = state.crates.find((row) => row.id === state.activeCrate);
  return crate?.name || t("gig.wholeSpace");
}

/**
 * Turn report files into Data Grid rows.
 *
 * @param files Files missing a seek table.
 * @returns Rows the report paints.
 */
export function flacSeekViewRows(files: readonly FlacSeekFile[]): FlacSeekViewRow[] {
  return files.map((file, index) => ({
    id: String(file.id ?? `${file.file}-${index}`),
    title: file.name || file.file,
    file: file.file,
    status: file.can_fix ? t("flacseek.canFix") : t("flacseek.padding"),
    canFix: Boolean(file.can_fix),
  }));
}
