/**
 * Spreadsheet tag round-trip.
 *
 * Export downloads CSV or XLSX for the open crate, or the whole space.
 * Import previews a per-cell diff and writes nothing. Apply writes only
 * the accepted cells, after a snapshot, with Serato closed. A file that
 * changed since export is skipped. Audio files are not rewritten.
 *
 * Page text is in the locale catalogs under sheet.*.
 */

import { createElement } from "react";
import { failureOf, postJSON } from "../api";
import { isQueuedWrite } from "../crates/queue-notice";
import { mountIsland, type IslandRoot } from "../../app/mount";
import { SheetTagsPanel } from "../../pages/SheetTagsPanel";
import { bridge } from "../bridge";
import { el } from "../dom";
import { t } from "../i18n";
import { state } from "../state";

export interface SheetChange {
  track_id: number;
  column: string;
  before: string;
  after: string;
  stale: boolean;
}

export interface SheetPreview {
  changes: SheetChange[];
  stale: number[];
  written: number | boolean;
  snapshot_id?: string | null;
}

interface SheetSource {
  body?: string;
  xlsx_base64?: string;
}

let latest: SheetPreview | null = null;
let source: SheetSource | null = null;
let accepted = new Set<string>();
let reportRoot: IslandRoot | undefined;
let reportHost: HTMLElement | null = null;
let token = 0;

/**
 * Attach export, import, and Apply.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireSheetTags(): void {
  const panel = el("sheet-panel");
  if (panel.dataset.sheetWired === "true") return;
  panel.dataset.sheetWired = "true";
  el("sheet-csv").addEventListener("click", () => downloadSheet("csv"));
  el("sheet-xlsx").addEventListener("click", () => downloadSheet("xlsx"));
  el("sheet-file").addEventListener("change", () => {
    const file = el("sheet-file").files?.[0];
    el("sheet-file").value = "";
    if (file) void importSheetFile(file);
  });
  el("sheet-apply").addEventListener("click", () => {
    void applySheetTags();
  });
}

/**
 * Paint the open crate name. Nothing is fetched until a sheet is chosen.
 *
 * @returns {Promise<void>}
 */
export async function loadSheetTags(): Promise<void> {
  paintScope();
  if (latest) renderSheet(latest);
  else clearReport();
  endBusy();
}

/**
 * Show an import or apply failure in the status line.
 *
 * @param error Failure from import or apply.
 * @returns {void}
 */
export function showSheetTagsFailure(error: unknown): void {
  const message = error instanceof Error && error.message
    ? error.message
    : t("sheet.unreadable");
  failStatus(message);
  endBusy();
  el("sheet-file").focus();
}

/**
 * Paint the last diff again in the active language.
 *
 * @returns {void}
 */
export function repaintSheetTags(): void {
  paintScope();
  if (latest) renderSheet(latest);
}

/**
 * Drop the mounted diff.
 *
 * @returns {void}
 */
