/**
 * Gig checklist.
 *
 * GET /api/gig-checklist reads saved stick, health, and prep results.
 * A box ticks only when that result passed. Confirm the decks and pack
 * a spare stick are the manual steps. POST saves those ticks and notes
 * beside settings. The library and the sticks are not written.
 */

import type { GigChecklistItem, GigChecklistReport } from "../api-types";
import { failureOf, postJSON, readJSON } from "../api";
import { el } from "../dom";
import { formatDate, serverMessage, t, type MessageKey } from "../i18n";
import { setNotice } from "../ui/notice-store";

type StepId = NonNullable<GigChecklistItem["id"]>;
type StepStatus = NonNullable<GigChecklistItem["status"]>;

const ROWS: readonly {
  id: StepId;
  box: "checklist-backup" | "checklist-export" | "checklist-read-back" | "checklist-match" | "checklist-prep" | "checklist-decks" | "checklist-spare";
  state: "checklist-backup-state" | "checklist-export-state" | "checklist-read-back-state" | "checklist-match-state" | "checklist-prep-state" | "checklist-decks-state" | "checklist-spare-state";
  detail: "checklist-backup-detail" | "checklist-export-detail" | "checklist-read-back-detail" | "checklist-match-detail" | "checklist-prep-detail" | "checklist-decks-detail" | "checklist-spare-detail";
  note: "checklist-backup-note" | "checklist-export-note" | "checklist-read-back-note" | "checklist-match-note" | "checklist-prep-note" | "checklist-decks-note" | "checklist-spare-note";
  title: MessageKey;
}[] = [
  { id: "backup", box: "checklist-backup", state: "checklist-backup-state", detail: "checklist-backup-detail", note: "checklist-backup-note", title: "checklist.backup.title" },
  { id: "export", box: "checklist-export", state: "checklist-export-state", detail: "checklist-export-detail", note: "checklist-export-note", title: "checklist.export.title" },
  { id: "read_back", box: "checklist-read-back", state: "checklist-read-back-state", detail: "checklist-read-back-detail", note: "checklist-read-back-note", title: "checklist.readBack.title" },
  { id: "second", box: "checklist-match", state: "checklist-match-state", detail: "checklist-match-detail", note: "checklist-match-note", title: "checklist.second.title" },
  { id: "prep", box: "checklist-prep", state: "checklist-prep-state", detail: "checklist-prep-detail", note: "checklist-prep-note", title: "checklist.prep.title" },
  { id: "decks", box: "checklist-decks", state: "checklist-decks-state", detail: "checklist-decks-detail", note: "checklist-decks-note", title: "checklist.decks.title" },
  { id: "spare", box: "checklist-spare", state: "checklist-spare-state", detail: "checklist-spare-detail", note: "checklist-spare-note", title: "checklist.spare.title" },
];

const STATUS_KEYS: Record<StepStatus, MessageKey> = {
  done: "checklist.status.done",
  open: "checklist.status.open",
  attention: "checklist.status.attention",
};

const COVERAGE_KEYS: Record<string, MessageKey> = {
  export_pdb: "checklist.coverage.export_pdb",
  onelibrary: "checklist.coverage.onelibrary",
  serato: "checklist.coverage.serato",
};

let token = 0;
let last: GigChecklistReport | null = null;
let openView: (mode: string) => void = () => undefined;

/**
 * Attach Refresh, the stick fields, and the manual ticks.
 *
 * Called once at startup. A later call is a no-op. `openView` jumps to
 * the check that can fill the next open step.
 *
 * @param jump Opens a rail view.
 * @returns {void}
 */
export function wireChecklist(jump: (mode: string) => void): void {
  openView = jump;
  const panel = el("checklist-panel");
  if (panel.dataset.checklistWired === "true") return;
  panel.dataset.checklistWired = "true";
  el("checklist-refresh").addEventListener("click", () => {
    void loadChecklist();
  });
  el("checklist-next").addEventListener("click", () => {
    followNext();
  });
  for (const id of ["checklist-stick", "checklist-second"] as const) {
    el(id).addEventListener("change", () => {
      void loadChecklist();
    });
  }
  for (const row of ROWS) {
    const box = el(row.box);
    const blockAuto = (event: Event): void => {
      const item = find(row.id);
      if (item?.kind !== "auto") return;
      event.preventDefault();
      box.checked = item.status === "done";
    };
    box.addEventListener("mousedown", blockAuto);
    box.addEventListener("keydown", (event) => {
      if (event.key === " " || event.key === "Enter") blockAuto(event);
    });
    box.addEventListener("click", blockAuto);
    box.addEventListener("change", () => {
      const item = find(row.id);
      if (!item || item.kind !== "manual") {
        box.checked = item?.status === "done";
        return;
      }
      void saveTick(row.id, box.checked);
    });
    el(row.note).addEventListener("change", () => {
      void saveNote(row.id, el(row.note).value);
    });
  }
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountChecklist(): void {
  token += 1;
  last = null;
}

/**
 * Read the saved checks for the paths in the fields.
 *
 * @returns {Promise<void>}
 */
export async function loadChecklist(): Promise<void> {
  const mine = ++token;
  const stick = el("checklist-stick").value.trim();
  const second = el("checklist-second").value.trim();
  el("checklist-panel").setAttribute("aria-busy", "true");
  const params = new URLSearchParams();
  if (stick) params.set("stick", stick);
  if (second) params.set("second", second);
  const query = params.toString();
  try {
    const response = await fetch(query ? `/api/gig-checklist?${query}` : "/api/gig-checklist");
    if (mine !== token) return;
    const payload = await readJSON<GigChecklistReport>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null || typeof payload.error === "string" || !payload.phases) {
      fail(serverMessage(payload, t("checklist.unreachable")));
      return;
    }
    last = payload;
    paint(payload);
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("checklist.unreachable"));
  } finally {
    if (mine === token) el("checklist-panel").setAttribute("aria-busy", "false");
  }
}

