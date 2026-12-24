/**
 * Import a Serato or rekordbox stick into the library.
 *
 * GET /api/stick-import lists drives or crates. POST preview is read-only.
 * Apply copies only new files after confirm. The stick is never written.
 */

import { failureOf, postJSON, readJSON } from "../api";
import { el } from "../dom";
import { serverMessage, t } from "../i18n";
import { setNotice } from "../ui/notice-store";
import { openConfirm } from "../ui/shared-dialog";
import { state } from "../state";

export interface StickImportCrate {
  name?: string;
  kind?: string;
  tracks?: { file?: string; path?: string | null }[];
}

export interface StickImportCopy {
  dest_path?: string;
  file?: string;
}

export interface StickImportPlan {
  preview?: boolean;
  written?: boolean;
  status?: string;
  drive?: string;
  kind?: string | null;
  dest?: string;
  dest_default?: string;
  crates?: StickImportCrate[];
  copy?: StickImportCopy[];
  crate_count?: number;
  track_count?: number;
  copy_count?: number;
  matched_count?: number;
  skipped_count?: number;
  overwrite_refused?: number;
  fingerprint?: string;
  snapshot_id?: string | null;
  drives?: { path?: string; label?: string }[];
  error?: string;
}

let token = 0;
let last: StickImportPlan | null = null;

/**
 * Attach List, Preview, Import, and Undo.
 *
 * @returns {void}
 */
export function wireStickImport(): void {
  const panel = el("importstick-panel");
  if (panel.dataset.importstickWired === "true") return;
  panel.dataset.importstickWired = "true";
  el("importstick-list").addEventListener("click", () => {
    void loadStickImport();
  });
  el("importstick-preview").addEventListener("click", () => {
    void previewStickImport();
  });
  el("importstick-apply").addEventListener("click", () => {
    void applyStickImport();
  });
  el("importstick-undo").addEventListener("click", () => {
    void undoStickImport();
  });
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountStickImport(): void {
  token += 1;
  last = null;
}

/**
 * List crates on the typed stick, or ask for a path when it is empty.
 *
 * @returns {Promise<void>}
 */
export async function loadStickImport(): Promise<void> {
  const drive = el("importstick-drive").value.trim();
  if (!drive) {
    last = null;
    el("importstick-status").textContent = t("importstick.need");
    el("importstick-report").replaceChildren();
    return;
  }
  const mine = ++token;
  el("importstick-panel").setAttribute("aria-busy", "true");
  try {
    const response = await fetch(`/api/stick-import?drive=${encodeURIComponent(drive)}`);
    if (mine !== token) return;
    const payload = await readJSON<StickImportPlan>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null || typeof payload.error === "string") {
      fail(serverMessage(payload, t("importstick.unreachable")));
      return;
    }
    last = payload;
    if (!el("importstick-dest").value.trim() && payload.dest_default) {
      el("importstick-dest").value = payload.dest_default;
    }
    paint(payload);
    el("importstick-report").focus();
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("importstick.unreachable"));
  } finally {
    if (mine === token) el("importstick-panel").setAttribute("aria-busy", "false");
  }
}

/**
 * Preview the copy, the matches, and the destination. Writes nothing.
 *
 * @returns {Promise<void>}
 */
export async function previewStickImport(): Promise<void> {
  await postPlan("preview", false);
}

/**
 * Copy new files and recreate crates after confirm.
 *
 * @returns {Promise<void>}
 */
export async function applyStickImport(): Promise<void> {
  if (!last?.fingerprint) {
    fail(t("importstick.needPreview"));
    return;
  }
  const confirmed = await openConfirm({
    title: t("importstick.apply"),
    message: t("importstick.confirm", {
      copy: last.copy_count ?? 0,
      dest: last.dest || el("importstick-dest").value.trim(),
    }),
    confirmLabel: t("importstick.apply"),
  });
  if (!confirmed) return;
  await postPlan("apply", true);
}

/**
 * Put the last import snapshot back.
 *
 * @returns {Promise<void>}
 */
