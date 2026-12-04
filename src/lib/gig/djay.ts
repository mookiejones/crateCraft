/**
 * djay view (#559).
 *
 * GET /api/djay-view lists what djay Pro's External Apps view will leave
 * out of this Serato library. The rules come from djay Pro 6.0.1. The
 * request reads a copy of the database and, when a crate is chosen, that
 * crate's audio tags. Nothing is written. A newer request drops a late
 * reply.
 *
 * Page text is in the locale catalogs under djay.*.
 */

import type { DjayCueRow, DjayCrateRow, DjayTrackRow, DjayViewReport } from "../api-types";
import { failureOf, readJSON } from "../api";
import { el } from "../dom";
import { serverMessage, t, type MessageKey } from "../i18n";
import { state } from "../state";
import { setNotice } from "../ui/notice-store";

/** djay reads crates only from this space. */
export const DJAY_SPACE = "Serato Library";

const CRATE_REASONS: Record<string, MessageKey> = {
  video_space: "djay.reason.video_space",
  all_tracks_hidden: "djay.reason.all_tracks_hidden",
};

const TRACK_REASONS: Record<string, MessageKey> = {
  no_portable_id: "djay.reason.no_portable_id",
};

let token = 0;
let last: DjayViewReport | null = null;

/**
 * Crate id to send, or null for the whole library.
 *
 * djay reads only the Serato Library space, so a crate from another space
 * is not sent.
 *
 * @returns The selected crate id, or null.
 */
export function djayCrate(): number | null {
  if (state.space !== DJAY_SPACE) return null;
  return state.activeCrate === "all" ? null : state.activeCrate;
}

/**
 * Scope line: the selected crate name, or Whole space.
 *
 * @returns Label in the active language.
 */
export function djayScopeLabel(): string {
  const crate = djayCrate();
  if (crate === null) return t("gig.wholeSpace");
  const row = state.crates.find((item) => item.id === crate);
  return row?.name || t("gig.wholeSpace");
}

/**
 * Text for one crate row.
 *
 * @param row Crate from the report.
 * @returns Name, then the reason in the active language.
 */
export function crateLine(row: DjayCrateRow): string {
  const key = CRATE_REASONS[row.reason];
  return `${row.name} — ${key ? t(key) : row.reason}`;
}

/**
 * Text for one hidden track.
 *
 * @param row Track from the report.
 * @returns Title and artist, then the reason.
 */
export function trackLine(row: DjayTrackRow): string {
  const key = TRACK_REASONS[row.reason];
  const name = [row.name, row.artist].filter(Boolean).join(" — ") || row.file;
  return `${name}: ${key ? t(key) : row.reason}`;
}

/**
 * Text for one cue row.
 *
 * @param row Cue row from the report.
 * @returns Title, then why djay may not show those cues.
 */
export function cueLine(row: DjayCueRow): string {
  const name = [row.name, row.artist].filter(Boolean).join(" — ") || row.file;
  if (row.reason === "format_unconfirmed") {
    return `${name}: ${t("djay.reason.format_unconfirmed", { count: row.cues ?? 0 })}`;
  }
  if (row.reason === "track_hidden") return `${name}: ${t("djay.reason.track_hidden")}`;
  return `${name}: ${row.reason}`;
}

/**
 * Attach Check again.
 *
 * Called once at startup. A later call is a no-op.
 *
 * @returns {void}
 */
export function wireDjay(): void {
  const panel = el("djay-panel");
  if (panel.dataset.djayWired === "true") return;
  panel.dataset.djayWired = "true";
  el("djay-run").addEventListener("click", () => {
    void loadDjay();
  });
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountDjay(): void {
  token += 1;
  last = null;
}

/**
 * Ask the server what djay will leave out, then paint it.
 *
 * @returns {Promise<void>}
 */
export async function loadDjay(): Promise<void> {
  const mine = ++token;
  const crate = djayCrate();
  el("djay-scope").textContent = djayScopeLabel();
  el("djay-panel").setAttribute("aria-busy", "true");
  el("djay-run").disabled = true;
  el("djay-status").textContent = t("djay.checking");
  try {
    const query = crate === null ? "all" : String(crate);
    const response = await fetch(`/api/djay-view?crate=${encodeURIComponent(query)}`);
    if (mine !== token) return;
    const payload = await readJSON<DjayViewReport>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null || typeof payload.error === "string") {
      fail(serverMessage(payload, t("djay.unreachable")));
      return;
    }
    last = payload;
    paint(payload);
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("djay.unreachable"));
  } finally {
    if (mine === token) {
      el("djay-panel").setAttribute("aria-busy", "false");
      el("djay-run").disabled = false;
    }
  }
}

/**
 * Show a load failure in the status line.
 *
 * @param error Failure from loadDjay.
 * @returns {void}
 */
export function showDjayFailure(error: unknown): void {
  fail(failureOf(error).message || t("djay.unreachable"));
}

/**
 * Paint the last report again in the active language.
 *
 * @returns {void}
 */
export function repaintDjay(): void {
  el("djay-scope").textContent = djayScopeLabel();
  if (last) paint(last);
}

function section(heading: string, lines: string[]): HTMLElement[] {
  const title = document.createElement("h3");
  title.textContent = heading;
  const list = document.createElement("ul");
  for (const line of lines) {
    const item = document.createElement("li");
    item.textContent = line;
    list.append(item);
  }
  return [title, list];
}

function note(text: string): HTMLParagraphElement {
  const item = document.createElement("p");
  item.className = "gig-note";
  item.textContent = text;
  return item;
}

function paint(report: DjayViewReport): void {
  const host = el("djay-report");
  host.replaceChildren();
  if (!report.found) {
    el("djay-status").textContent = t("djay.noSpace");
    return;
  }
  const clear = report.crates.length === 0 && report.hidden_tracks === 0;
  el("djay-status").textContent = clear
    ? t("djay.allClear", { crates: report.crate_count, tracks: report.track_count })
    : t("djay.summary", { crates: report.crate_count, tracks: report.track_count });
  if (report.membership_query === "column_missing") {
    host.append(note(t("djay.membershipMissing")));
  }
  if (report.crates.length) {
    host.append(...section(t("djay.cratesHeading"), report.crates.map(crateLine)));
  }
  if (report.tracks.length) {
    const lines = report.tracks.map(trackLine);
    const more = report.hidden_tracks - report.tracks.length;
    if (more > 0) lines.push(t("djay.more", { count: more }));
    host.append(...section(t("djay.tracksHeading"), lines));
  }
  const cues = report.cues;
  if (cues === null) {
    host.append(note(t("djay.cuesNeedCrate")));
  } else {
    const lines = cues.tracks.map(cueLine);
    const heading = t("djay.cuesHeading", { checked: cues.checked, unread: cues.unread });
    if (lines.length) host.append(...section(heading, lines));
    else host.append(note(`${heading} ${t("djay.cuesClear")}`));
  }
  host.append(note(t("djay.reads")));
  host.append(note(t("djay.notRead")));
  host.append(note(t("djay.probe", { version: report.djay_version })));
}

function fail(message: string): void {
  el("djay-status").textContent = message;
  setNotice(message, "error");
}
