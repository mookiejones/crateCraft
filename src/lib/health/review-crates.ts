/**
 * Review crates on Health Overview (#560).
 *
 * The scan is read-only. Fill writes two crates under `_crateCraft generated`
 * only after confirm. Audio is not imported.
 */

import { postJSON } from "../api";
import { state } from "../state";
import { t } from "../i18n";
import { openConfirm } from "../ui/shared-dialog";
import { emitHealth } from "./health-events";

export type ReviewTrack = {
  id: number;
  name: string;
  artist: string;
  file: string;
};

export type ReviewFile = {
  file: string;
  path: string;
};

export type ReviewScan = {
  preview: boolean;
  written: boolean;
  space: string;
  folder: string;
  uncrated_name: string;
  orphan_name: string;
  uncrated: { count: number; tracks: ReviewTrack[] };
  orphans: { count: number; files: ReviewFile[] };
  snapshot_id: string | null;
};

let scan: ReviewScan | null = null;
let busy = false;
let status = "";
let snapshotId: string | null = null;

function publish(): void {
  emitHealth();
}

/** Latest review lists for HealthContext. */
export function getReviewSnapshot(): {
  reviewScan: ReviewScan | null;
  reviewBusy: boolean;
  reviewStatus: string;
  reviewSnapshotId: string | null;
} {
  return {
    reviewScan: scan,
    reviewBusy: busy,
    reviewStatus: status,
    reviewSnapshotId: snapshotId,
  };
}

/** Drop the scan so a later test starts empty. */
export function resetReviewState(): void {
  scan = null;
  busy = false;
  status = "";
  snapshotId = null;
  publish();
}

function asScan(value: unknown): ReviewScan | null {
  if (typeof value !== "object" || value === null) return null;
  const row = value as Partial<ReviewScan>;
  if (typeof row.uncrated?.count !== "number" || typeof row.orphans?.count !== "number") return null;
  return {
    preview: row.preview === true,
    written: row.written === true,
    space: typeof row.space === "string" ? row.space : state.space,
    folder: typeof row.folder === "string" ? row.folder : "",
    uncrated_name: typeof row.uncrated_name === "string" ? row.uncrated_name : "",
    orphan_name: typeof row.orphan_name === "string" ? row.orphan_name : "",
    uncrated: {
      count: row.uncrated.count,
      tracks: Array.isArray(row.uncrated.tracks) ? row.uncrated.tracks : [],
    },
    orphans: {
      count: row.orphans.count,
      files: Array.isArray(row.orphans.files) ? row.orphans.files : [],
    },
    snapshot_id: typeof row.snapshot_id === "string" ? row.snapshot_id : null,
  };
}

/** Load uncrated tracks and never-imported files. Writes nothing. */
export async function loadReview(): Promise<void> {
  if (busy) return;
  busy = true;
  status = "";
  publish();
  try {
    const response = await fetch(`/api/review-crates?space=${encodeURIComponent(state.space)}`);
    const body: unknown = await response.json();
    const next = asScan(body);
    if (!response.ok || next === null) {
      status = t("health.reviewUnreadable");
      return;
    }
    scan = next;
    if (next.snapshot_id) snapshotId = next.snapshot_id;
  } catch {
    status = t("health.reviewUnreadable");
  } finally {
    busy = false;
    publish();
  }
}

/** Show a library row with the existing asset reveal. */
export async function revealReviewTrack(id: number): Promise<void> {
  await postJSON("/api/reveal", { id });
}

/** Show a file this scan listed. Refuses any other path. */
export async function revealReviewFile(path: string): Promise<void> {
  await postJSON("/api/review-crates", {
    action: "reveal",
    path,
    space: state.space,
  });
}

/**
 * Write the selected review crates after confirm.
 *
 * An empty scan does not open the dialog and does not post.
 */
export async function fillReview(): Promise<void> {
  if (busy || scan === null) return;
  const uncrated = scan.uncrated.count > 0;
  const orphans = scan.orphans.count > 0;
  if (!uncrated && !orphans) return;
  const ok = await openConfirm({
    title: t("health.reviewFillTitle"),
    message: t("health.reviewFillConfirm"),
    confirmLabel: t("health.reviewFill"),
  });
  if (!ok) return;
  busy = true;
  publish();
  try {
    const body = await postJSON<ReviewScan>("/api/review-crates", {
      action: "apply",
      confirm: true,
      space: state.space,
      uncrated,
      orphans,
    });
    const next = asScan(body);
    if (next !== null) scan = next;
    if (typeof body.snapshot_id === "string" && body.snapshot_id) snapshotId = body.snapshot_id;
    status = body.written ? t("health.reviewFilled") : t("health.reviewEmpty");
  } catch (error) {
    status = error instanceof Error ? error.message : t("health.reviewUnreadable");
  } finally {
    busy = false;
    publish();
  }
}

/** Put the review-crate preimage back after confirm. */
export async function undoReview(): Promise<void> {
  if (busy || !snapshotId) return;
  const ok = await openConfirm({
    title: t("health.reviewUndo"),
    message: t("health.reviewFillConfirm"),
    confirmLabel: t("health.reviewUndo"),
  });
  if (!ok) return;
  const id = snapshotId;
  busy = true;
  publish();
  try {
    const body = await postJSON<ReviewScan>("/api/review-crates", {
      action: "undo",
      confirm: true,
      snapshot_id: id,
      space: state.space,
    });
    if (body.written) snapshotId = null;
    status = body.written ? t("health.reviewFilled") : t("health.reviewUnreadable");
  } catch (error) {
    status = error instanceof Error ? error.message : t("health.reviewUnreadable");
  } finally {
    busy = false;
    publish();
  }
}
