/**
 * USB playlist drift check.
 *
 * GET /api/usb-playlist-drift compares Device Library playlists with
 * OneLibrary playlists on a stick. The stick is only read. An empty path
 * does not ask the server. The suggested fix is rekordbox 7.3, not a merge.
 */

import type { UsbPlaylistDriftReport } from "../api-types";
import { failureOf, readJSON } from "../api";
import { el } from "../dom";
import { serverMessage, t, type MessageKey } from "../i18n";
import { setNotice } from "../ui/notice-store";

const KIND_KEYS: Record<string, MessageKey> = {
  only_device: "usbdrift.onlyDevice",
  only_onelibrary: "usbdrift.onlyOnelibrary",
  tracks_differ: "usbdrift.tracksDiffer",
  missing_library: "usbdrift.missingLibrary",
  unreadable: "usbdrift.unreadable",
};

let token = 0;
let last: UsbPlaylistDriftReport | null = null;

/**
 * Attach Compare playlists.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireUsbDrift(): void {
  const panel = el("usbdrift-panel");
  if (panel.dataset.usbdriftWired === "true") return;
  panel.dataset.usbdriftWired = "true";
  el("usbdrift-run").addEventListener("click", () => {
    void loadUsbDrift();
  });
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountUsbDrift(): void {
  token += 1;
  last = null;
}

/**
 * Compare the path in the field, or ask for one when it is empty.
 *
 * @returns {Promise<void>}
 */
export async function loadUsbDrift(): Promise<void> {
  const drive = el("usbdrift-drive").value.trim();
  if (!drive) {
    last = null;
    el("usbdrift-status").textContent = t("usbdrift.need");
    el("usbdrift-report").replaceChildren();
    return;
  }
  const mine = ++token;
  el("usbdrift-panel").setAttribute("aria-busy", "true");
  try {
    const url = `/api/usb-playlist-drift?drive=${encodeURIComponent(drive)}`;
    const response = await fetch(url);
    if (mine !== token) return;
    const payload = await readJSON<UsbPlaylistDriftReport>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null || typeof payload.error === "string") {
      fail(serverMessage(payload, t("usbdrift.unreachable")));
      return;
    }
    last = payload;
    paint(payload);
    el("usbdrift-report").focus();
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("usbdrift.unreachable"));
  } finally {
    if (mine === token) el("usbdrift-panel").setAttribute("aria-busy", "false");
  }
}

/**
 * Show a load failure in the status line.
 *
 * @param error Failure from loadUsbDrift.
 * @returns {void}
 */
export function showUsbDriftFailure(error: unknown): void {
  fail(failureOf(error).message || t("usbdrift.unreachable"));
}

/**
 * Paint the last report again in the active language.
 *
 * @returns {void}
 */
export function repaintUsbDrift(): void {
  if (last) {
    paint(last);
    return;
  }
  if (!el("usbdrift-drive").value.trim()) {
    el("usbdrift-status").textContent = t("usbdrift.need");
  }
}

function paint(report: UsbPlaylistDriftReport): void {
  const findings = report.findings ?? [];
  el("usbdrift-status").textContent = report.in_sync
    ? t("usbdrift.none")
    : t("usbdrift.drift", { count: findings.length });
  const reportEl = el("usbdrift-report");
  reportEl.replaceChildren();
  const fix = document.createElement("p");
  fix.textContent = t("usbdrift.fix");
  reportEl.append(fix);
  const hunch = document.createElement("p");
  hunch.textContent = t("usbdrift.hunch");
  reportEl.append(hunch);
  const coverage = document.createElement("p");
  coverage.textContent = t("usbdrift.coverage", {
    device: statusWord(report.device_library),
    library: statusWord(report.onelibrary),
  });
  reportEl.append(coverage);
  const players = (report.onelibrary_players ?? []).filter((name) => name.trim());
  if (players.length) {
    const warning = document.createElement("p");
    warning.textContent = t("usbdrift.players", { players: players.join(", ") });
    reportEl.append(warning);
    const convert = document.createElement("p");
    convert.textContent = t("usbdrift.convert");
    reportEl.append(convert);
    if (report.onelibrary_players_verified !== true) {
      const unverified = document.createElement("p");
      unverified.textContent = t("usbdrift.playersUnverified");
      reportEl.append(unverified);
    }
  }
  if (!findings.length) return;
  const list = document.createElement("ul");
  for (const row of findings) {
    const item = document.createElement("li");
    const kindKey = KIND_KEYS[row.kind || ""];
    const kind = kindKey ? t(kindKey) : (row.kind || "");
    const name = row.name || row.library || "";
    item.textContent = name ? `${name} — ${kind}` : kind;
    list.append(item);
  }
  reportEl.append(list);
}

function statusWord(value: string | undefined): string {
  if (value === "checked") return t("usbdrift.checked");
  if (value === "missing") return t("usbdrift.missing");
  return t("usbdrift.unreadable");
}

function fail(message: string): void {
  el("usbdrift-status").textContent = message;
  setNotice(message, "error");
}
