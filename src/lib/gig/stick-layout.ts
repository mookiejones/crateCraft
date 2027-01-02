/**
 * Rebuild tonight's stick on a blank USB from the last good layout (#203).
 *
 * GET /api/stick-layout lists saved layouts and connected drives. Preview
 * is read-only and names source tracks that are missing locally. Apply
 * writes through the USB preset export path after confirm. Undo puts the
 * stick back when it still matches. The original stick is not needed.
 */

import { failureOf, postJSON, readJSON, seratoFrom } from "../api";
import { bridge } from "../bridge";
import { el } from "../dom";
import { hasKey, serverMessage, t } from "../i18n";
import { state } from "../state";
import { openConfirm } from "../ui/shared-dialog";
import { setNotice } from "../ui/notice-store";

interface LayoutRow {
  id: string;
  saved_at?: number;
  preset_name?: string;
  track_count?: number;
  filesystem?: string;
  stick?: string;
}

interface DriveRow {
  key: string;
  name: string;
  root: string;
  role: string;
}

interface Listing {
  layouts: LayoutRow[];
  connected: DriveRow[];
}

interface MissingRow {
  id?: string;
  title?: string;
  crate?: string;
}

interface Plan {
  preview?: boolean;
  written?: boolean;
  fingerprint?: string;
  writes?: { kind?: string; rel?: string }[];
  missing?: MissingRow[];
  missing_count?: number;
  notes?: string[];
  snapshot_id?: string;
  filesystem?: string;
  saved_filesystem?: string;
  blank?: boolean;
  error?: string;
  code?: string;
}

let token = 0;
let listing: Listing | null = null;
let busy = false;
let lastSnapshot = "";

/**
 * Attach rebuild controls on Ready.
 *
 * @returns {void}
 */
export function wireStickLayout(): void {
  const panel = el("stick-layout-panel");
  if (panel.dataset.layoutWired === "true") return;
  panel.dataset.layoutWired = "true";
  el("stick-layout-preview").addEventListener("click", () => {
    void previewLayout();
  });
  el("stick-layout-apply").addEventListener("click", () => {
    void applyLayout();
  });
  el("stick-layout-undo").addEventListener("click", () => {
    void undoLayout();
  });
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountStickLayout(): void {
  token += 1;
  listing = null;
  busy = false;
  lastSnapshot = "";
}

/**
 * Load saved layouts. Nothing is written.
 *
 * @returns {Promise<void>}
 */
export async function loadStickLayout(): Promise<void> {
  const mine = ++token;
  el("stick-layout-panel").setAttribute("aria-busy", "true");
  try {
    const response = await fetch("/api/stick-layout");
    if (mine !== token) return;
    const payload = await readJSON<Listing & { error?: string; code?: string }>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null) {
      fail(serverMessage(payload, t("stickLayout.unreachable")));
      return;
    }
    listing = {
      layouts: Array.isArray(payload.layouts) ? payload.layouts : [],
      connected: Array.isArray(payload.connected) ? payload.connected : [],
    };
    paint();
  } catch {
    if (mine !== token) return;
    fail(t("stickLayout.unreachable"));
  } finally {
    if (mine !== token) return;
    el("stick-layout-panel").setAttribute("aria-busy", "false");
    paintLocks();
  }
}

/**
 * Repaint labels after a language change.
 *
 * @returns {void}
 */
export function repaintStickLayout(): void {
  paint();
  paintLocks();
}

/**
 * Disable stick writes while Serato holds the library.
 *
 * @returns {void}
 */
export function paintStickLayoutLocks(): void {
  paintLocks();
}

function paintLocks(): void {
  const locked = !state.writable || busy;
  el("stick-layout-preview").disabled = busy;
  el("stick-layout-apply").disabled = locked;
  el("stick-layout-undo").disabled = locked;
}

function fail(message: string): void {
  el("stick-layout-status").textContent = message;
  setNotice(message, "error");
}

function paint(): void {
  const layouts = listing?.layouts ?? [];
  const select = el("stick-layout-select");
  const keep = select.value;
  select.replaceChildren();
  const blank = document.createElement("option");
  blank.value = "";
  blank.textContent = t("stickLayout.none");
  select.append(blank);
  for (const row of layouts) {
    const option = document.createElement("option");
    option.value = row.id;
    option.textContent = layoutLabel(row);
    select.append(option);
  }
  if (keep && [...select.options].some((option) => option.value === keep)) select.value = keep;
  const sticks = (listing?.connected ?? []).filter((row) => row.role === "gig" || row.role === "backup");
  const stick = el("stick-layout-stick");
  const keepStick = stick.value;
  stick.replaceChildren();
  for (const row of sticks) {
    const option = document.createElement("option");
    option.value = row.root || row.key;
    option.textContent = row.name || row.key;
    stick.append(option);
  }
  if (keepStick && [...stick.options].some((option) => option.value === keepStick)) stick.value = keepStick;
  if (!layouts.length) el("stick-layout-status").textContent = t("stickLayout.noLayout");
  else if (!sticks.length) el("stick-layout-status").textContent = t("stickLayout.noStick");
}

