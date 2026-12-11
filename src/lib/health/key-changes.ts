/**
 * Key changes: list keys Serato changed after crateCraft wrote them.
 *
 * GET /api/key-changes is read-only. POST restore writes only when
 * confirm is true, with Serato closed, and only for the ids the DJ
 * included. Undo puts that snapshot back. A cancelled restore does not
 * post. KeyChangesPanel paints the grid. The view covers the whole space.
 *
 * Page text is in the locale catalogs under keychange.*.
 */

import { createElement } from "react";
import { failureOf, postJSON, readJSON } from "../api";
import { isQueuedWrite } from "../crates/queue-notice";
import type { KeyChangesReport, KeyChangesTrack } from "../api-types";
import { mountIsland, type IslandRoot } from "../../app/mount";
import { KeyChangesPanel } from "../../pages/KeyChangesPanel";
import { bridge } from "../bridge";
import { el } from "../dom";
import { t } from "../i18n";
import { state } from "../state";

let latest: KeyChangesReport | null = null;
let confirmRestore = false;
let snapshotId = "";
const accepted = new Set<number>();
let disagreeOnly = false;
let reportRoot: IslandRoot | undefined;
let reportHost: HTMLElement | null = null;

const BUTTONS = ["keychange-refresh", "keychange-restore", "keychange-undo"] as const;

/**
 * Attach Check again, Disagree only, Restore, Undo, and the confirm button.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireKeyChanges(): void {
  const panel = el("keychange-panel");
  if (panel.dataset.keychangeWired === "true") return;
  panel.dataset.keychangeWired = "true";
  el("keychange-refresh").addEventListener("click", () => {
    void loadKeyChanges();
  });
  el("keychange-disagree").addEventListener("change", () => {
    disagreeOnly = el("keychange-disagree").checked;
    void loadKeyChanges();
  });
  el("keychange-restore").addEventListener("click", () => {
    if (!chosen(latest).length) {
      el("keychange-status").textContent = t("keychange.none");
      confirmRestore = false;
      if (latest) renderKeyChangesReport(latest);
      return;
    }
    confirmRestore = true;
    if (latest) renderKeyChangesReport(latest);
    el("keychange-report").focus();
  });
  el("keychange-undo").addEventListener("click", () => {
    void undoRestore();
  });
  el("keychange-report").addEventListener("click", (event) => {
    const button = (event.target as HTMLElement).closest<HTMLButtonElement>("[data-keychange-action]");
    if (!button || button.disabled) return;
    if (button.dataset.keychangeAction === "confirm-restore") void restoreKeys();
  });
}

/**
 * Ask for a scan of the open space.
 *
 * The previous report stays on screen until this reply arrives. Check
 * again is disabled while the request runs. Nothing is written.
 *
 * @returns {Promise<void>}
 */
export async function loadKeyChanges(): Promise<void> {
  const token = ++state.keychangeToken;
  confirmRestore = false;
  accepted.clear();
  beginBusy("check");
  let settle: "report" | "none" = "none";
  try {
    disagreeOnly = el("keychange-disagree").checked;
    const flag = disagreeOnly ? "&disagree_only=1" : "";
    const response = await fetch(
      `/api/key-changes?space=${encodeURIComponent(state.space)}${flag}`,
    );
    if (token !== state.keychangeToken) return;
    if (!response.ok) {
      const failed = await readJSON<KeyChangesReport>(response).catch((): null => null);
      throw new Error(failed?.error || t("keychange.loadFailed"));
    }
    const payload = await readJSON<KeyChangesReport>(response).catch((): null => null);
    if (token !== state.keychangeToken) return;
    if (!payload || !Array.isArray(payload.tracks)) throw new Error(t("keychange.loadFailed"));
    latest = payload;
    el("keychange-status").textContent = "";
    renderKeyChangesReport(payload);
    settle = "report";
  } catch (error) {
    if (token !== state.keychangeToken) return;
    showKeyChangesFailure(error);
  } finally {
    if (token === state.keychangeToken) endBusy();
    if (settle === "report") el("keychange-report").focus();
  }
}

/**
 * Show a scan or write failure in the status line.
 *
 * The report already on screen stays. Focus moves to Check again.
 *
 * @param error Failure from the key-changes view.
 * @returns {void}
 */
export function showKeyChangesFailure(error: unknown): void {
  const failed = failureOf(error);
  const message = failed.message || t("keychange.loadFailed");
  el("keychange-status").textContent = message;
  endBusy();
  if (failed.status === 409) bridge.lockDown(error);
  el("keychange-refresh").focus();
}

/**
 * Paint the counts and the key Data Grid.
 *
 * @param payload JSON from GET /api/key-changes.
 * @returns {void}
 */
