/**
 * Live Update: each smart crate's flag, rule count, and match count (#504).
 *
 * GET /api/live-update is read-only. Turn off and Turn on post a preview,
 * then Confirm writes only the checked crates through safe_write with
 * Serato closed. Undo puts that snapshot back. A newer selection ignores
 * a late response. LiveUpdatePanel paints the list. The view covers the
 * whole space.
 *
 * Page text is in the locale catalogs under live.*.
 */

import { createElement } from "react";
import { failureOf, postJSON, readJSON } from "../api";
import { isQueuedWrite } from "../crates/queue-notice";
import type { LiveUpdatePlan } from "../api-types";
import { mountIsland, type IslandRoot } from "../../app/mount";
import { LiveUpdatePanel } from "../../pages/LiveUpdatePanel";
import { bridge } from "../bridge";
import { el } from "../dom";
import { serverMessage, t } from "../i18n";
import { state } from "../state";

let latest: LiveUpdatePlan | null = null;
let selected = new Set<number>();
let pending: boolean | null = null;
let snapshotId: string | null = null;
let reportRoot: IslandRoot | undefined;
let reportHost: HTMLElement | null = null;

/**
 * Attach Check again, Turn off, Turn on, Undo, and the confirm click.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireLiveUpdate(): void {
  const panel = el("live-panel");
  if (panel.dataset.liveWired === "true") return;
  panel.dataset.liveWired = "true";
  el("live-refresh").addEventListener("click", () => {
    pending = null;
    void loadLiveUpdate();
  });
  el("live-off").addEventListener("click", () => {
    void previewToggle(false);
  });
  el("live-on").addEventListener("click", () => {
    void previewToggle(true);
  });
  el("live-undo").addEventListener("click", () => {
    void undoToggle();
  });
  el("live-report").addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const button = target.closest("[data-live-action='confirm']");
    if (button instanceof HTMLButtonElement) void confirmToggle();
  });
}

/**
 * Ask for a read-only scan of the open space.
 *
 * The previous report stays on screen until this reply arrives. Check
 * again is disabled while the request runs. Heavy crates start checked.
 * When none are heavy, every crate with a known flag starts checked.
 *
 * @returns {Promise<void>}
 */
export async function loadLiveUpdate(): Promise<void> {
  const token = ++state.liveToken;
  beginBusy("check");
  let settle: "report" | "retry" | "none" = "none";
  try {
    const response = await fetch(
      `/api/live-update?space=${encodeURIComponent(state.space)}`,
    );
    if (token !== state.liveToken) return;
    const payload = await readJSON<LiveUpdatePlan>(response).catch((): null => null);
    if (token !== state.liveToken) return;
    if (!response.ok || payload === null) {
      failStatus(serverMessage(payload, t("live.unreadable")));
      settle = "retry";
      return;
    }
    latest = payload;
    selected = initialSelection(payload);
    el("live-status").textContent = "";
    renderLiveUpdateReport();
    settle = "report";
  } catch {
    if (token !== state.liveToken) return;
    failStatus(t("live.unreachable"));
    settle = "retry";
  } finally {
    if (token !== state.liveToken) return;
    endBusy();
    if (settle === "retry") el("live-refresh").focus();
    if (settle === "report") el("live-report").focus();
  }
}

/**
 * Show a scan failure in the status line.
 *
 * The report already on screen stays. Focus moves to Check again.
 *
 * @param error Failure from loadLiveUpdate.
 * @returns {void}
 */
export function showLiveUpdateFailure(error: unknown): void {
  const message = error instanceof Error && error.message
    ? error.message
    : t("live.unreadable");
  failStatus(message);
  endBusy();
  el("live-refresh").focus();
}

/**
 * Paint the last report again in the active language.
 *
 * locale-wiring calls this on a language change. Nothing is fetched.
 *
 * @returns {void}
 */
export function repaintLiveUpdate(): void {
  el("live-scope").textContent = t("gig.wholeSpace");
  if (latest) renderLiveUpdateReport();
}

/**
 * Unmount the report island.
 *
 * Tests replace `document.body` between cases. Unmount first so a React
 * scheduler does not run after jsdom tears the window down.
 *
 * @returns {void}
 */
export function unmountLiveUpdate(): void {
  state.liveToken += 1;
  pending = null;
  if (!reportRoot) return;
  try {
    reportRoot.unmount();
  } catch {
    // installPage already dropped the host.
  }
  reportRoot = undefined;
  reportHost = null;
}

function initialSelection(payload: LiveUpdatePlan): Set<number> {
  const crates = payload.crates || [];
  const heavy = crates.filter((crate) => crate.heavy && crate.toggleable);
  const picked = heavy.length ? heavy : crates.filter((crate) => crate.toggleable);
  return new Set(picked.map((crate) => crate.id));
}

function changingIds(live: boolean): number[] {
  if (!latest) return [];
  return (latest.crates || [])
    .filter((crate) => crate.toggleable && selected.has(crate.id) && crate.live_updates !== live)
    .map((crate) => crate.id);
}

function renderLiveUpdateReport(): void {
  if (!latest) return;
  el("live-scope").textContent = t("gig.wholeSpace");
  const report = el("live-report");
  if (reportRoot && reportHost !== report) {
    reportRoot.unmount();
    reportRoot = undefined;
  }
  reportHost = report;
  reportRoot = mountIsland(
    report,
    createElement(LiveUpdatePanel, {
      payload: latest,
      selected,
      pending,
      writable: state.writable,
      onToggle: toggleCrate,
    }),
    reportRoot,
  );
}