export async function undoStickImport(): Promise<void> {
  const snapshot = last?.snapshot_id;
  if (!snapshot) {
    fail(t("importstick.noUndo"));
    return;
  }
  const mine = ++token;
  try {
    const payload = await postJSON<StickImportPlan>("/api/stick-import", {
      action: "undo",
      confirm: true,
      snapshot_id: snapshot,
    });
    if (mine !== token) return;
    last = payload;
    el("importstick-status").textContent = t("importstick.undone");
    setNotice(t("importstick.undone"), "info");
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("importstick.unreachable"));
  }
}

/**
 * Show a load failure in the status line.
 *
 * @param error Failure from a stick-import request.
 * @returns {void}
 */
export function showStickImportFailure(error: unknown): void {
  fail(failureOf(error).message || t("importstick.unreachable"));
}

/**
 * Paint the last report again in the active language.
 *
 * @returns {void}
 */
export function repaintStickImport(): void {
  if (last) {
    paint(last);
    return;
  }
  if (!el("importstick-drive").value.trim()) {
    el("importstick-status").textContent = t("importstick.need");
  }
}

async function postPlan(action: "preview" | "apply", confirm: boolean): Promise<void> {
  const drive = el("importstick-drive").value.trim();
  const dest = el("importstick-dest").value.trim();
  if (!drive) {
    fail(t("importstick.need"));
    return;
  }
  if (!dest) {
    fail(t("importstick.needDest"));
    return;
  }
  const mine = ++token;
  el("importstick-panel").setAttribute("aria-busy", "true");
  try {
    const payload = await postJSON<StickImportPlan>("/api/stick-import", {
      action,
      drive,
      dest,
      space: state.space,
      confirm,
      import_cues: el("importstick-cues").checked,
      fingerprint: last?.fingerprint,
    });
    if (mine !== token) return;
    last = payload;
    paint(payload);
    el("importstick-report").focus();
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("importstick.unreachable"));
  } finally {
    if (mine === token) el("importstick-panel").setAttribute("aria-busy", "false");
  }
}

function paint(report: StickImportPlan): void {
  if (report.status === "not_connected") {
    el("importstick-status").textContent = t("importstick.offline");
  } else if (report.written) {
    el("importstick-status").textContent = [
      t("importstick.copiedCount", { count: report.copy_count ?? 0 }),
      t("importstick.alreadyCount", { count: report.matched_count ?? 0 }),
    ].join(" ");
  } else if (report.copy_count != null) {
    el("importstick-status").textContent = [
      t("importstick.newCount", { count: report.copy_count ?? 0 }),
      t("importstick.matchCount", { count: report.matched_count ?? 0 }),
      t("importstick.crateCount", { count: report.crates?.length ?? 0 }),
    ].join(", ");
  } else {
    el("importstick-status").textContent = [
      t("importstick.crateCount", { count: report.crate_count ?? report.crates?.length ?? 0 }),
      t("count.tracks", { count: report.track_count ?? 0 }),
    ].join(", ");
  }
  const reportEl = el("importstick-report");
  reportEl.replaceChildren();
  const kind = document.createElement("p");
  kind.textContent = t("importstick.kind", { kind: report.kind || "" });
  reportEl.append(kind);
  if (report.dest) {
    const dest = document.createElement("p");
    dest.textContent = t("importstick.destLine", { dest: report.dest });
    reportEl.append(dest);
  }
  const list = document.createElement("ul");
  for (const crate of report.crates ?? []) {
    const item = document.createElement("li");
    const tracks = crate.tracks?.length ?? 0;
    item.textContent = t("importstick.crateLine", {
      name: crate.name || "",
      count: tracks,
    });
    list.append(item);
  }
  reportEl.append(list);
  for (const item of report.copy ?? []) {
    if (!item.dest_path) continue;
    const line = document.createElement("p");
    line.textContent = t("importstick.copyLine", { dest: item.dest_path });
    reportEl.append(line);
  }
  if ((report.overwrite_refused ?? 0) > 0) {
    const refuse = document.createElement("p");
    refuse.textContent = t("importstick.overwrite");
    reportEl.append(refuse);
  }
}

function fail(message: string): void {
  el("importstick-status").textContent = message;
  setNotice(message, "error");
}
