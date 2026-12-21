/**
 * Carried tags: fill blank BPM, key, and cues from a rekordbox collection.
 *
 * GET /api/carried-tags is read-only. POST apply and restore write only
 * when confirm is true, with Serato and rekordbox closed. A weak
 * artist + title + length match is labelled and is not applied unless
 * Include weak matches is on and that row is included. Restore puts
 * back only the filled values that still match. CarriedTagsPanel paints
 * the grid.
 *
 * Page text is in the locale catalogs under carried.*.
 */

import { createElement } from "react";
import { failureOf, postJSON, readJSON } from "../api";
import { isQueuedWrite } from "../crates/queue-notice";
import type { CarriedTagsReport, CarriedTagsTrack } from "../api-types";
import { mountIsland, type IslandRoot } from "../../app/mount";
import { CarriedTagsPanel } from "../../pages/CarriedTagsPanel";
import { bridge } from "../bridge";
import { el } from "../dom";
import { t } from "../i18n";
import { state } from "../state";

let latest: CarriedTagsReport | null = null;
let confirmApply = false;
let confirmRestore = false;
let snapshotId = "";
let showingStored = false;
const accepted = new Set<number>();
let reportRoot: IslandRoot | undefined;
let reportHost: HTMLElement | null = null;

const BUTTONS = ["carried-refresh", "carried-apply", "carried-restore", "carried-undo"] as const;

/**
 * Attach Check again, Apply, Restore, Undo, and the confirm buttons.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireCarriedTags(): void {
  const panel = el("carried-panel");
  if (panel.dataset.carriedWired === "true") return;
  panel.dataset.carriedWired = "true";
  el("carried-refresh").addEventListener("click", () => {
    void loadCarriedTags();
  });
  el("carried-apply").addEventListener("click", () => {
    if (!chosen(latest).length) {
      el("carried-status").textContent = t("carried.none");
      confirmApply = false;
      confirmRestore = false;
      if (latest) renderCarriedTagsReport(latest);
      return;
    }
    confirmApply = true;
    confirmRestore = false;
    if (latest) renderCarriedTagsReport(latest);
    el("carried-report").focus();
  });
  el("carried-restore").addEventListener("click", () => {
    void loadStored().then(() => {
      if (!chosen(latest).length) {
        el("carried-status").textContent = t("carried.none");
        confirmRestore = false;
        if (latest) renderCarriedTagsReport(latest);
        return;
      }
      confirmRestore = true;
      confirmApply = false;
      if (latest) renderCarriedTagsReport(latest);
      el("carried-report").focus();
    });
  });
  el("carried-undo").addEventListener("click", () => {
    void undoWrite();
  });
  el("carried-report").addEventListener("click", (event) => {
    const button = (event.target as HTMLElement).closest<HTMLButtonElement>("[data-carried-action]");
    if (!button || button.disabled) return;
    if (button.dataset.carriedAction === "confirm-apply") void applyFills();
    if (button.dataset.carriedAction === "confirm-restore") void restoreFills();
  });
}

/**
 * Ask for a scan of the open space against the named collection.
 *
 * The previous report stays on screen until this reply arrives. Check
 * again is disabled while the request runs. Nothing is written.
 *
 * @returns {Promise<void>}
 */
export async function loadCarriedTags(): Promise<void> {
  const token = ++state.carriedToken;
  confirmApply = false;
  confirmRestore = false;
  accepted.clear();
  beginBusy("check");
  let settle: "report" | "none" = "none";
  try {
    const collection = el("carried-collection").value.trim();
    const query = collection
      ? `/api/carried-tags?space=${encodeURIComponent(state.space)}&collection=${encodeURIComponent(collection)}`
      : `/api/carried-tags?space=${encodeURIComponent(state.space)}`;
    showingStored = !collection;
    const response = await fetch(query);
    if (token !== state.carriedToken) return;
    if (!response.ok) {
      const failed = await readJSON<CarriedTagsReport>(response).catch((): null => null);
      throw new Error(failed?.error || t("carried.loadFailed"));
    }
    const payload = await readJSON<CarriedTagsReport>(response).catch((): null => null);
    if (token !== state.carriedToken) return;
    if (!payload || !Array.isArray(payload.tracks)) throw new Error(t("carried.loadFailed"));
    latest = payload;
    el("carried-status").textContent = "";
    renderCarriedTagsReport(payload);
    settle = "report";
  } catch (error) {
    if (token !== state.carriedToken) return;
    showCarriedTagsFailure(error);
  } finally {
    if (token === state.carriedToken) endBusy();
    if (settle === "report") el("carried-report").focus();
  }
}

