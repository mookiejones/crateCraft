/**
 * Engine crates: compare master.sqlite with legacy Subcrates and database V2 (#551).
 *
 * GET /api/engine-crates is read-only. Repair posts a preview, then Confirm
 * rebuilds only the missing or stale files through safe_write with Serato
 * closed. Undo puts that snapshot back. The library database is not written.
 *
 * Page text is in the locale catalogs under engine.*.
 */

import { createElement } from "react";
import { failureOf, postJSON, readJSON } from "../api";
import { isQueuedWrite } from "../crates/queue-notice";
import type { EngineCratesPlan } from "../api-types";
import { mountIsland, type IslandRoot } from "../../app/mount";
import { EngineCratesPanel } from "../../pages/EngineCratesPanel";
import { bridge } from "../bridge";
import { el } from "../dom";
import { serverMessage, t } from "../i18n";
import { state } from "../state";

let latest: EngineCratesPlan | null = null;
let pending = false;
let snapshotId: string | null = null;
let reportRoot: IslandRoot | undefined;
let reportHost: HTMLElement | null = null;

/**
 * Attach Check again, Repair, Undo, and the confirm click.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireEngineCrates(): void {
  const panel = el("engine-panel");
  if (panel.dataset.engineWired === "true") return;
  panel.dataset.engineWired = "true";
  el("engine-refresh").addEventListener("click", () => {
    pending = false;
    void loadEngineCrates();
  });
  el("engine-repair").addEventListener("click", () => {
    void previewRepair();
  });
  el("engine-undo").addEventListener("click", () => {
    void undoRepair();
  });
  el("engine-report").addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const button = target.closest("[data-engine-action='confirm']");
    if (button instanceof HTMLButtonElement) void confirmRepair();
  });
}

/**
 * Ask for a read-only scan of the open space.
 *
 * @returns {Promise<void>}
 */
export async function loadEngineCrates(): Promise<void> {
  const token = ++state.engineToken;
  beginBusy("check");
  let settle: "report" | "retry" | "none" = "none";
  try {
    const response = await fetch(
      `/api/engine-crates?space=${encodeURIComponent(state.space)}`,
    );
    if (token !== state.engineToken) return;
    const payload = await readJSON<EngineCratesPlan>(response).catch((): null => null);
    if (token !== state.engineToken) return;
    if (!response.ok || payload === null) {
      failStatus(serverMessage(payload, t("engine.unreadable")));
      settle = "retry";
      return;
    }
    latest = payload;
    pending = false;
    el("engine-status").textContent = "";
    renderEngineReport();
    settle = "report";
  } catch {
    if (token !== state.engineToken) return;
    failStatus(t("engine.unreachable"));
    settle = "retry";
  } finally {
    if (token !== state.engineToken) return;
    endBusy();
    if (settle === "retry") el("engine-refresh").focus();
    if (settle === "report") el("engine-report").focus();
  }
}

/**
 * Show a scan failure in the status line.
 *
 * @param error Failure from loadEngineCrates.
 * @returns {void}
 */
export function showEngineCratesFailure(error: unknown): void {
  const message = error instanceof Error && error.message
    ? error.message
    : t("engine.unreadable");
  failStatus(message);
  endBusy();
  el("engine-refresh").focus();
}

/**
 * Paint the last report again in the active language.
 *
 * @returns {void}
 */
export function repaintEngineCrates(): void {
  el("engine-scope").textContent = t("gig.wholeSpace");
  if (latest) renderEngineReport();
}

/**
 * Unmount the report island.
 *
 * @returns {void}
 */
export function unmountEngineCrates(): void {
  state.engineToken += 1;
  pending = false;
  if (!reportRoot) return;
  try {
    reportRoot.unmount();
  } catch {
    // installPage already dropped the host.
  }
  reportRoot = undefined;
  reportHost = null;
}

function needsRepair(payload: EngineCratesPlan): boolean {
  return (payload.crates || []).length > 0 || payload.database_stale;
}

function renderEngineReport(): void {
  if (!latest) return;
  el("engine-scope").textContent = t("gig.wholeSpace");
  const report = el("engine-report");
  if (reportRoot && reportHost !== report) {
    reportRoot.unmount();
    reportRoot = undefined;
  }
  reportHost = report;
  reportRoot = mountIsland(
    report,
    createElement(EngineCratesPanel, {
      payload: latest,
      pending,
      writable: state.writable,
    }),
    reportRoot,
  );
}

