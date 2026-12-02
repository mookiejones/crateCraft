/**
 * Stale stick check.
 *
 * GET /api/stale-stick compares an already-exported stick with the current
 * crates. The stick and the library are only read. The button stays on
 * while Serato is open. An empty path does not ask the server.
 */

import type { StaleStickReport } from "../api-types";
import { failureOf, readJSON } from "../api";
import { el } from "../dom";
import { serverMessage, t, type MessageKey } from "../i18n";
import { state } from "../state";
import { setNotice } from "../ui/notice-store";

const COVERAGE: readonly [string, string][] = [
  ["export_pdb", "export.pdb"],
  ["onelibrary", "OneLibrary"],
  ["serato", "_Serato_"],
];

const REASON_KEYS: Record<string, MessageKey> = {
  source_offline: "stale.reason.source_offline",
  file_missing: "stale.reason.file_missing",
  added_after_export: "stale.reason.added_after_export",
  format_unsupported: "stale.reason.format_unsupported",
  not_on_stick: "stale.reason.not_on_stick",
};

let token = 0;
let last: StaleStickReport | null = null;

/**
 * Attach Compare stick.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireStale(): void {
  const panel = el("stale-panel");
  if (panel.dataset.staleWired === "true") return;
  panel.dataset.staleWired = "true";
  el("stale-run").addEventListener("click", () => {
    void loadStale();
  });
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountStale(): void {
  token += 1;
  last = null;
}

/**
 * Compare the path in the field, or ask for one when it is empty.
 *
 * @returns {Promise<void>}
 */
export async function loadStale(): Promise<void> {
  const drive = el("stale-drive").value.trim();
  if (!drive) {
    last = null;
    el("stale-status").textContent = t("stale.need");
    el("stale-report").replaceChildren();
    return;
  }
  const mine = ++token;
  el("stale-panel").setAttribute("aria-busy", "true");
  try {
    const url = `/api/stale-stick?drive=${encodeURIComponent(drive)}&space=${encodeURIComponent(state.space)}`;
    const response = await fetch(url);
    if (mine !== token) return;
    const payload = await readJSON<StaleStickReport>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null || typeof payload.error === "string") {
      fail(serverMessage(payload, t("stale.unreachable")));
      return;
    }
    last = payload;
    paint(payload);
    el("stale-report").focus();
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("stale.unreachable"));
  } finally {
    if (mine === token) el("stale-panel").setAttribute("aria-busy", "false");
  }
}

/**
 * Show a load failure in the status line.
 *
 * @param error Failure from loadStale.
 * @returns {void}
 */
export function showStaleFailure(error: unknown): void {
  fail(failureOf(error).message || t("stale.unreachable"));
}

/**
 * Paint the last report again in the active language.
 *
 * @returns {void}
 */
export function repaintStale(): void {
  if (last) {
    paint(last);
    return;
  }
  if (!el("stale-drive").value.trim()) {
    el("stale-status").textContent = t("stale.need");
  }
}

function paint(report: StaleStickReport): void {
  const count = typeof report.missing_count === "number" ? report.missing_count : 0;
  el("stale-status").textContent = count === 0
    ? t("stale.none")
    : t("stale.missing", { count });
  const reportEl = el("stale-report");
  reportEl.replaceChildren();
  const coverage = document.createElement("p");
  coverage.textContent = t("stale.coverage");
  reportEl.append(coverage);
  const list = document.createElement("ul");
  const states = report.coverage ?? {};
  for (const [id, label] of COVERAGE) {
    const item = document.createElement("li");
    const word = states[id] === "checked" ? t("stale.checked") : t("stale.notChecked");
    item.textContent = `${label}: ${word}`;
    list.append(item);
  }
  reportEl.append(list);
  for (const crate of report.crates ?? []) {
    const missing = crate.missing ?? [];
    if (!missing.length) continue;
    const heading = document.createElement("p");
    heading.textContent = crate.name || "";
    reportEl.append(heading);
    const rows = document.createElement("ul");
    for (const row of missing) {
      const item = document.createElement("li");
      const reasonKey = REASON_KEYS[row.code || ""];
      const reason = reasonKey ? t(reasonKey) : (row.code || "");
      item.textContent = `${row.track || row.path || ""} — ${reason}`;
      rows.append(item);
    }
    reportEl.append(rows);
  }
}

function fail(message: string): void {
  el("stale-status").textContent = message;
  setNotice(message, "error");
}
