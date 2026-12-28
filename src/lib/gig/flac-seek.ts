/**
 * FLAC seek-table report engine.
 *
 * Typed against GET /api/flac-seek. The check itself does not write.
 * A newer selection ignores a late response. The report is painted by
 * `FlacSeekReport` on `GigContext`. Apply and Undo go through
 * `flac-seek-apply.ts` after a confirm.
 *
 * Page text is in the locale catalogs under flacseek.*.
 */

import { createElement } from "react";
import { readJSON } from "../api";
import type { FlacSeekReport } from "../api-types";
import { mountIsland, type IslandRoot } from "../../app/mount";
import type { FlacSeekSnapshot } from "../../containers/GigContext";
import { FlacSeekReport as FlacSeekReportView } from "../../pages/FlacSeekReport";
import { el } from "../dom";
import { serverMessage, t } from "../i18n";
import { state } from "../state";
import { onFlacSeekBusy, onFlacSeekReload } from "./flac-seek-apply";
import { flacSeekScopeLabel } from "./flac-seek-view";

type FlacSeekListener = (snapshot: FlacSeekSnapshot) => void;

const listeners = new Set<FlacSeekListener>();

let latest: FlacSeekReport | null = null;
let busy = false;
let islandRoot: IslandRoot | null = null;

function emit(): void {
  const snapshot = getFlacSeekSnapshot();
  for (const listener of listeners) listener(snapshot);
}

function setFlacSeekBusy(value: boolean): void {
  busy = value;
  emit();
}

function beginBusy(): void {
  const button = el("flacseek-refresh");
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  el("flacseek-panel").setAttribute("aria-busy", "true");
  el("flacseek-status").textContent = t("flacseek.checking");
}

function endBusy(): void {
  const button = el("flacseek-refresh");
  button.disabled = false;
  button.setAttribute("aria-busy", "false");
  el("flacseek-panel").setAttribute("aria-busy", "false");
}

function failStatus(message: string): void {
  el("flacseek-status").textContent = message;
}

function updateScope(): void {
  el("flacseek-scope").textContent = flacSeekScopeLabel();
}

/**
 * Return a copy of the FLAC seek-table snapshot.
 *
 * @returns The current report, scope label, and whether a write is in progress.
 */
export function getFlacSeekSnapshot(): FlacSeekSnapshot {
  return { report: latest, scope: flacSeekScopeLabel(), busy };
}

/**
 * Run a callback after each FLAC seek-table change.
 *
 * @param listener Called with a snapshot. Do not mutate it.
 * @returns {() => void} Unsubscribe.
 */
export function subscribeFlacSeek(listener: FlacSeekListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Attach Check again and mount the React report.
 *
 * @returns {void}
 */
export function wireFlacSeek(): void {
  const panel = el("flacseek-panel");
  if (panel.dataset.flacseekWired === "true") return;
  panel.dataset.flacseekWired = "true";
  onFlacSeekReload(() => loadFlacSeek());
  onFlacSeekBusy(setFlacSeekBusy);
  el("flacseek-refresh").addEventListener("click", () => {
    void loadFlacSeek();
  });
  islandRoot = mountIsland(el("flacseek-report"), createElement(FlacSeekReportView));
}

/**
 * Unmount the FLAC seek-table Data Grid island.
 *
 * @returns {void}
 */
export function unmountFlacSeek(): void {
  state.flacseekToken += 1;
  if (!islandRoot) return;
  try {
    islandRoot.unmount();
  } catch {
    // installPage already dropped the host.
  }
  islandRoot = null;
}

/**
 * Ask for a read-only FLAC seek-table check of the open crate or space.
 *
 * @returns {Promise<void>}
 */
export async function loadFlacSeek(): Promise<void> {
  const token = ++state.flacseekToken;
  beginBusy();
  let settle: "report" | "retry" | "none" = "none";
  const crate = state.activeCrate === "all" ? "all" : String(state.activeCrate);
  try {
    const response = await fetch(
      `/api/flac-seek?space=${encodeURIComponent(state.space)}&crate=${encodeURIComponent(crate)}`,
    );
    if (token !== state.flacseekToken) return;
    const payload = await readJSON<FlacSeekReport>(response).catch((): null => null);
    if (token !== state.flacseekToken) return;
    if (!response.ok || payload === null) {
      failStatus(serverMessage(payload, t("flacseek.unreadable")));
      settle = "retry";
      return;
    }
    latest = payload;
    el("flacseek-status").textContent = "";
    updateScope();
    emit();
    settle = "report";
  } catch {
    if (token !== state.flacseekToken) return;
    failStatus(t("flacseek.unreachable"));
    settle = "retry";
  } finally {
    if (token !== state.flacseekToken) return;
    endBusy();
    if (settle === "retry") el("flacseek-refresh").focus();
    if (settle === "report") el("flacseek-report").focus();
  }
}

/**
 * Show a FLAC seek-table failure in the status line.
 *
 * @param error Failure from loadFlacSeek.
 * @returns {void}
 */
export function showFlacSeekFailure(error: unknown): void {
  const message = error instanceof Error && error.message
    ? error.message
    : t("flacseek.unreadable");
  failStatus(message);
  endBusy();
  el("flacseek-refresh").focus();
}

/**
 * Paint the last report again in the active language.
 *
 * @returns {void}
 */
export function repaintFlacSeek(): void {
  updateScope();
  emit();
}
