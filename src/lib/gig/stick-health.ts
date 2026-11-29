/**
 * Read-only Stick check engine.
 *
 * GET /api/stick-health lists drives. GET /api/stick-health?drive= times a
 * sample and reads it back. Neither request writes the stick or the library.
 * A later reply is ignored when a newer check has started.
 */

import { createElement } from "react";
import { readJSON } from "../api";
import type { StickDriveList, StickDriveRow, StickHealthReport } from "../api-types";
import { mountIsland, type IslandRoot } from "../../app/mount";
import { StickHealthPanel } from "../../pages/StickHealthPanel";
import type { StickSnapshot } from "../../containers/GigContext";
import { el } from "../dom";
import { serverMessage, t } from "../i18n";
import { state } from "../state";

type StickListener = (snapshot: StickSnapshot) => void;

const listeners = new Set<StickListener>();

let latest: StickHealthReport | null = null;
let drives: StickDriveRow[] = [];
let statusText = "";
let busy = false;
let islandRoot: IslandRoot | null = null;

function emit(): void {
  const snapshot = getStickSnapshot();
  for (const listener of listeners) listener(snapshot);
}

/**
 * Return a copy of the Stick check snapshot.
 *
 * @returns The current report, drive list, and status line.
 */
export function getStickSnapshot(): StickSnapshot {
  return { report: latest, drives: drives.slice(), status: statusText, busy };
}

/**
 * Run a callback after each Stick check change.
 *
 * The callback is not run immediately. Call `getStickSnapshot` for the
 * current snapshot. The returned function removes the callback.
 *
 * @param listener Called with a snapshot. Do not mutate it.
 * @returns Unsubscribes the listener.
 */
export function subscribeStick(listener: StickListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function paintDrives(): void {
  const select = el("stick-drive");
  const previous = select.value;
  select.replaceChildren();
  for (const drive of drives) {
    const option = document.createElement("option");
    option.value = drive.path;
    option.textContent = drive.label || drive.path;
    select.append(option);
  }
  if (previous && [...select.options].some((option) => option.value === previous)) {
    select.value = previous;
  }
  select.disabled = drives.length === 0;
}

function beginBusy(): void {
  busy = true;
  const button = el("stick-run");
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  el("stick-panel").setAttribute("aria-busy", "true");
  el("stick-status").textContent = t("stick.checking");
  emit();
}

function endBusy(): void {
  busy = false;
  const button = el("stick-run");
  button.disabled = drives.length === 0;
  button.setAttribute("aria-busy", "false");
  el("stick-panel").setAttribute("aria-busy", "false");
  emit();
}

/**
 * Attach Check stick and mount the React report.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireStick(): void {
  const panel = el("stick-panel");
  if (panel.dataset.stickWired === "true") return;
  panel.dataset.stickWired = "true";
  el("stick-run").addEventListener("click", () => {
    const path = el("stick-drive").value;
    if (!path) {
      statusText = t("stick.noDrives");
      el("stick-status").textContent = statusText;
      emit();
      return;
    }
    void runStickCheck(path);
  });
  islandRoot = mountIsland(el("stick-report"), createElement(StickHealthPanel));
}

/**
 * Unmount the Stick check report.
 *
 * Tests replace `document.body` between cases. Unmount first so a later
 * paint does not touch a host that is gone.
 *
 * @returns {void}
 */
export function unmountStick(): void {
  state.stickToken += 1;
  if (!islandRoot) return;
  try {
    islandRoot.unmount();
  } catch {
    // installPage already dropped the host.
  }
  islandRoot = null;
}

/**
 * List candidate drives. Does not time a sample.
 *
 * @returns {Promise<void>}
 */
export async function loadStickView(): Promise<void> {
  wireStick();
  const token = ++state.stickToken;
  beginBusy();
  try {
    const response = await fetch("/api/stick-health");
    if (token !== state.stickToken) return;
    const payload = await readJSON<StickDriveList>(response).catch((): null => null);
    if (token !== state.stickToken) return;
    if (!response.ok || payload === null || !Array.isArray(payload.drives)) {
      statusText = serverMessage(payload, t("stick.unreadable"));
      el("stick-status").textContent = statusText;
      endBusy();
      return;
    }
    drives = payload.drives.filter((row) => typeof row.path === "string" && row.path !== "");
    paintDrives();
    statusText = drives.length ? "" : t("stick.noDrives");
    el("stick-status").textContent = statusText;
    endBusy();
    if (drives.length === 1 && drives[0]) {
      await runStickCheck(drives[0].path);
    }
  } catch {
    if (token !== state.stickToken) return;
    statusText = t("stick.unreadable");
    el("stick-status").textContent = statusText;
    endBusy();
  }
}

/**
 * Time the sample on one drive.
 *
 * @param path Drive folder from the picker.
 * @returns {Promise<void>}
 */
export async function runStickCheck(path: string): Promise<void> {
  wireStick();
  const token = ++state.stickToken;
  beginBusy();
  try {
    const response = await fetch(`/api/stick-health?drive=${encodeURIComponent(path)}`);
    if (token !== state.stickToken) return;
    const payload = await readJSON<StickHealthReport>(response).catch((): null => null);
    if (token !== state.stickToken) return;
    if (!response.ok || payload === null || typeof payload.status !== "string") {
      statusText = serverMessage(payload, t("stick.unreadable"));
      el("stick-status").textContent = statusText;
      endBusy();
      el("stick-run").focus();
      return;
    }
    latest = payload;
    statusText = "";
    el("stick-status").textContent = "";
    endBusy();
    el("stick-report").focus();
  } catch {
    if (token !== state.stickToken) return;
    statusText = t("stick.unreadable");
    el("stick-status").textContent = statusText;
    endBusy();
    el("stick-run").focus();
  }
}

/**
 * Show a failed load on the status line.
 *
 * @param error Failure from the caller. The message is shown when it is text.
 * @returns {void}
 */
export function showStickFailure(error: unknown): void {
  const message = error instanceof Error && error.message
    ? error.message
    : t("stick.unreadable");
  statusText = message;
  const status = document.getElementById("stick-status");
  if (status) status.textContent = message;
  busy = false;
  emit();
}

/**
 * Paint the last report again in the active language.
 *
 * The React report reads `t()` on each render, so emitting is enough.
 *
 * @returns {void}
 */
export function repaintStick(): void {
  emit();
}
