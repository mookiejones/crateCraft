/**
 * Pure snapshot list and restore-plan copy.
 *
 * React paints from these strings. Nothing here fetches or writes.
 */

import type { ChangedCrate, DriveBackup, DriveCopy, OperationEntry, PendingUndo, PlanName, SnapshotInfo } from "../api-types";
import { formatDate, formatList, formatNumber, t, type MessageKey } from "../i18n";

/**
 * Banner for the last outside change.
 *
 * Spotify analysis wins over a Lexicon source. Any other kind keeps the
 * existing outside-change sentence.
 *
 * @param undo Pending undo from the snapshot list, if one is open.
 * @returns The sentence for the active locale.
 */
export function outsideChangeText(undo: PendingUndo | null | undefined): string {
  if (
    undo?.kind === "spotify-analysis"
    && typeof undo.spotify_count === "number"
    && undo.spotify_count > 0
  ) {
    return t("snapshots.spotifyAnalyzed", { count: undo.spotify_count });
  }
  if (undo?.source === "Lexicon") return t("snapshots.outsideChangeLexicon");
  return t("snapshots.outsideChange");
}

export const OPERATION_ACTIONS: Record<string, MessageKey> = {
  crate_create: "operations.action.crateCreate",
  crate_rename: "operations.action.crateRename",
  crate_delete: "operations.action.crateDelete",
  crate_color: "operations.action.crateColor",
  crate_expanded: "operations.action.crateExpanded",
  crate_rules: "operations.action.crateRules",
  crate_add: "operations.action.crateAdd",
  crate_remove: "operations.action.crateRemove",
  crate_prepare: "operations.action.cratePrepare",
  crate_remove_library: "operations.action.crateRemoveLibrary",
  save_track: "operations.action.saveTrack",
  tonight_crates: "operations.action.tonightCrates",
  tonight_undo: "operations.action.tonightUndo",
  import_m3u: "operations.action.importM3u",
  lan_stage: "operations.action.lanStage",
  lan_stage_undo: "operations.action.lanStageUndo",
  merge_duplicates: "operations.action.mergeDuplicates",
  rename: "operations.action.rename",
  rename_from_tags: "operations.action.renameFromTags",
  move: "operations.action.move",
  move_folder: "operations.action.moveFolder",
  replace: "operations.action.replace",
  replace_in_crates: "operations.action.replaceInCrates",
  relink: "operations.action.relink",
  delete: "operations.action.delete",
  restore: "operations.action.restore",
  restore_recover: "operations.action.restoreRecover",
};

export const OPERATION_OUTCOMES: Record<string, MessageKey> = {
  verified: "operations.outcome.verified",
  rolled_back: "operations.outcome.rolledBack",
  refused: "operations.outcome.refused",
  rollback_failed: "operations.outcome.rollbackFailed",
};

/**
 * When column for one snapshot row.
 *
 * @param item Row from GET /api/snapshots.
 * @returns The stored created stamp, or unknown.
 */
export function snapshotWhenText(item: SnapshotInfo): string {
  return item.created || t("snapshots.unknownTime");
}

/**
 * Size column for one snapshot row.
 *
 * The list API does not send a byte count yet. A later payload with
 * `size` shows a compact byte label.
 *
 * @param item Row from GET /api/snapshots.
 * @returns A compact size, or unknown.
 */
export function snapshotSizeText(item: SnapshotInfo): string {
  if (typeof item.size === "number" && Number.isFinite(item.size) && item.size >= 0) {
    return formatNumber(item.size, {
      notation: "compact",
      style: "unit",
      unit: "byte",
      unitDisplay: "narrow",
    });
  }
  return t("snapshots.sizeUnknown");
}

/**
 * Status column for one snapshot row.
 *
 * Trigger, hash-check, Serato version, reason, and unplugged drives.
 *
 * @param item Row from GET /api/snapshots.
 * @returns One sentence the grid cell shows.
 */
export function snapshotStatusText(item: SnapshotInfo): string {
  const trigger = item.trigger || t("snapshots.trigger");
  const check = item.integrity === "failed" ? t("snapshots.statusFailed") : t("snapshots.statusOk");
  const version = item.serato_version && item.serato_version !== "unknown"
    ? t("snapshots.seratoVersion", { version: item.serato_version, build: String(item.serato_build ?? "") })
    : t("snapshots.seratoUnknown");
  const drives = (item.unavailable_drives || []).length
    ? t("snapshots.unavailableDrives", { drives: formatList(item.unavailable_drives || []) })
    : "";
  const held = item.held ? t("snapshots.held") : "";
  const keyed = item.contains_secrets ? t("snapshots.includesKey") : "";
  return [trigger, check, version, item.reason || "", held, keyed, drives].filter(Boolean).join(". ");
}