export function renderKeyChangesReport(payload: KeyChangesReport): void {
  el("keychange-scope").textContent = t("gig.wholeSpace");
  const report = el("keychange-report");
  if (reportRoot && reportHost !== report) {
    reportRoot.unmount();
    reportRoot = undefined;
  }
  reportHost = report;
  reportRoot = mountIsland(
    report,
    createElement(KeyChangesPanel, {
      payload,
      accepted: new Set(accepted),
      confirmRestore,
      writable: state.writable,
      onToggle: toggle,
    }),
    reportRoot,
  );
}

/**
 * Unmount the key-changes Data Grid island.
 *
 * Tests replace `document.body` between cases. Unmount first so the
 * Data Grid scheduler does not run after jsdom tears the window down.
 *
 * @returns {void}
 */
export function unmountKeyChanges(): void {
  state.keychangeToken += 1;
  latest = null;
  confirmRestore = false;
  snapshotId = "";
  accepted.clear();
  disagreeOnly = false;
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
 * locale-wiring calls this on a language change. Nothing is fetched.
 *
 * @returns {void}
 */
export function repaintKeyChanges(): void {
  el("keychange-scope").textContent = t("gig.wholeSpace");
  if (latest) renderKeyChangesReport(latest);
}

function toggle(id: number): void {
  if (accepted.has(id)) accepted.delete(id);
  else accepted.add(id);
  confirmRestore = false;
  if (latest) renderKeyChangesReport(latest);
  endBusy();
}

function chosen(payload: KeyChangesReport | null): KeyChangesTrack[] {
  if (!payload) return [];
  return payload.tracks.filter((row) => row.disagree && accepted.has(row.id));
}

async function restoreKeys(): Promise<void> {
  const rows = chosen(latest);
  if (!state.writable || !rows.length) return;
  const token = ++state.keychangeToken;
  beginBusy("restore");
  disagreeOnly = el("keychange-disagree").checked;
  const expected: Record<string, string> = {};
  for (const row of rows) expected[String(row.id)] = row.new;
  try {
    const payload = await postJSON<KeyChangesReport>("/api/key-changes", {
      action: "restore",
      confirm: true,
      space: state.space,
      ids: rows.map((row) => row.id),
      expected,
      disagree_only: disagreeOnly,
    });
    if (token !== state.keychangeToken) return;
    if (isQueuedWrite(payload)) {
      el("keychange-status").textContent = t("gigLock.queued");
      return;
    }
    confirmRestore = false;
    accepted.clear();
    snapshotId = payload.snapshot_id || snapshotId;
    latest = payload;
    const count = payload.restored ?? rows.length;
    el("keychange-status").textContent = payload.written
      ? t("keychange.restored", { count })
      : t("keychange.none");
    renderKeyChangesReport(payload);
    el("keychange-report").focus();
  } catch (error) {
    if (token !== state.keychangeToken) return;
    showKeyChangesFailure(error);
  } finally {
    if (token === state.keychangeToken) endBusy();
  }
}

async function undoRestore(): Promise<void> {
  if (!state.writable || !snapshotId) return;
  const token = ++state.keychangeToken;
  beginBusy("undo");
  try {
    const payload = await postJSON<KeyChangesReport>("/api/key-changes", {
      action: "undo",
      confirm: true,
      snapshot_id: snapshotId,
      space: state.space,
    });
    if (token !== state.keychangeToken) return;
    if (isQueuedWrite(payload)) {
      el("keychange-status").textContent = t("gigLock.queued");
      return;
    }
    snapshotId = "";
    await loadKeyChanges();
    el("keychange-status").textContent = t("keychange.undone");
  } catch (error) {
    if (token !== state.keychangeToken) return;
    showKeyChangesFailure(error);
  } finally {
    if (token === state.keychangeToken) endBusy();
  }
}

function beginBusy(kind: "check" | "restore" | "undo"): void {
  for (const id of BUTTONS) {
    const button = el(id);
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
  }
  el("keychange-panel").setAttribute("aria-busy", "true");
  const status = kind === "restore"
    ? t("keychange.restoring")
    : kind === "undo"
      ? t("keychange.undoing")
      : t("keychange.checking");
  el("keychange-status").textContent = status;
}

function endBusy(): void {
  const refresh = el("keychange-refresh");
  refresh.disabled = false;
  refresh.setAttribute("aria-busy", "false");
  const restore = el("keychange-restore");
  const listed = Boolean(latest?.tracks.some((row) => row.disagree));
  restore.disabled = !state.writable || !listed;
  restore.setAttribute("aria-busy", "false");
  const undo = el("keychange-undo");
  undo.disabled = !state.writable || !snapshotId;
  undo.setAttribute("aria-busy", "false");
  el("keychange-panel").setAttribute("aria-busy", "false");
}