/**
 * Paint the last list again after a language change.
 *
 * @returns {void}
 */
export function repaintChecklist(): void {
  if (last) paint(last);
}

/**
 * Show a load failure.
 *
 * @param error Rejection from the load.
 * @returns {void}
 */
export function showChecklistFailure(error: unknown): void {
  fail(failureOf(error).message || t("checklist.unreachable"));
}

function followNext(): void {
  const next = last?.next;
  if (!next?.id) return;
  if (next.view) {
    openView(next.view);
    return;
  }
  const row = ROWS.find((item) => item.id === next.id);
  if (row) el(row.box).focus();
}

async function saveTick(id: StepId, done: boolean): Promise<void> {
  await postBody({ action: "tick", id, done });
}

async function saveNote(id: StepId, note: string): Promise<void> {
  await postBody({ action: "note", id, note });
}

async function postBody(body: { action: "tick" | "note"; id: string; done?: boolean; note?: string }): Promise<void> {
  const mine = ++token;
  el("checklist-panel").setAttribute("aria-busy", "true");
  try {
    const payload = await postJSON<GigChecklistReport>("/api/gig-checklist", {
      ...body,
      stick: el("checklist-stick").value.trim(),
      second: el("checklist-second").value.trim(),
    });
    if (mine !== token) return;
    if (!payload.phases) {
      fail(serverMessage(payload, t("checklist.unreachable")));
      return;
    }
    last = payload;
    paint(payload);
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("checklist.unreachable"));
    if (last) paint(last);
  } finally {
    if (mine === token) el("checklist-panel").setAttribute("aria-busy", "false");
  }
}

function paint(body: GigChecklistReport): void {
  const ready = el("checklist-ready");
  ready.textContent = t("checklist.ready", {
    done: body.ready ?? 0,
    total: body.total ?? 0,
    percent: body.percent ?? 0,
  });
  el("checklist-status").textContent = "";
  const items = new Map<string, GigChecklistItem>();
  for (const phase of body.phases ?? []) {
    for (const item of phase.items ?? []) {
      if (item.id) items.set(item.id, item);
    }
  }
  for (const row of ROWS) {
    const item = items.get(row.id);
    const box = el(row.box);
    box.checked = item?.status === "done";
    box.disabled = item?.kind !== "manual";
    box.setAttribute("aria-disabled", item?.kind === "auto" ? "true" : "false");
    el(row.state).textContent = t(STATUS_KEYS[item?.status ?? "open"]);
    el(row.detail).textContent = detail(item);
    const note = el(row.note);
    if (document.activeElement !== note) note.value = item?.note ?? "";
  }
  const next = el("checklist-next");
  const target = body.next;
  if (!target?.id) {
    next.textContent = t("checklist.allDone");
    return;
  }
  const row = ROWS.find((item) => item.id === target.id);
  next.textContent = t("checklist.next", { step: row ? t(row.title) : target.id });
}

function detail(item: GigChecklistItem | undefined): string {
  if (!item) return t("checklist.detail.open");
  const date = when(item.checked_at);
  const missed = (item.coverage ?? [])
    .filter((row) => row.state !== "checked" && row.id && COVERAGE_KEYS[row.id])
    .map((row) => t("checklist.detail.unchecked", { name: t(COVERAGE_KEYS[row.id ?? ""]!) }))
    .join(" ");
  let line = t("checklist.detail.open");
  if (item.id === "backup" && item.status === "done") {
    line = t("checklist.detail.backup", { dest: item.dest_name ?? "", date });
  } else if (item.id === "export" && item.reason === "current") {
    line = t("checklist.detail.export", { date });
  } else if (item.id === "export" && item.reason === "missing") {
    line = t("checklist.detail.exportMissing", { date, count: item.missing_count ?? 0 });
  } else if (item.id === "read_back" && item.reason === "matched") {
    line = t("checklist.detail.readBack", { date });
  } else if (item.id === "read_back" && item.reason === "failed") {
    line = t("checklist.detail.readBackFailed", { date });
  } else if (item.id === "read_back" && item.reason === "no_sample") {
    line = t("checklist.detail.noSample", { date });
  } else if (item.id === "read_back" && item.reason === "unavailable") {
    line = t("checklist.detail.unavailable");
  } else if (item.id === "second" && item.reason === "match") {
    line = t("checklist.detail.second");
  } else if (item.id === "second" && item.reason === "differ") {
    line = t("checklist.detail.secondDiffer");
  } else if (item.id === "second" && item.reason === "same") {
    line = t("checklist.detail.same");
  } else if (item.id === "prep" && item.reason === "ejected") {
    line = t("checklist.detail.prep", { date });
  } else if (item.id === "prep" && item.reason === "stopped") {
    line = t("checklist.detail.prepStopped");
  } else if (item.kind === "manual") {
    line = "";
  }
  return missed ? `${line} ${missed}`.trim() : line;
}

function when(value: string | null | undefined): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return formatDate(date, { weekday: "long", month: "short", day: "numeric" });
}

function find(id: string): GigChecklistItem | undefined {
  for (const phase of last?.phases ?? []) {
    const item = phase.items?.find((row) => row.id === id);
    if (item) return item;
  }
  return undefined;
}

function fail(message: string): void {
  el("checklist-status").textContent = message;
  setNotice(message, "error");
}
