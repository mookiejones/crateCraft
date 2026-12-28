/**
 * Roll back Serato safely (#384).
 *
 * GET /api/serato-rollback warns about Flexible-only grids and checks
 * whether Serato is running. POST snapshot with confirm true saves both
 * databases and every drive's _Serato_ through the snapshot store. The
 * helper never uninstalls Serato. The archive link is shown after that
 * snapshot.
 */

import type { SeratoRollbackReport } from "../api-types";
import { failureOf, postJSON, readJSON } from "../api";
import { el } from "../dom";
import { serverMessage, t } from "../i18n";
import { state } from "../state";
import { openConfirm } from "../ui/shared-dialog";
import { setNotice } from "../ui/notice-store";

let token = 0;
let last: SeratoRollbackReport | null = null;
let busy = false;

/**
 * Attach Refresh and Snapshot.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireRollback(): void {
  const panel = el("rollback-panel");
  if (panel.dataset.rollbackWired === "true") return;
  panel.dataset.rollbackWired = "true";
  el("rollback-refresh").addEventListener("click", () => {
    void loadRollback();
  });
  el("rollback-snapshot").addEventListener("click", () => {
    void snapshotThenArchive();
  });
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountRollback(): void {
  token += 1;
  last = null;
  busy = false;
}

/**
 * Load the read-only rollback report.
 *
 * @returns {Promise<void>}
 */
export async function loadRollback(): Promise<void> {
  const mine = ++token;
  el("rollback-panel").setAttribute("aria-busy", "true");
  try {
    const space = encodeURIComponent(state.space);
    const response = await fetch(`/api/serato-rollback?space=${space}`);
    if (mine !== token) return;
    const payload = await readJSON<SeratoRollbackReport>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null || typeof payload.error === "string") {
      fail(serverMessage(payload, t("rollback.unreachable")));
      return;
    }
    last = keepSavedSnapshot(payload);
    paint(last);
    el("rollback-report").focus();
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("rollback.unreachable"));
  } finally {
    if (mine === token) el("rollback-panel").setAttribute("aria-busy", "false");
  }
}

/**
 * Show a load failure in the status line.
 *
 * @param error Failure from loadRollback.
 * @returns {void}
 */
export function showRollbackFailure(error: unknown): void {
  fail(failureOf(error).message || t("rollback.unreachable"));
}

/**
 * Paint the last report again in the active language.
 *
 * @returns {void}
 */
export function repaintRollback(): void {
  if (last) paint(last);
}

async function snapshotThenArchive(): Promise<void> {
  if (busy) return;
  if (last?.serato_running) {
    el("rollback-status").textContent = t("rollback.quitFirst");
    return;
  }
  if (!(await openConfirm({
    title: t("rollback.snapshot"),
    message: t("rollback.confirm"),
    confirmLabel: t("rollback.snapshot"),
  }))) {
    el("rollback-status").textContent = "";
    return;
  }
  busy = true;
  el("rollback-snapshot").disabled = true;
  el("rollback-status").textContent = t("rollback.busy");
  try {
    const saved = await postJSON<SeratoRollbackReport>("/api/serato-rollback", {
      action: "snapshot",
      confirm: true,
      space: state.space,
    });
    last = saved;
    paint(saved);
  } catch (error) {
    fail(failureOf(error).message || t("rollback.unreachable"));
  } finally {
    busy = false;
    paintLock();
  }
}

function keepSavedSnapshot(payload: SeratoRollbackReport): SeratoRollbackReport {
  if (last?.written && last.complete && last.snapshot_id) {
    const kept: SeratoRollbackReport = {
      ...payload,
      preview: false,
      written: true,
      complete: true,
      snapshot_id: last.snapshot_id,
    };
    const archive = last.archive_url ?? payload.archive_url;
    if (archive) kept.archive_url = archive;
    return kept;
  }
  return payload;
}

function paint(report: SeratoRollbackReport): void {
  const reportEl = el("rollback-report");
  reportEl.replaceChildren();
  const promise = document.createElement("p");
  promise.textContent = t("rollback.promise");
  reportEl.append(promise);
  const warn = document.createElement("p");
  warn.textContent = t("rollback.flexibleWarn");
  reportEl.append(warn);
  const hardware = document.createElement("p");
  hardware.textContent = t("rollback.hardware");
  reportEl.append(hardware);
  const never = document.createElement("p");
  never.textContent = t("rollback.neverUninstall");
  reportEl.append(never);
  if (report.serato_running) {
    const quit = document.createElement("p");
    quit.textContent = t("rollback.quitFirst");
    reportEl.append(quit);
  }
  const count = report.flexible_only_count ?? 0;
  const listed = document.createElement("p");
  listed.textContent = count
    ? t("rollback.flexibleCount", { count })
    : t("rollback.flexibleNone");
  reportEl.append(listed);
  const rows = report.flexible_only ?? [];
  if (rows.length) {
    const list = document.createElement("ul");
    for (const row of rows) {
      const item = document.createElement("li");
      const title = row.title || "";
      const artist = row.artist || "";
      item.textContent = artist ? `${title} — ${artist}` : title;
      list.append(item);
    }
    reportEl.append(list);
  }
  const archive = el("rollback-archive");
  const ready = Boolean(report.written && report.complete);
  archive.hidden = !ready;
  if (ready && report.archive_url) archive.href = report.archive_url;
  paintLock();
  if (report.serato_running) {
    el("rollback-status").textContent = t("rollback.quitFirst");
  } else if (report.written && report.snapshot_id) {
    el("rollback-status").textContent = t("rollback.saved");
  } else {
    el("rollback-status").textContent = t("rollback.ready");
  }
}

function paintLock(): void {
  const blocked = Boolean(last?.serato_running) || busy;
  el("rollback-snapshot").disabled = blocked;
}

function fail(message: string): void {
  el("rollback-status").textContent = message;
  setNotice(message, "error");
}
