/**
 * Pure helpers for the Stick check report.
 *
 * An unchecked coverage item is never a pass, even when a payload says
 * otherwise. Formatting is not a control this view paints.
 */

import type { StickCoverageItem } from "../api-types";
import type { MessageKey } from "../i18n";

export type CoverageMark = "pass" | "fail" | "unchecked";

/**
 * Classify one coverage row for the line the DJ reads.
 *
 * Unchecked is never a pass. A checked row passes only when `passed` is true.
 *
 * @param item Coverage row from GET /api/stick-health.
 * @returns pass, fail, or unchecked.
 */
export function coverageMark(item: Pick<StickCoverageItem, "state" | "passed">): CoverageMark {
  if (item.state !== "checked") return "unchecked";
  return item.passed === true ? "pass" : "fail";
}

/**
 * Locale key for the partition map name.
 *
 * @param map `mbr`, `guid`, or anything else.
 * @returns A stick.partition.* key.
 */
export function partitionLabelKey(map: string): MessageKey {
  if (map === "mbr") return "stick.partition.mbr";
  if (map === "guid") return "stick.partition.guid";
  return "stick.partition.unknown";
}

/**
 * Locale key for why formatting is not offered.
 *
 * @param blocked `time_machine`, `serato`, or anything else.
 * @returns A stick.format* key.
 */
export function formatBlockedKey(blocked: string): MessageKey {
  if (blocked === "time_machine") return "stick.formatTimeMachine";
  if (blocked === "serato") return "stick.formatSerato";
  return "stick.formatNever";
}

/**
 * Locale key for the sample verdict.
 *
 * @param status Report status.
 * @returns The sentence key. Dying is the red warning.
 */
export function verdictKey(status: string): MessageKey {
  if (status === "dying") return "stick.dying";
  if (status === "ok") return "stick.ok";
  if (status === "no_sample") return "stick.noSample";
  return "stick.unavailable";
}

/**
 * Locale key for a coverage artifact name.
 *
 * @param id Coverage id.
 * @returns A stick.coverage.* name key. Unknown ids use export.pdb's slot only
 *     when the id matches; otherwise the serato label is not reused.
 */
export function coverageNameKey(id: string): MessageKey {
  if (id === "export_pdb") return "stick.coverage.export_pdb";
  if (id === "onelibrary") return "stick.coverage.onelibrary";
  if (id === "serato") return "stick.coverage.serato";
  return "stick.coverageHeading";
}

/**
 * Locale key for what the coverage check found.
 *
 * @param detail `present`, `absent`, `unreadable`, or `unchecked`.
 * @returns A stick.coverage.* detail key.
 */
export function coverageDetailKey(detail: string): MessageKey {
  if (detail === "present") return "stick.coverage.present";
  if (detail === "absent") return "stick.coverage.absent";
  if (detail === "unreadable") return "stick.coverage.unreadable";
  return "stick.coverage.unchecked";
}