/**
 * One line for a restore receipt. Secret values are not in the receipt.
 *
 * @param receipt Object from POST /api/snapshots action restore-receipt.
 * @returns Parts, the backup id, and whether the read-back matched.
 */
export function receiptSummaryText(receipt: {
  parts?: unknown;
  read_back?: unknown;
  restored?: unknown;
}): string {
  const parts = Array.isArray(receipt.parts)
    ? receipt.parts.filter((part): part is string => typeof part === "string").join(", ")
    : "";
  const restored = typeof receipt.restored === "string" ? receipt.restored : "";
  const read = receipt.read_back === true
    ? t("snapshots.feedbackReadOk")
    : receipt.read_back === false
      ? t("snapshots.feedbackReadNo")
      : "";
  return [t("snapshots.feedbackReceipt", { parts, restored }), read].filter(Boolean).join(" ");
}

/**
 * Crate counts from a snapshot compare payload.
 *
 * @param diff Diff returned by POST /api/snapshots action compare.
 * @returns Added, removed, and changed crate counts.
 */
export function compareCrateCounts(diff: {
  crates?: { added?: readonly unknown[]; removed?: readonly unknown[]; changed?: readonly unknown[] };
}): { added: number; removed: number; changed: number } {
  return {
    added: diff.crates?.added?.length ?? 0,
    removed: diff.crates?.removed?.length ?? 0,
    changed: diff.crates?.changed?.length ?? 0,
  };
}

/**
 * Title and detail for one snapshot card.
 *
 * @param item Row from GET /api/snapshots.
 * @returns Two lines the list paints with textContent.
 */
export function snapshotCardText(item: SnapshotInfo): { title: string; detail: string } {
  return { title: snapshotWhenText(item), detail: snapshotStatusText(item) };
}

function driveName(drive: DriveCopy, status: string): string {
  const name = drive.label || drive.drive_id || t("snapshots.unknownDrive");
  if (status === "read-only") return t("snapshots.driveReadOnly", { name });
  if (status === "permission") return t("snapshots.drivePermission", { name });
  return name;
}

/**
 * Drive-backup line under Take a backup.
 *
 * @param report Hash-checked drive copy, or null.
 * @returns One sentence, already translated.
 */
export function driveCopyText(report: DriveBackup | null): string {
  const drives = report?.drives ?? [];
  if (!report?.verified || !drives.length) {
    return report?.verified ? t("snapshots.drivesNone") : t("snapshots.drivesIntro");
  }
  const parts: string[] = [];
  const copied = drives.filter((drive) => drive.status === "copied").map((drive) => driveName(drive, "copied"));
  const absent = drives.filter((drive) => drive.status === "absent").map((drive) => driveName(drive, "absent"));
  const skipped = drives
    .filter((drive) => drive.status === "read-only" || drive.status === "permission")
    .map((drive) => driveName(drive, drive.status ?? ""));
  if (copied.length) parts.push(t("snapshots.drivesCopied", { drives: formatList(copied) }));
  if (absent.length) parts.push(t("snapshots.drivesAbsent", { drives: formatList(absent) }));
  if (skipped.length) parts.push(t("snapshots.drivesSkipped", { drives: formatList(skipped) }));
  return parts.join(" ") || t("snapshots.drivesIntro");
}

/**
 * Last path segment for a restore line.
 *
 * @param path File path.
 * @returns The file name, or the whole path when it has no slash.
 */
export function fileName(path: string): string {
  const parts = String(path).split(/[/\\]/);
  return parts[parts.length - 1] || path;
}

/**
 * One labelled count or name list for the restore plan.
 *
 * @param label Section name, already translated.
 * @param rows Diff rows.
 * @returns One sentence.
 */
function listedNames(values: ReadonlyArray<string> | undefined): string {
  const items = (values || []).filter(Boolean);
  if (!items.length) return "";
  const names = items.slice(0, 8).map((item) => fileName(item));
  const extra = items.length > names.length ? t("plan.andMore", { count: items.length - names.length }) : "";
  return `${names.join(", ")}${extra}`;
}

