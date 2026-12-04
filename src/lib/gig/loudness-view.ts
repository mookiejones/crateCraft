/**
 * Words for the Ready loudness block (#544). Pure.
 */

import type { GigLoudness, GigLoudnessOutlier } from "../api-types";
import { formatNumber, t } from "../i18n";

const ONE_PLACE = { minimumFractionDigits: 1, maximumFractionDigits: 1 } as const;

/** One outlier row, such as `Song 5 — -31.2 LUFS, 24.6 LU quieter`. */
export function loudnessOutlierLine(row: GigLoudnessOutlier): string {
  const name = row.title || row.path.split(/[\\/]/).pop() || row.path;
  return t(row.gap < 0 ? "gig.loudnessQuieter" : "gig.loudnessLouder", {
    name,
    lufs: formatNumber(row.lufs, ONE_PLACE),
    gap: formatNumber(Math.abs(row.gap), ONE_PLACE),
  });
}

/** The summary line above the rows. */
export function loudnessSummary(check: GigLoudness): string {
  if (check.median === null) return t("gig.loudnessNotEnough", { count: check.measured });
  if (!check.outliers.length) {
    return t("gig.loudnessTypical", { median: formatNumber(check.median, ONE_PLACE), count: check.measured });
  }
  return t("gig.loudnessOutliers", {
    count: check.outliers.length,
    gap: formatNumber(check.gap),
    median: formatNumber(check.median, ONE_PLACE),
  });
}