async function loadStored(): Promise<void> {
  const token = ++state.carriedToken;
  showingStored = true;
  const response = await fetch(`/api/carried-tags?space=${encodeURIComponent(state.space)}`);
  if (token !== state.carriedToken) return;
  if (!response.ok) {
    const failed = await readJSON<CarriedTagsReport>(response).catch((): null => null);
    throw new Error(failed?.error || t("carried.loadFailed"));
  }
  const payload = await readJSON<CarriedTagsReport>(response).catch((): null => null);
  if (token !== state.carriedToken) return;
  if (!payload || !Array.isArray(payload.tracks)) throw new Error(t("carried.loadFailed"));
  latest = payload;
  accepted.clear();
  for (const row of payload.tracks) {
    if (row.restorable) accepted.add(row.id);
  }
  renderCarriedTagsReport(payload);
}

/**
 * Show a scan or write failure in the status line.
 *
 * @param error Failure from the carried-tags view.
 * @returns {void}
 */
export function showCarriedTagsFailure(error: unknown): void {
  const failed = failureOf(error);
  const message = failed.message || t("carried.loadFailed");
  el("carried-status").textContent = message;
  endBusy();
  if (failed.status === 409) bridge.lockDown(error);
  el("carried-refresh").focus();
}

/**
 * Paint the counts and the carried-tags Data Grid.
 *
 * @param payload JSON from GET /api/carried-tags.
 * @returns {void}
 */
export function renderCarriedTagsReport(payload: CarriedTagsReport): void {
  el("carried-scope").textContent = t("gig.wholeSpace");
  const report = el("carried-report");
  if (reportRoot && reportHost !== report) {
    reportRoot.unmount();
    reportRoot = undefined;
  }
  reportHost = report;
  reportRoot = mountIsland(
    report,
    createElement(CarriedTagsPanel, {
      payload,
      accepted: new Set(accepted),
      confirmApply,
      confirmRestore,
      writable: state.writable,
      stored: showingStored,
      onToggle: toggle,
    }),
    reportRoot,
  );
}

/**
 * Unmount the carried-tags Data Grid island.
 *
 * @returns {void}
 */
export function unmountCarriedTags(): void {
  state.carriedToken += 1;
  latest = null;
  confirmApply = false;
  confirmRestore = false;
  snapshotId = "";
  showingStored = false;
  accepted.clear();
  if (!reportRoot) return;
  try {
    reportRoot.unmount();
  } catch {
    // installPage already dropped the host.
  }
  reportRoot = undefined;
  reportHost = null;
}

/**
 * Paint the last report again in the active language.
 *
 * @returns {void}
 */
export function repaintCarriedTags(): void {
  el("carried-scope").textContent = t("gig.wholeSpace");
  if (latest) renderCarriedTagsReport(latest);
}

function toggle(id: number): void {
  if (accepted.has(id)) accepted.delete(id);
  else accepted.add(id);
  confirmApply = false;
  confirmRestore = false;
  if (latest) renderCarriedTagsReport(latest);
  endBusy();
}

function chosen(payload: CarriedTagsReport | null): CarriedTagsTrack[] {
  if (!payload) return [];
  return payload.tracks.filter((row) => accepted.has(row.id));
}