export function planLineText(
  label: string,
  rows: ReadonlyArray<PlanName | { name?: string; path?: string; drive_label?: string }> | undefined,
): string {
  const items = rows || [];
  if (!items.length) return t("plan.none", { label });
  const names = items.slice(0, 8).map((item) => item.name || item.path || item.drive_label || t("plan.item"));
  const extra = items.length > names.length ? t("plan.andMore", { count: items.length - names.length }) : "";
  const listed = `${names.join(", ")}${extra}`;
  return t("plan.listed", { label, count: items.length, names: listed });
}

/**
 * Plural crate or track phrase for a restore count.
 *
 * A non-finite count is zero so the sentence still names both sides.
 *
 * @param kind Which noun to pluralize.
 * @param count Raw count from the plan.
 * @returns The phrase in the active locale.
 */
export function countPhrase(kind: "crate" | "track", count: number): string {
  const safe = typeof count === "number" && Number.isFinite(count) ? count : 0;
  const key = kind === "crate" ? "snapshots.crateCount" : "snapshots.trackCount";
  return t(key, { count: safe });
}

/**
 * Sentence for crates and tracks a default restore keeps.
 *
 * @param crates Later crate count, or missing.
 * @param tracks Later track count, or missing.
 * @returns The kept sentence, including zero and zero.
 */
export function keptLaterLine(
  crates: number | null | undefined,
  tracks: number | null | undefined,
): string {
  return t("snapshots.keptLater", {
    crates: countPhrase("crate", crates ?? 0),
    tracks: countPhrase("track", tracks ?? 0),
  });
}

/**
 * Sentence for what exact rewind would remove.
 *
 * @param crates Later crate count, or missing.
 * @param tracks Later track count, or missing.
 * @returns The removal sentence, including zero and zero.
 */
export function exactRewindLine(
  crates: number | null | undefined,
  tracks: number | null | undefined,
): string {
  return t("snapshots.exactRemoves", {
    crates: countPhrase("crate", crates ?? 0),
    tracks: countPhrase("track", tracks ?? 0),
  });
}

/**
 * Count of snapshot tracks that are also in this library.
 *
 * Missing or non-finite counts stay blank so an unknown compare is not
 * shown as zero of zero.
 *
 * @param matched Tracks in both the snapshot and this library.
 * @param total Snapshot tracks that were compared.
 * @returns The count sentence, or an empty string when either count is missing.
 */
export function overlapLine(
  matched: number | null | undefined,
  total: number | null | undefined,
): string {
  if (typeof matched !== "number" || !Number.isFinite(matched)) return "";
  if (typeof total !== "number" || !Number.isFinite(total)) return "";
  return t("snapshots.overlapCount", { matched, count: total });
}

/**
 * Tracks a restore would add or remove inside one crate.
 *
 * @param row Changed crate from POST /api/snapshots action plan.
 * @returns One sentence, already translated.
 */
export function crateContentsText(row: ChangedCrate): string {
  const name = row.name || fileName(row.path || "") || t("plan.item");
  const parts: string[] = [];
  const added = listedNames(row.tracks_added);
  const removed = listedNames(row.tracks_removed);
  if (added) parts.push(t("plan.crateTracksAdded", { names: added }));
  if (removed) parts.push(t("plan.crateTracksRemoved", { names: removed }));
  if (!parts.length) return name;
  return t("plan.crateContents", { name, detail: parts.join(". ") });
}

/**
 * Format an operation log timestamp.
 *
 * @param value ISO time from the log.
 * @returns A locale date, or the raw value when it is not a date.
 */
export function operationTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value || t("snapshots.unknownTime");
  return formatDate(date, { dateStyle: "medium", timeStyle: "short" });
}

/**
 * Title and optional snapshot ids for one operation row.
 *
 * @param item Line from GET /api/operations.
 * @returns Copy the card paints. Detail is omitted when there is no snapshot id.
 */
export function operationCardText(item: OperationEntry): { title: string; detail: string } {
  const actionName = item.action || item.operation || "";
  const actionKey = OPERATION_ACTIONS[actionName];
  const outcomeKey = OPERATION_OUTCOMES[item.result || ""] ?? "operations.outcome.refused";
  const title = t("operations.entry", {
    time: operationTime(item.time || ""),
    action: actionKey ? t(actionKey) : t("operations.actionOther"),
    target: item.target || t("operations.noTarget"),
    outcome: t(outcomeKey),
  });
  if (item.snapshot_before && item.snapshot_after) {
    return {
      title,
      detail: t("operations.snapshots", {
        before: item.snapshot_before,
        after: item.snapshot_after,
      }),
    };
  }
  if (item.snapshot_before) {
    return { title, detail: t("operations.beforeOnly", { before: item.snapshot_before }) };
  }
  return { title, detail: "" };
}
