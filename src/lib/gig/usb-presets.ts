/**
 * Named USB stick presets on Gig Ready (#549).
 *
 * GET /api/usb-presets lists saved packs, crates, and connected drives.
 * Save and delete write only the sidecar beside settings. Preview is
 * read-only. Apply asks before clearing playlists already on the stick.
 * Clearing stays off unless the DJ checks the box and confirms. Decline
 * leaves those playlists. An archive drive is refused. Writes stay inside
 * _Serato_, PIONEER, and the chosen music folder.
 */

import { failureOf, postJSON, readJSON, seratoFrom } from "../api";
import { bridge } from "../bridge";
import { el } from "../dom";
import { hasKey, serverMessage, t } from "../i18n";
import { state } from "../state";
import { openConfirm } from "../ui/shared-dialog";
import { setNotice } from "../ui/notice-store";
import { neverExportLines, type NeverExportReport } from "../never-export";
import { loadStickLayout } from "./stick-layout";

interface PresetRow {
  id: string;
  name: string;
  crates?: { id: number; name?: string }[];
  layout?: { music_folder?: string; serato?: boolean; rekordbox?: boolean };
  player_settings?: { quantize?: boolean; tempo_range?: string; hot_cue_colors?: boolean };
}

interface CrateRow {
  id: number;
  name: string;
  tracks?: number;
}

interface DriveRow {
  key: string;
  name: string;
  root: string;
  role: string;
}

interface UnfinishedRow {
  stick: string;
  snapshot_id: string;
  preset_id?: string;
}

interface Listing {
  presets: PresetRow[];
  crates: CrateRow[];
  connected: DriveRow[];
  unfinished?: UnfinishedRow[];
}

interface Plan {
  preview?: boolean;
  written?: boolean;
  fingerprint?: string;
  existing_playlists?: { name: string; rel: string }[];
  kept_playlists?: string[];
  updated_count?: number;
  added_count?: number;
  notes?: string[];
  snapshot_id?: string;
  writes?: { kind?: string; rel?: string }[];
  kept_tracks?: { rel?: string; title?: string; reason?: string }[];
  skipped_tracks?: { title?: string; reason?: string }[];
  error?: string;
  code?: string;
  never_export?: NeverExportReport;
}

let token = 0;
let listing: Listing | null = null;
let busy = false;
let lastSnapshot = "";

/**
 * Attach preset controls on Ready.
 *
 * @returns {void}
 */
export function wireUsbPresets(): void {
  const panel = el("usb-preset-panel");
  if (panel.dataset.usbWired === "true") return;
  panel.dataset.usbWired = "true";
  el("usb-preset-save").addEventListener("click", () => {
    void savePreset();
  });
  el("usb-preset-delete").addEventListener("click", () => {
    void deletePreset();
  });
  el("usb-preset-preview").addEventListener("click", () => {
    void previewPreset();
  });
  el("usb-preset-apply").addEventListener("click", () => {
    void applyPreset();
  });
  el("usb-preset-undo").addEventListener("click", () => {
    void undoPreset();
  });
  el("usb-preset-resume").addEventListener("click", () => {
    void resumePreset();
  });
  el("usb-preset-select").addEventListener("change", () => {
    fillFromSaved();
  });
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountUsbPresets(): void {
  token += 1;
  listing = null;
  busy = false;
  lastSnapshot = "";
}

/**
 * Load saved presets and crates. Nothing is written.
 *
 * @returns {Promise<void>}
 */
export async function loadUsbPresets(): Promise<void> {
  const mine = ++token;
  el("usb-preset-panel").setAttribute("aria-busy", "true");
  try {
    const space = encodeURIComponent(state.space || "Serato Library");
    const response = await fetch(`/api/usb-presets?space=${space}`);
    if (mine !== token) return;
    const payload = await readJSON<Listing & { error?: string; code?: string }>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null) {
      fail(serverMessage(payload, t("usbPreset.unreachable")));
      return;
    }
    listing = {
      presets: Array.isArray(payload.presets) ? payload.presets : [],
      crates: Array.isArray(payload.crates) ? payload.crates : [],
      connected: Array.isArray(payload.connected) ? payload.connected : [],
      unfinished: Array.isArray(payload.unfinished) ? payload.unfinished : [],
    };
    paint();
  } catch {
    if (mine !== token) return;
    fail(t("usbPreset.unreachable"));
  } finally {
    if (mine !== token) return;
    el("usb-preset-panel").setAttribute("aria-busy", "false");
    paintLocks();
  }
}