async function applyFills(): Promise<void> {
  const rows = chosen(latest);
  if (!state.writable || !rows.length) return;
  const token = ++state.carriedToken;
  beginBusy("apply");
  try {
    const payload = await postJSON<CarriedTagsReport>("/api/carried-tags", {
      action: "apply",
      confirm: true,
      space: state.space,
      collection: el("carried-collection").value.trim(),
      ids: rows.map((row) => row.id),
      include_weak: el("carried-weak").checked,
    });
    if (token !== state.carriedToken) return;
    if (isQueuedWrite(payload)) {
      el("carried-status").textContent = t("gigLock.queued");
      return;
    }
    confirmApply = false;
    accepted.clear();
    snapshotId = payload.snapshot_id || snapshotId;
    latest = payload;
    showingStored = false;
    el("carried-status").textContent = payload.written
      ? t("carried.applied", { count: payload.filled ?? rows.length })
      : t("carried.none");
    renderCarriedTagsReport(payload);
    el("carried-report").focus();
  } catch (error) {
    if (token !== state.carriedToken) return;
    showCarriedTagsFailure(error);
  } finally {
    if (token === state.carriedToken) endBusy();
  }
}

async function restoreFills(): Promise<void> {
  const rows = chosen(latest);
  if (!state.writable || !rows.length) return;
  const token = ++state.carriedToken;
  beginBusy("restore");
  try {
    const payload = await postJSON<CarriedTagsReport>("/api/carried-tags", {
      action: "restore",
      confirm: true,
      space: state.space,
      ids: rows.map((row) => row.id),
    });
    if (token !== state.carriedToken) return;
    if (isQueuedWrite(payload)) {
      el("carried-status").textContent = t("gigLock.queued");
      return;
    }
    confirmRestore = false;
    accepted.clear();
    snapshotId = payload.snapshot_id || snapshotId;
    latest = payload;
    showingStored = true;
    el("carried-status").textContent = payload.written
      ? t("carried.restored", { count: payload.restored ?? rows.length })
      : t("carried.none");
    renderCarriedTagsReport(payload);
    el("carried-report").focus();
  } catch (error) {
    if (token !== state.carriedToken) return;
    showCarriedTagsFailure(error);
  } finally {
    if (token === state.carriedToken) endBusy();
  }
}

async function undoWrite(): Promise<void> {
  if (!state.writable || !snapshotId) return;
  const token = ++state.carriedToken;
  beginBusy("undo");
  try {
    const payload = await postJSON<CarriedTagsReport>("/api/carried-tags", {
      action: "undo",
      confirm: true,
      snapshot_id: snapshotId,
      space: state.space,
    });
    if (token !== state.carriedToken) return;
    if (isQueuedWrite(payload)) {
      el("carried-status").textContent = t("gigLock.queued");
      return;
    }
    snapshotId = "";
    await loadCarriedTags();
    el("carried-status").textContent = t("carried.undone");
  } catch (error) {
    if (token !== state.carriedToken) return;
    showCarriedTagsFailure(error);
  } finally {
    if (token === state.carriedToken) endBusy();
  }
}

function beginBusy(kind: "check" | "apply" | "restore" | "undo"): void {
  for (const id of BUTTONS) {
    const button = el(id);
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
  }
  el("carried-panel").setAttribute("aria-busy", "true");
  const status = kind === "apply"
    ? t("carried.applying")
    : kind === "restore"
      ? t("carried.restoring")
      : kind === "undo"
        ? t("carried.undoing")
        : t("carried.checking");
  el("carried-status").textContent = status;
}

function endBusy(): void {
  const refresh = el("carried-refresh");
  refresh.disabled = false;
  refresh.setAttribute("aria-busy", "false");
  const apply = el("carried-apply");
  apply.disabled = !state.writable || showingStored || !(latest?.tracks.length);
  apply.setAttribute("aria-busy", "false");
  const restore = el("carried-restore");
  restore.disabled = !state.writable;
  restore.setAttribute("aria-busy", "false");
  const undo = el("carried-undo");
  undo.disabled = !state.writable || !snapshotId;
  undo.setAttribute("aria-busy", "false");
  el("carried-panel").setAttribute("aria-busy", "false");
}