function toggleCrate(id: number): void {
  pending = null;
  if (selected.has(id)) selected.delete(id);
  else selected.add(id);
  renderLiveUpdateReport();
  endBusy();
}

async function previewToggle(live: boolean): Promise<void> {
  const ids = changingIds(live);
  if (!latest || !ids.length || !state.writable) {
    pending = null;
    if (latest) {
      failStatus(t("live.nothing"));
      renderLiveUpdateReport();
      endBusy();
    }
    return;
  }
  const token = ++state.liveToken;
  beginBusy("check");
  try {
    const payload = await postJSON<LiveUpdatePlan>("/api/live-update", {
      action: "preview",
      space: state.space,
      ids,
    });
    if (token !== state.liveToken) return;
    if (payload.preview !== true) {
      failStatus(serverMessage(payload, t("live.unreadable")));
      return;
    }
    pending = live;
    el("live-status").textContent = "";
    renderLiveUpdateReport();
    const confirm = document.querySelector<HTMLButtonElement>("[data-live-action='confirm']");
    (confirm ?? el("live-report")).focus();
  } catch (error) {
    if (token !== state.liveToken) return;
    failStatus(failureOf(error).message);
    el(live ? "live-on" : "live-off").focus();
  } finally {
    if (token !== state.liveToken) return;
    endBusy();
  }
}

async function confirmToggle(): Promise<void> {
  if (pending === null) return;
  const live = pending;
  const ids = changingIds(live);
  if (!ids.length || !state.writable) return;
  const token = ++state.liveToken;
  beginBusy("apply");
  try {
    const payload = await postJSON<LiveUpdatePlan>("/api/live-update", {
      action: "apply",
      space: state.space,
      ids,
      live_updates: live,
      confirm: true,
    });
    if (token !== state.liveToken) return;
    if (isQueuedWrite(payload)) {
      pending = null;
      el("live-status").textContent = t("gigLock.queued");
      return;
    }
    const writtenCount = payload.written ? (payload.changed || ids.length) : 0;
    if (payload.snapshot_id) snapshotId = payload.snapshot_id;
    pending = null;
    await bridge.reloadLibrary();
    if (token !== state.liveToken) return;
    await refreshReport(token);
    if (token !== state.liveToken) return;
    el("live-status").textContent = writtenCount
      ? t(live ? "live.writtenOn" : "live.writtenOff", { count: writtenCount })
      : "";
  } catch (error) {
    if (token !== state.liveToken) return;
    const failed = failureOf(error);
    failStatus(failed.message);
    if (failed.status === 409) bridge.lockDown(error);
    el(live ? "live-on" : "live-off").focus();
  } finally {
    if (token !== state.liveToken) return;
    endBusy();
  }
}

async function undoToggle(): Promise<void> {
  if (!snapshotId || !state.writable) return;
  const token = ++state.liveToken;
  beginBusy("apply");
  try {
    const payload = await postJSON<LiveUpdatePlan>("/api/live-update", {
      action: "undo",
      snapshot_id: snapshotId,
      confirm: true,
    });
    if (token !== state.liveToken) return;
    if (isQueuedWrite(payload)) {
      el("live-status").textContent = t("gigLock.queued");
      return;
    }
    snapshotId = null;
    pending = null;
    await bridge.reloadLibrary();
    if (token !== state.liveToken) return;
    await refreshReport(token);
  } catch (error) {
    if (token !== state.liveToken) return;
    const failed = failureOf(error);
    failStatus(failed.message);
    if (failed.status === 409) bridge.lockDown(error);
    el("live-undo").focus();
  } finally {
    if (token !== state.liveToken) return;
    endBusy();
  }
}

async function refreshReport(token: number): Promise<void> {
  const response = await fetch(
    `/api/live-update?space=${encodeURIComponent(state.space)}`,
  );
  if (token !== state.liveToken) return;
  const payload = await readJSON<LiveUpdatePlan>(response).catch((): null => null);
  if (token !== state.liveToken) return;
  if (!response.ok || payload === null) {
    failStatus(serverMessage(payload, t("live.unreadable")));
    return;
  }
  latest = payload;
  selected = initialSelection(payload);
  renderLiveUpdateReport();
}

function beginBusy(kind: "check" | "apply"): void {
  for (const id of ["live-refresh", "live-off", "live-on", "live-undo"] as const) {
    const button = el(id);
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
  }
  el("live-panel").setAttribute("aria-busy", "true");
  el("live-status").textContent = kind === "apply" ? t("live.turning") : t("live.checking");
}

function endBusy(): void {
  const refresh = el("live-refresh");
  refresh.disabled = false;
  refresh.setAttribute("aria-busy", "false");
  const off = el("live-off");
  const on = el("live-on");
  off.disabled = !state.writable || changingIds(false).length === 0;
  on.disabled = !state.writable || changingIds(true).length === 0;
  off.setAttribute("aria-busy", "false");
  on.setAttribute("aria-busy", "false");
  const undo = el("live-undo");
  undo.disabled = !state.writable || !snapshotId;
  undo.setAttribute("aria-busy", "false");
  el("live-panel").setAttribute("aria-busy", "false");
}

function failStatus(message: string): void {
  el("live-status").textContent = message;
}