/**
 * Repaint labels after a language change.
 *
 * @returns {void}
 */
export function repaintUsbPresets(): void {
  paint();
  paintLocks();
}

/**
 * Disable stick writes while Serato holds the library.
 *
 * @returns {void}
 */
export function paintUsbPresetLocks(): void {
  paintLocks();
}

function paintLocks(): void {
  const locked = !state.writable || busy;
  el("usb-preset-preview").disabled = busy;
  el("usb-preset-apply").disabled = locked;
  el("usb-preset-undo").disabled = locked;
  el("usb-preset-resume").disabled = locked;
  el("usb-preset-save").disabled = busy;
  el("usb-preset-delete").disabled = busy;
}

function fail(message: string): void {
  el("usb-preset-status").textContent = message;
  setNotice(message, "error");
}

function paint(): void {
  const presets = listing?.presets ?? [];
  const select = el("usb-preset-select");
  const keep = select.value;
  select.replaceChildren();
  const blank = document.createElement("option");
  blank.value = "";
  blank.textContent = t("usbPreset.none");
  select.append(blank);
  for (const row of presets) {
    const option = document.createElement("option");
    option.value = row.id;
    option.textContent = row.name;
    select.append(option);
  }
  if (keep && [...select.options].some((option) => option.value === keep)) select.value = keep;
  const sticks = (listing?.connected ?? []).filter((row) => row.role === "gig" || row.role === "backup");
  const stick = el("usb-preset-stick");
  const keepStick = stick.value;
  stick.replaceChildren();
  for (const row of sticks) {
    const option = document.createElement("option");
    option.value = row.root || row.key;
    option.textContent = row.name || row.key;
    stick.append(option);
  }
  if (keepStick && [...stick.options].some((option) => option.value === keepStick)) stick.value = keepStick;
  paintCrates();
  if (!el("usb-preset-music").value) el("usb-preset-music").value = "Music";
  if (!sticks.length) el("usb-preset-status").textContent = t("usbPreset.noStick");
}

function paintCrates(): void {
  const host = el("usb-preset-crates");
  const chosen = new Set(selectedCrateIds());
  host.replaceChildren();
  for (const crate of listing?.crates ?? []) {
    const option = document.createElement("option");
    option.value = String(crate.id);
    option.textContent = crate.name;
    option.selected = chosen.has(crate.id);
    host.append(option);
  }
}

function selectedCrateIds(): number[] {
  return [...el("usb-preset-crates").selectedOptions]
    .map((node) => Number(node.value))
    .filter((id) => Number.isInteger(id) && id > 0);
}

function fillFromSaved(): void {
  const id = el("usb-preset-select").value;
  const row = listing?.presets.find((item) => item.id === id);
  if (!row) return;
  el("usb-preset-name").value = row.name;
  el("usb-preset-music").value = row.layout?.music_folder || "Music";
  el("usb-preset-serato").checked = row.layout?.serato !== false;
  el("usb-preset-rekordbox").checked = row.layout?.rekordbox === true;
  el("usb-preset-quantize").checked = row.player_settings?.quantize === true;
  el("usb-preset-tempo").value = row.player_settings?.tempo_range || "";
  el("usb-preset-hotcues").checked = row.player_settings?.hot_cue_colors === true;
  const ids = new Set((row.crates ?? []).map((crate) => crate.id));
  for (const option of el("usb-preset-crates").options) {
    option.selected = ids.has(Number(option.value));
  }
}

