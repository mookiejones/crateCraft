/**
 * Played tonight session (#387).
 *
 * The set is tracks marked in crateCraft plus versions of tracks Serato
 * played since local midnight. Mark and clear write the session file only.
 * Save crate is a confirmed library write.
 */

import { useSyncExternalStore } from "react";
import { postJSON } from "./api";
import type { PlayedTonightReport } from "./api-types";
import { isQueuedWrite } from "./crates/queue-notice";
import { t } from "./i18n";
import { state } from "./state";
import { setNotice } from "./ui/notice-store";
import { openConfirm } from "./ui/shared-dialog";

export type PlayedTonightSnapshot = {
  ids: ReadonlySet<number>;
  overlay: ReadonlySet<number>;
  canUndo: boolean;
  count: number;
};

const EMPTY_IDS: ReadonlySet<number> = new Set();

const EMPTY: PlayedTonightSnapshot = {
  ids: EMPTY_IDS,
  overlay: EMPTY_IDS,
  canUndo: false,
  count: 0,
};

let snapshot: PlayedTonightSnapshot = EMPTY;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

function setsEqual(left: ReadonlySet<number>, right: readonly number[]): boolean {
  if (left.size !== right.length) return false;
  return right.every((id) => left.has(id));
}

function applyReport(body: PlayedTonightReport): void {
  if (!Array.isArray(body.ids) || !Array.isArray(body.overlay)) return;
  const canUndo = typeof body.snapshot_id === "string" && body.snapshot_id !== "";
  if (
    setsEqual(snapshot.ids, body.ids) &&
    setsEqual(snapshot.overlay, body.overlay) &&
    snapshot.canUndo === canUndo
  ) {
    return;
  }
  snapshot = {
    ids: new Set(body.ids),
    overlay: new Set(body.overlay),
    canUndo,
    count: body.ids.length,
  };
  emit();
}

/**
 * Current played-tonight set.
 *
 * @returns The last report applied, or an empty set.
 */
export function getPlayedTonight(): PlayedTonightSnapshot {
  return snapshot;
}

/**
 * Subscribe to played-tonight changes.
 *
 * @param listener Called after a report is applied.
 * @returns Unsubscribe.
 */
export function subscribePlayedTonight(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Read the shared set from a component.
 *
 * @returns The current snapshot.
 */
export function usePlayedTonight(): PlayedTonightSnapshot {
  return useSyncExternalStore(subscribePlayedTonight, getPlayedTonight, getPlayedTonight);
}

/**
 * Replace the set. Tests and stories call this.
 *
 * @param next Ids in the visible set, overlay ids, and whether undo is offered.
 */
export function replacePlayedTonight(next: {
  ids: readonly number[];
  overlay: readonly number[];
  canUndo: boolean;
}): void {
  snapshot = {
    ids: new Set(next.ids),
    overlay: new Set(next.overlay),
    canUndo: next.canUndo,
    count: next.ids.length,
  };
  emit();
}

/**
 * Drop the set back to empty and tell subscribers.
 */
export function resetPlayedTonight(): void {
  if (snapshot === EMPTY) return;
  snapshot = EMPTY;
  emit();
}

/**
 * Load the report for one space. A failed request leaves the set as it was.
 *
 * @param space Library space.
 */
export async function refreshPlayedTonight(space: string): Promise<void> {
  try {
    const response = await fetch(`/api/played-tonight?space=${encodeURIComponent(space)}`);
    const body = (await response.json()) as PlayedTonightReport;
    if (!response.ok) return;
    applyReport(body);
  } catch {
    // The list still paints. The mark stays as it was.
  }
}

function noticeFor(body: PlayedTonightReport, saved: string): void {
  if (isQueuedWrite(body)) {
    setNotice(t("playedTonight.queued"));
    return;
  }
  setNotice(saved);
}

/**
 * Mark one track and its linked versions. The library is not written.
 *
 * @param trackId Asset id.
 * @param space Library space.
 */
export async function markPlayedTonight(trackId: number, space: string): Promise<void> {
  const body = await postJSON<PlayedTonightReport>("/api/played-tonight", {
    action: "mark",
    space,
    id: trackId,
  });
  applyReport(body);
  setNotice(t("playedTonight.marked"));
  await refreshPlayedTonight(space);
}

/**
 * Clear the session mark for one track and its versions.
 *
 * History plays since local midnight stay visible.
 *
 * @param trackId Asset id.
 * @param space Library space.
 */
export async function clearPlayedTonight(trackId: number, space: string): Promise<void> {
  const body = await postJSON<PlayedTonightReport>("/api/played-tonight", {
    action: "clear",
    space,
    id: trackId,
  });
  applyReport(body);
  setNotice(t("playedTonight.cleared"));
  await refreshPlayedTonight(space);
}

/**
 * Preview, confirm, then write the Played tonight crate.
 *
 * @param space Library space.
 */
export async function savePlayedTonightCrate(space: string): Promise<void> {
  const preview = await postJSON<PlayedTonightReport>("/api/played-tonight", {
    action: "create",
    space,
  });
  const count = typeof preview.count === "number" ? preview.count : 0;
  if (count < 1) {
    setNotice(t("playedTonight.empty"));
    return;
  }
  const ok = await openConfirm({
    title: t("playedTonight.save"),
    message: t("playedTonight.confirmSave", { count }),
    confirmLabel: t("playedTonight.save"),
    confirmTip: "tooltip.playedTonightSave",
  });
  if (!ok) return;
  const made = await postJSON<PlayedTonightReport>("/api/played-tonight", {
    action: "create",
    confirm: true,
    space,
  });
  applyReport(made);
  noticeFor(made, made.written ? t("playedTonight.saved") : t("playedTonight.empty"));
  await refreshPlayedTonight(space);
}

/**
 * Confirm, then put the crate preimage back.
 *
 * @param space Library space.
 */
export async function undoPlayedTonightCrate(space: string): Promise<void> {
  const probe = await postJSON<PlayedTonightReport>("/api/played-tonight", {
    action: "undo",
    space,
  });
  const snapshotId = probe.snapshot_id;
  if (typeof snapshotId !== "string" || snapshotId === "") {
    setNotice(t("playedTonight.empty"));
    return;
  }
  const ok = await openConfirm({
    title: t("playedTonight.undo"),
    message: t("playedTonight.confirmUndo"),
    confirmLabel: t("playedTonight.undo"),
    confirmTip: "tooltip.playedTonightUndo",
  });
  if (!ok) return;
  const undone = await postJSON<PlayedTonightReport>("/api/played-tonight", {
    action: "undo",
    confirm: true,
    snapshot_id: snapshotId,
    space,
  });
  noticeFor(undone, t("playedTonight.undone"));
  await refreshPlayedTonight(space);
}

/**
 * Space the page has open.
 *
 * @returns The current space name.
 */
export function playedTonightSpace(): string {
  return state.space;
}