async function previewRepair(): Promise<void> {
  if (!latest || !needsRepair(latest) || !state.writable) {
    pending = false;
    if (latest) {
      failStatus(t("engine.nothing"));
      renderEngineReport();
      endBusy();
    }
    return;
  }
  const token = ++state.engineToken;
  beginBusy("check");
  try {
    const payload = await postJSON<EngineCratesPlan>("/api/engine-crates", {
      action: "preview",
      space: state.space,
    });
    if (token !== state.engineToken) return;
    if (payload.preview !== true) {
      failStatus(serverMessage(payload, t("engine.unreadable")));
      return;
    }
    latest = payload;
    pending = true;
    el("engine-status").textContent = "";
    renderEngineReport();
    const confirm = document.querySelector<HTMLButtonElement>("[data-engine-action='confirm']");
    (confirm ?? el("engine-report")).focus();
  } catch (error) {
    if (token !== state.engineToken) return;
    failStatus(failureOf(error).message);
    el("engine-repair").focus();
  } finally {
    if (token !== state.engineToken) return;
    endBusy();
  }
}

async function confirmRepair(): Promise<void> {
  if (!pending || !state.writable) return;
  const token = ++state.engineToken;
  beginBusy("apply");
  try {
    const payload = await postJSON<EngineCratesPlan>("/api/engine-crates", {
      action: "apply",
      space: state.space,
      confirm: true,
    });
    if (token !== state.engineToken) return;
    if (isQueuedWrite(payload)) {
      pending = false;
      el("engine-status").textContent = t("gigLock.queued");
      return;
    }
    if (payload.snapshot_id) snapshotId = payload.snapshot_id;
    pending = false;
    await bridge.reloadLibrary();
    if (token !== state.engineToken) return;
    await refreshReport(token);
    if (token !== state.engineToken) return;
    el("engine-status").textContent = payload.written
      ? t("engine.written", { count: payload.changed || 0 })
      : "";
  } catch (error) {
    if (token !== state.engineToken) return;
    const failed = failureOf(error);
    failStatus(failed.message);
    if (failed.status === 409) bridge.lockDown(error);
    el("engine-repair").focus();
  } finally {
    if (token !== state.engineToken) return;
    endBusy();
  }
}

async function undoRepair(): Promise<void> {
  if (!snapshotId || !state.writable) return;
  const token = ++state.engineToken;
  beginBusy("apply");
  try {
    const payload = await postJSON<EngineCratesPlan>("/api/engine-crates", {
      action: "undo",
      snapshot_id: snapshotId,
      confirm: true,
    });
    if (token !== state.engineToken) return;
    if (isQueuedWrite(payload)) {
      el("engine-status").textContent = t("gigLock.queued");
      return;
    }
    snapshotId = null;
    pending = false;
    await bridge.reloadLibrary();
    if (token !== state.engineToken) return;
    await refreshReport(token);
  } catch (error) {
    if (token !== state.engineToken) return;
    const failed = failureOf(error);
    failStatus(failed.message);
    if (failed.status === 409) bridge.lockDown(error);
    el("engine-undo").focus();
  } finally {
    if (token !== state.engineToken) return;
    endBusy();
  }
}

async function refreshReport(token: number): Promise<void> {
  const response = await fetch(
    `/api/engine-crates?space=${encodeURIComponent(state.space)}`,
  );
  if (token !== state.engineToken) return;
  const payload = await readJSON<EngineCratesPlan>(response).catch((): null => null);
  if (token !== state.engineToken) return;
  if (!response.ok || payload === null) {
    failStatus(serverMessage(payload, t("engine.unreadable")));
    return;
  }
  latest = payload;
  renderEngineReport();
}

function beginBusy(kind: "check" | "apply"): void {
  for (const id of ["engine-refresh", "engine-repair", "engine-undo"] as const) {
    const button = el(id);
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
  }
  el("engine-panel").setAttribute("aria-busy", "true");
  el("engine-status").textContent = kind === "apply" ? t("engine.repairing") : t("engine.checking");
}

function endBusy(): void {
  const refresh = el("engine-refresh");
  refresh.disabled = false;
  refresh.setAttribute("aria-busy", "false");
  const repair = el("engine-repair");
  repair.disabled = !state.writable || !latest || !needsRepair(latest);
  repair.setAttribute("aria-busy", "false");
  const undo = el("engine-undo");
  undo.disabled = !state.writable || !snapshotId;
  undo.setAttribute("aria-busy", "false");
  el("engine-panel").setAttribute("aria-busy", "false");
}

function failStatus(message: string): void {
  el("engine-status").textContent = message;
}