function layoutLabel(row: LayoutRow): string {
  const name = row.preset_name || row.id;
  const count = row.track_count ?? 0;
  const fs = row.filesystem || t("stickLayout.fsUnknown");
  return t("stickLayout.option", { name, count, fs });
}

function chosen(): { stick: string; id: string } | null {
  const stick = el("stick-layout-stick").value;
  const id = el("stick-layout-select").value;
  if (!stick) {
    fail(t("stickLayout.noStick"));
    return null;
  }
  if (!id) {
    fail(t("stickLayout.needLayout"));
    return null;
  }
  return { stick, id };
}

function noteText(code: string): string {
  const key = `stickLayout.note.${code}`;
  if (hasKey(key)) return t(key);
  const presetKey = `usbPreset.note.${code}`;
  return hasKey(presetKey) ? t(presetKey) : code;
}

function paintPlan(plan: Plan): void {
  const report = el("stick-layout-report");
  report.replaceChildren();
  const lines = [
    t(plan.written ? "stickLayout.written" : "stickLayout.writes", {
      count: plan.writes?.length ?? 0,
    }),
    t("stickLayout.filesystem", {
      saved: plan.saved_filesystem || t("stickLayout.fsUnknown"),
      target: plan.filesystem || t("stickLayout.fsUnknown"),
    }),
    ...(plan.missing ?? []).map((row) =>
      t("stickLayout.missing", { title: row.title || row.id || "", crate: row.crate || "" }),
    ),
    ...(plan.notes ?? []).map((code) => noteText(code)),
    ...(plan.writes ?? []).map((row) => row.rel || ""),
  ].filter(Boolean);
  for (const line of lines) {
    const item = document.createElement("p");
    item.textContent = line;
    report.append(item);
  }
  report.focus();
}

async function previewLayout(): Promise<void> {
  const pair = chosen();
  if (!pair) return;
  busy = true;
  paintLocks();
  try {
    const plan = await postJSON<Plan>("/api/stick-layout", {
      action: "preview",
      stick: pair.stick,
      id: pair.id,
    });
    paintPlan(plan);
    el("stick-layout-status").textContent = t("stickLayout.previewed");
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

async function applyLayout(): Promise<void> {
  if (!state.writable) return;
  const pair = chosen();
  if (!pair) return;
  busy = true;
  paintLocks();
  try {
    const plan = await postJSON<Plan>("/api/stick-layout", {
      action: "preview",
      stick: pair.stick,
      id: pair.id,
    });
    paintPlan(plan);
    if (!(await openConfirm({
      title: t("stickLayout.apply"),
      message: t("stickLayout.applyConfirm"),
      confirmLabel: t("stickLayout.apply"),
    }))) {
      el("stick-layout-status").textContent = t("stickLayout.kept");
      return;
    }
    const written = await postJSON<Plan>("/api/stick-layout", {
      action: "apply",
      confirm: true,
      stick: pair.stick,
      id: pair.id,
      fingerprint: plan.fingerprint,
    });
    lastSnapshot = written.snapshot_id || "";
    el("stick-layout-status").textContent = written.written ? t("stickLayout.applied") : t("stickLayout.empty");
    paintPlan(written);
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

async function undoLayout(): Promise<void> {
  if (!state.writable) return;
  const stick = el("stick-layout-stick").value;
  if (!stick || !lastSnapshot) {
    fail(t("stickLayout.undoNone"));
    return;
  }
  if (!(await openConfirm({
    title: t("stickLayout.undo"),
    message: t("stickLayout.undoConfirm"),
    confirmLabel: t("stickLayout.undo"),
  }))) {
    return;
  }
  busy = true;
  paintLocks();
  try {
    await postJSON("/api/stick-layout", {
      action: "undo",
      confirm: true,
      stick,
      snapshot_id: lastSnapshot,
    });
    lastSnapshot = "";
    el("stick-layout-status").textContent = t("stickLayout.undone");
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

function handle(error: unknown): void {
  const failed = failureOf(error);
  if (failed.status === 409 && seratoFrom(error)) {
    bridge.lockDown(error);
    el("stick-layout-status").textContent = failed.message;
    return;
  }
  fail(failed.message);
}