export function unmountSheetTags(): void {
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
 * Download URL for the open crate, or the whole space.
 *
 * @param kind csv or xlsx.
 * @returns {string}
 */
export function sheetExportHref(kind: "csv" | "xlsx"): string {
  const crate = state.activeCrate === "all" ? "all" : String(state.activeCrate);
  const query = `space=${encodeURIComponent(state.space)}&crate=${encodeURIComponent(crate)}`;
  return `/api/sheet-tags.${kind}?${query}`;
}

/**
 * Preview one chosen CSV or XLSX. Writes nothing.
 *
 * @param file File from the import control.
 * @returns {Promise<void>}
 */
export async function importSheetFile(file: File): Promise<void> {
  const mine = ++token;
  beginBusy(t("sheet.reading"));
  try {
    const next = await sourceOf(file);
    if (mine !== token) return;
    const payload = await postJSON<SheetPreview>("/api/sheet-tags", {
      action: "preview",
      space: state.space,
      crate: crateBody(),
      ...next,
    });
    if (mine !== token) return;
    if (isQueuedWrite(payload)) {
      el("sheet-status").textContent = t("gigLock.queued");
      return;
    }
    source = next;
    accepted = new Set();
    latest = payload;
    el("sheet-status").textContent = "";
    renderSheet(payload);
    el("sheet-report").focus();
  } catch (error) {
    if (mine !== token) return;
    failStatus(failureOf(error).message || t("sheet.unreadable"));
    el("sheet-file").focus();
  } finally {
    if (mine === token) endBusy();
  }
}

/**
 * Write the accepted cells. Stale rows and other cells stay.
 *
 * @returns {Promise<void>}
 */
export async function applySheetTags(): Promise<void> {
  if (!canApply() || !source || !latest) return;
  const mine = ++token;
  beginBusy(t("sheet.applying"));
  try {
    const payload = await postJSON<SheetPreview>("/api/sheet-tags", {
      action: "apply",
      space: state.space,
      crate: crateBody(),
      accept: acceptBody(),
      ...source,
    });
    if (mine !== token) return;
    if (isQueuedWrite(payload)) {
      el("sheet-status").textContent = t("gigLock.queued");
      return;
    }
    const count = typeof payload.written === "number" ? payload.written : 0;
    if (count) await bridge.reloadLibrary();
    if (mine !== token) return;
    accepted = new Set();
    latest = { ...payload, written: count };
    el("sheet-status").textContent = count ? t("sheet.written", { count }) : "";
    const again = await postJSON<SheetPreview>("/api/sheet-tags", {
      action: "preview",
      space: state.space,
      crate: crateBody(),
      ...source,
    });
    if (mine !== token) return;
    latest = again;
    renderSheet(again);
    el("sheet-report").focus();
  } catch (error) {
    if (mine !== token) return;
    const failed = failureOf(error);
    failStatus(failed.message);
    if (failed.status === 409) bridge.lockDown(error);
    el("sheet-apply").focus();
  } finally {
    if (mine === token) endBusy();
  }
}

function downloadSheet(kind: "csv" | "xlsx"): void {
  const link = document.createElement("a");
  link.href = sheetExportHref(kind);
  link.download = kind === "csv" ? "tag-export.csv" : "tag-export.xlsx";
  link.click();
}

function crateBody(): number | "all" {
  return state.activeCrate === "all" ? "all" : state.activeCrate;
}

function acceptBody(): { track_id: number; column: string }[] {
  const cells: { track_id: number; column: string }[] = [];
  for (const key of accepted) {
    const split = key.indexOf(":");
    const track = Number(key.slice(0, split));
    const column = key.slice(split + 1);
    if (Number.isInteger(track) && column) cells.push({ track_id: track, column });
  }
  return cells;
}

async function sourceOf(file: File): Promise<SheetSource> {
  const name = file.name.toLowerCase();
  if (name.endsWith(".xlsx")) {
    return { xlsx_base64: bytesToBase64(new Uint8Array(await file.arrayBuffer())) };
  }
  if (name.endsWith(".csv") || file.type === "text/csv") {
    return { body: await file.text() };
  }
  throw new Error(t("sheet.needFile"));
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const size = 0x8000;
  for (let index = 0; index < bytes.length; index += size) {
    binary += String.fromCharCode(...bytes.subarray(index, index + size));
  }
  return btoa(binary);
}

function paintScope(): void {
  if (state.activeCrate === "all") {
    el("sheet-tags-scope").textContent = t("crates.allTracks");
    return;
  }
  const crate = state.crates.find((row) => row.id === state.activeCrate);
  el("sheet-tags-scope").textContent = crate?.name || t("crates.allTracks");
}

function renderSheet(payload: SheetPreview): void {
  const report = el("sheet-report");
  if (reportRoot && reportHost !== report) {
    reportRoot.unmount();
    reportRoot = undefined;
  }
  reportHost = report;
  reportRoot = mountIsland(
    report,
    createElement(SheetTagsPanel, {
      preview: payload,
      acceptedKeys: [...accepted],
      onToggle,
    }),
    reportRoot,
  );
}

function clearReport(): void {
  unmountSheetTags();
  el("sheet-report").replaceChildren();
}

function onToggle(key: string, on: boolean): void {
  if (on) accepted.add(key);
  else accepted.delete(key);
  if (latest) renderSheet(latest);
  endBusy();
}

function canApply(): boolean {
  return state.writable && accepted.size > 0 && source !== null;
}

function beginBusy(message: string): void {
  for (const id of ["sheet-csv", "sheet-xlsx", "sheet-apply"] as const) {
    const button = el(id);
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
  }
  el("sheet-file").disabled = true;
  el("sheet-panel").setAttribute("aria-busy", "true");
  el("sheet-status").textContent = message;
}

function endBusy(): void {
  for (const id of ["sheet-csv", "sheet-xlsx"] as const) {
    const button = el(id);
    button.disabled = false;
    button.setAttribute("aria-busy", "false");
  }
  const apply = el("sheet-apply");
  apply.disabled = !canApply();
  apply.setAttribute("aria-busy", "false");
  el("sheet-file").disabled = false;
  el("sheet-panel").setAttribute("aria-busy", "false");
}

function failStatus(message: string): void {
  el("sheet-status").textContent = message;
}