function draft(): Record<string, unknown> {
  return {
    id: el("usb-preset-select").value || undefined,
    name: el("usb-preset-name").value,
    space: state.space || "Serato Library",
    crates: selectedCrateIds(),
    layout: {
      music_folder: el("usb-preset-music").value || "Music",
      serato: el("usb-preset-serato").checked,
      rekordbox: el("usb-preset-rekordbox").checked,
    },
    player_settings: {
      quantize: el("usb-preset-quantize").checked,
      tempo_range: el("usb-preset-tempo").value,
      hot_cue_colors: el("usb-preset-hotcues").checked,
    },
  };
}

async function savePreset(): Promise<void> {
  busy = true;
  paintLocks();
  try {
    await postJSON("/api/usb-presets", { action: "save", ...draft() });
    el("usb-preset-status").textContent = t("usbPreset.savedOk");
    await loadUsbPresets();
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

async function deletePreset(): Promise<void> {
  const id = el("usb-preset-select").value;
  if (!id) {
    fail(t("usbPreset.needPreset"));
    return;
  }
  busy = true;
  paintLocks();
  try {
    await postJSON("/api/usb-presets", { action: "delete", id });
    el("usb-preset-status").textContent = t("usbPreset.deleted");
    await loadUsbPresets();
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

function chosen(): { stick: string; id: string } | null {
  const stick = el("usb-preset-stick").value;
  const id = el("usb-preset-select").value;
  if (!stick) {
    fail(t("usbPreset.noStick"));
    return null;
  }
  if (!id) {
    fail(t("usbPreset.needPreset"));
    return null;
  }
  return { stick, id };
}

function noteText(code: string): string {
  const key = `usbPreset.note.${code}`;
  return hasKey(key) ? t(key) : code;
}

function paintPlan(plan: Plan): void {
  const report = el("usb-preset-report");
  report.replaceChildren();
  const lines = [
    t("usbPreset.identity", {
      updated: plan.updated_count ?? 0,
      added: plan.added_count ?? 0,
    }),
    ...(plan.existing_playlists ?? []).map((row) => t("usbPreset.existing", { name: row.name })),
    ...(plan.notes ?? []).map((code) => noteText(code)),
    ...(plan.writes ?? []).map((row) => row.rel || ""),
    t("usbPreset.keptTracks", { count: plan.kept_tracks?.length ?? 0 }),
    ...(plan.kept_tracks ?? []).map((row) => t("usbPreset.keptTrack", { title: row.title || row.rel || "" })),
    t("usbPreset.skippedTracks", { count: plan.skipped_tracks?.length ?? 0 }),
    ...(plan.skipped_tracks ?? []).map((row) => t("usbPreset.skippedTrack", { title: row.title || "" })),
    ...neverExportLines(plan.never_export),
  ].filter(Boolean);
  for (const line of lines) {
    const item = document.createElement("p");
    item.textContent = line;
    report.append(item);
  }
  report.focus();
}

async function previewPreset(): Promise<void> {
  const pair = chosen();
  if (!pair) return;
  busy = true;
  paintLocks();
  try {
    const wantsClear = el("usb-preset-clear").checked;
    const skipNever = el("usb-preset-never-export-skip").checked;
    const plan = await postJSON<Plan>("/api/usb-presets", {
      action: "preview",
      stick: pair.stick,
      id: pair.id,
      clear_playlists: wantsClear,
      confirm_clear: wantsClear,
      never_export: !skipNever,
    });
    paintPlan(plan);
    el("usb-preset-status").textContent = t("usbPreset.previewed");
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

async function applyPreset(): Promise<void> {
  if (!state.writable) return;
  const pair = chosen();
  if (!pair) return;
  busy = true;
  paintLocks();
  try {
    const wantsClear = el("usb-preset-clear").checked;
    const skipNever = el("usb-preset-never-export-skip").checked;
    let plan = await postJSON<Plan>("/api/usb-presets", {
      action: "preview",
      stick: pair.stick,
      id: pair.id,
      clear_playlists: false,
      confirm_clear: false,
      never_export: !skipNever,
    });
    paintPlan(plan);
    const existing = plan.existing_playlists ?? [];
    let confirmClear = false;
    if (existing.length && wantsClear) {
      confirmClear = await openConfirm({
        title: t("usbPreset.clearTitle"),
        message: t("usbPreset.clearAsk", { count: existing.length }),
        confirmLabel: t("usbPreset.clearConfirm"),
        cancelLabel: t("usbPreset.clearKeep"),
      });
    }
    if (confirmClear) {
      plan = await postJSON<Plan>("/api/usb-presets", {
        action: "preview",
        stick: pair.stick,
        id: pair.id,
        clear_playlists: true,
        confirm_clear: true,
        never_export: !skipNever,
      });
      paintPlan(plan);
    }
    if (!(await openConfirm({
      title: t("usbPreset.apply"),
      message: t("usbPreset.applyConfirm"),
      confirmLabel: t("usbPreset.apply"),
    }))) {
      el("usb-preset-status").textContent = t("usbPreset.kept");
      return;
    }
    const written = await postJSON<Plan>("/api/usb-presets", {
      action: "apply",
      confirm: true,
      stick: pair.stick,
      id: pair.id,
      fingerprint: plan.fingerprint,
      clear_playlists: confirmClear,
      confirm_clear: confirmClear,
      never_export: !skipNever,
    });
    lastSnapshot = written.snapshot_id || "";
    el("usb-preset-status").textContent = written.written ? t("usbPreset.applied") : t("usbPreset.empty");
    paintPlan(written);
    if (written.written) await loadStickLayout().catch(() => undefined);
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

async function resumePreset(): Promise<void> {
  if (!state.writable) return;
  const stick = el("usb-preset-stick").value;
  const row = (listing?.unfinished ?? []).find((item) => item.stick === stick);
  if (!stick || !row?.snapshot_id) {
    fail(t("usbPreset.resumeNone"));
    return;
  }
  if (!(await openConfirm({
    title: t("usbPreset.resume"),
    message: t("usbPreset.resumeConfirm", { stick }),
    confirmLabel: t("usbPreset.resume"),
  }))) {
    return;
  }
  busy = true;
  paintLocks();
  try {
    const written = await postJSON<Plan>("/api/usb-presets", {
      action: "resume",
      confirm: true,
      stick,
      snapshot_id: row.snapshot_id,
    });
    lastSnapshot = written.snapshot_id || row.snapshot_id;
    el("usb-preset-status").textContent = written.written ? t("usbPreset.resumed") : t("usbPreset.empty");
    paintPlan(written);
    await loadUsbPresets();
  } catch (error) {
    handle(error);
  } finally {
    busy = false;
    paintLocks();
  }
}

async function undoPreset(): Promise<void> {
  if (!state.writable) return;
  const stick = el("usb-preset-stick").value;
  const unfinished = (listing?.unfinished ?? []).find((item) => item.stick === stick);
  const snapshot = lastSnapshot || unfinished?.snapshot_id || "";
  if (!stick || !snapshot) {
    fail(t("usbPreset.undoNone"));
    return;
  }
  if (!(await openConfirm({
    title: t("usbPreset.undo"),
    message: t("usbPreset.undoConfirm"),
    confirmLabel: t("usbPreset.undo"),
  }))) {
    return;
  }
  busy = true;
  paintLocks();
  try {
    await postJSON("/api/usb-presets", {
      action: "undo",
      confirm: true,
      stick,
      snapshot_id: snapshot,
    });
    lastSnapshot = "";
    el("usb-preset-status").textContent = t("usbPreset.undone");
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
    el("usb-preset-status").textContent = failed.message;
    return;
  }
  fail(failed.message);
}
