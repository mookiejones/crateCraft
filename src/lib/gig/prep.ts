/**
 * Drive roles and Prep for gig.
 *
 * GET /api/drive-roles lists saved roles and connected drives. Remember
 * writes only the sidecar beside settings. Sync and Prep for gig POST
 * the same route. The server reads the destination role, so the page
 * cannot claim one. An archive is never written. Sync and Prep stay
 * off while Serato is open. Remember stays on.
 */

import { failureOf, postJSON, readJSON } from "../api";
import { bridge } from "../bridge";
import { el } from "../dom";
import { serverMessage, t } from "../i18n";
import { state } from "../state";
import { setNotice } from "../ui/notice-store";

export interface DriveRow {
  key: string;
  name: string;
  root: string;
  role: string;
}

export interface RoleRow {
  key: string;
  role: string;
  name: string;
}

export interface DriveRolesListing {
  roles: RoleRow[];
  connected: DriveRow[];
}

interface PrepResult {
  ok?: boolean;
  step?: string;
  detail?: string;
  copied?: number;
  skipped?: number;
}

let token = 0;
let listing: DriveRolesListing | null = null;
let busy = false;

function asListing(value: unknown): DriveRolesListing {
  const record = value && typeof value === "object" ? value as Partial<DriveRolesListing> : {};
  return {
    roles: Array.isArray(record.roles) ? record.roles : [],
    connected: Array.isArray(record.connected) ? record.connected : [],
  };
}

/**
 * Attach Remember, Sync, and Prep for gig.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wirePrep(): void {
  const panel = el("prep-panel");
  if (panel.dataset.prepWired === "true") return;
  panel.dataset.prepWired = "true";
  el("prep-remember").addEventListener("click", () => {
    void rememberRole();
  });
  el("prep-sync").addEventListener("click", () => {
    void runSync();
  });
  el("prep-go").addEventListener("click", () => {
    void runPrep();
  });
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountPrep(): void {
  token += 1;
  listing = null;
  busy = false;
}

/**
 * Load saved roles and connected drives. Nothing is written.
 *
 * @returns {Promise<void>}
 */
export async function loadPrep(): Promise<void> {
  const mine = ++token;
  el("prep-panel").setAttribute("aria-busy", "true");
  try {
    const response = await fetch("/api/drive-roles");
    if (mine !== token) return;
    const payload = await readJSON<DriveRolesListing & {
      error?: string;
      code?: string;
      params?: Readonly<Record<string, string | number>>;
    }>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null) {
      fail(serverMessage(payload, t("prep.unreachable")));
      return;
    }
    listing = asListing(payload);
    paintDrives();
    el("prep-status").textContent = listing.connected.length ? "" : t("prep.empty");
  } catch {
    if (mine !== token) return;
    fail(t("prep.unreachable"));
  } finally {
    if (mine !== token) return;
    el("prep-panel").setAttribute("aria-busy", "false");
    paintLocks();
  }
}

/**
 * Show a load failure in the status line.
 *
 * @param error Failure from loadPrep.
 * @returns {void}
 */
export function showPrepFailure(error: unknown): void {
  fail(failureOf(error).message || t("prep.unreachable"));
  paintLocks();
}

/**
 * Paint drive names again in the active language.
 *
 * Role option labels come from data-i18n. This only refreshes the lock
 * state and the empty line.
 *
 * @returns {void}
 */
export function repaintPrep(): void {
  paintDrives();
  paintLocks();
}

/**
 * Disable Sync and Prep while Serato holds the library.
 *
 * Remember stays enabled. renderShell calls this on every status poll.
 *
 * @returns {void}
 */
export function paintPrepLocks(): void {
  paintLocks();
}

function paintLocks(): void {
  const locked = !state.writable || busy;
  el("prep-sync").disabled = locked;
  el("prep-go").disabled = locked;
  el("prep-remember").disabled = busy;
}

function fail(message: string): void {
  el("prep-status").textContent = message;
  setNotice(message, "error");
}

function paintDrives(): void {
  const connected = listing?.connected ?? [];
  fillSelect(el("prep-drive"), connected, el("prep-drive").value);
  fillSelect(el("prep-source"), connected, el("prep-source").value);
  fillSelect(el("prep-dest"), connected, el("prep-dest").value);
  const drive = el("prep-drive").value;
  const saved = listing?.roles.find((row) => row.key === drive);
  const connectedRole = connected.find((row) => row.key === drive)?.role;
  const role = saved?.role && saved.role !== "unset" ? saved.role : connectedRole;
  if (role && role !== "unset") el("prep-role").value = role;
  const report = el("prep-report");
  report.replaceChildren();
  if (!connected.length) {
    const line = document.createElement("p");
    line.textContent = t("prep.empty");
    report.append(line);
  }
}

function fillSelect(select: HTMLSelectElement, rows: DriveRow[], keep: string): void {
  select.replaceChildren();
  for (const row of rows) {
    const option = document.createElement("option");
    option.value = row.root || row.key;
    option.textContent = row.name || row.key;
    select.append(option);
  }
  if (keep && [...select.options].some((option) => option.value === keep)) {
    select.value = keep;
  }
}

function pair(): { source: string; dest: string } | null {
  const source = el("prep-source").value;
  const dest = el("prep-dest").value;
  if (!source || !dest) {
    fail(t("prep.need"));
    return null;
  }
  return { source, dest };
}

async function rememberRole(): Promise<void> {
  const root = el("prep-drive").value;
  if (!root) {
    fail(t("prep.empty"));
    return;
  }
  busy = true;
  paintLocks();
  try {
    await postJSON("/api/drive-roles", {
      action: "set",
      root,
      role: el("prep-role").value,
      name: listing?.connected.find((row) => (row.root || row.key) === root)?.name ?? "",
    });
    el("prep-status").textContent = t("prep.remembered");
    await loadPrep();
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

async function runSync(): Promise<void> {
  if (!state.writable) return;
  const chosen = pair();
  if (!chosen) return;
  busy = true;
  paintLocks();
  try {
    const result = await postJSON<PrepResult>("/api/drive-roles", {
      action: "sync",
      source: chosen.source,
      dest: chosen.dest,
    });
    el("prep-status").textContent = t("prep.synced", {
      copied: result.copied ?? 0,
      skipped: result.skipped ?? 0,
    });
    el("prep-report").focus();
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

async function runPrep(): Promise<void> {
  if (!state.writable) return;
  const chosen = pair();
  if (!chosen) return;
  busy = true;
  paintLocks();
  el("prep-status").textContent = t("prep.running");
  try {
    const result = await postJSON<PrepResult>("/api/drive-roles", {
      action: "prep",
      source: chosen.source,
      dest: chosen.dest,
    });
    const detail = result.detail || (result.ok ? t("prep.ejected") : t("prep.stopped"));
    el("prep-status").textContent = detail;
    if (!result.ok) setNotice(detail, "error");
    el("prep-report").focus();
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

function handle(error: unknown): void {
  const failed = failureOf(error);
  if (failed.status === 409) {
    bridge.lockDown(error);
    el("prep-status").textContent = failed.message;
    return;
  }
  fail(failed.message);
}
