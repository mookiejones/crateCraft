/**
 * Stick check report: partition, file system, free space, and the sample.
 *
 * A dying result is red and named in words. Coverage that was not checked
 * is not shown as a pass. This panel has no format control.
 */

import { useGig } from "../containers/GigContext";
import type { StickCoverageItem } from "../lib/api-types";
import {
  coverageDetailKey,
  coverageMark,
  coverageNameKey,
  formatBlockedKey,
  partitionLabelKey,
  verdictKey,
} from "../lib/gig/stick-health-view";
import { sizeLabel } from "../lib/format";
import { t } from "../lib/i18n";

function CoverageLine({ item }: { item: StickCoverageItem }) {
  const mark = coverageMark(item);
  const state = mark === "unchecked" ? t("stick.coverage.unchecked") : t("stick.coverage.checked");
  const extra = mark === "pass" ? t("stick.coverage.pass") : t("stick.coverage.notPass");
  return (
    <li>
      {t(coverageNameKey(item.id))}
      {": "}
      {state}
      {mark === "unchecked"
        ? ""
        : `. ${t(coverageDetailKey(item.detail))} (${extra})`}
    </li>
  );
}

/**
 * Facts and the dying-stick warning for the open report.
 */
export function StickHealthPanel() {
  const { stick } = useGig();
  const report = stick.report;
  if (!report) return null;
  const dying = report.status === "dying" || report.dying;
  const free = report.free_bytes == null
    ? t("stick.freeUnknown")
    : t("stick.free", {
      free: sizeLabel(report.free_bytes),
      total: sizeLabel(report.total_bytes),
    });
  return (
    <>
      <p className={dying ? "stick-dying" : "gig-note"} role={dying ? "alert" : undefined}>
        {t(verdictKey(report.status))}
      </p>
      <p className="gig-note">
        {t("stick.partition")}
        {": "}
        {t(partitionLabelKey(report.partition_map))}
        {". "}
        {t("stick.filesystem")}
        {": "}
        {report.filesystem || t("stick.filesystem.unknown")}
        {". "}
        {free}
      </p>
      <p className="gig-note">{t("stick.sample", { count: report.sample_count, seconds: report.seconds })}</p>
      <p className="gig-note">{t(formatBlockedKey(report.format_blocked))}</p>
      <p className="gig-note">{t("stick.onelibrary")}</p>
      <h3 className="gig-note">{t("stick.coverageHeading")}</h3>
      <ul>
        {report.coverage.map((item) => <CoverageLine key={item.id} item={item} />)}
      </ul>
    </>
  );
}
