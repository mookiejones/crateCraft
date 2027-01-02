/**
 * Dialogs for Rekordbox export, duplicate merge, crate replace, relink, and sharing.
 *
 * Importing this module does not open a dialog and does not fetch.
 * wireDialogs attaches the listeners. app.ts calls it once at startup.
 * Confirm still posts only after the person confirms.
 */

import { createElement } from "react";
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { failureOf, getRelink, postJSON, readJSONOr } from "../api";
import { RekordboxSmartRules } from "../../components/RekordboxSmartRules";
import {
  frozenParam,
  nextFrozenChoice,
  readSmartCrates,
  type SmartCrateRow,
} from "./rekordbox-smart";
import { isQueuedWrite } from "../crates/queue-notice";
import type { LibraryStatusNotice, OpenOptions } from "../../wizard-view";
import type {
  CratesReplacePreview,
  FilesPayload,
  LogsPayload,
  MergeCrate,
  MergeCueCopy,
  MergePreview,
  RekordboxCarryRow,
  RekordboxOnelibraryWarning,
  RelinkCandidate,
  RelinkMatch,
  RelinkPlan,
  SettingsPayload,
  Track,
  UsbPlaylistDriftReport,
} from "../api-types";
import { bridge } from "../bridge";
import { bindCrateActions } from "../crates/crate-store";
import { el } from "../dom";
import { scoreQuery } from "../fuzzy";
import { applyLayout } from "./layout";
import { mountSharedDialogs } from "./shared-dialog-mount";
import { state } from "../state";
import { inputEl, selectEl, setTooltip } from "./tooltip";
import { keepCopy, openReplaceCopy, tips } from "./tooltip-strings";
import { openFilesDialog, startRenameFromTags } from "../files/files";
import { mountFilesIslands } from "../files/files-mount";
import {
  applyStatus,
  crateNamesFor,
  loadDuplicates,
  loadLibrary,
  lockDown,
  playlistCrate,
  selectTrack,
  selectedDuplicateGroup,
  setNotice,
} from "./views";
import { serverMessage, t, type MessageKey } from "../i18n";
import type { SessionFlush } from "../api-types";
import { confirmFreshCrates } from "../session-flush";
import { mergeStemsLines } from "../files/stems-view";
import { knownSampleSentence, restoreSampleRun, sampleHold, sampleSentence } from "../sample-run";
import {
  applyAppearance,
  applyCopies,
  applyAcoustid,
  applyGigLock,
  applyProtected,
  applyLanguage,
  applyPrivacy,
  applyShortcuts,
  bindRerunSetup,
  closeSettings,
  openSettings,
  saveColorway,
  saveGigLock,
  saveIconFollow,
  saveLanguage,
  saveSharing,
  settingsIslandMounted,
  telemetryNoteText,
} from "./settings";

export {
  applyAppearance,
  applyCopies,
  applyAcoustid,
  applyGigLock,
  applyLanguage,
  applyPrivacy,
  saveColorway,
  saveGigLock,
  saveIconFollow,
  saveLanguage,
};

let rekordboxXml = "";
/** Token that records the confirmed download for the next re-export (#529). */
let rekordboxRecordToken = "";
/** Filename for the confirmed download. The full export stays rekordbox.xml. */
let rekordboxFilename = "rekordbox.xml";
/** Full-export preview, kept so Download still saves rekordbox.xml after a changes-only preview. */
let rekordboxFullXml = "";
let rekordboxFullToken = "";
/** Changes-only preview. The first click shows the report; the second click downloads. */
let rekordboxChangesXml = "";
let rekordboxChangesToken = "";
let rekordboxChangesShown = false;
/** Null omits `frozen`, which freezes every smart crate in the export. */
let frozenChoice: ReadonlySet<number> | null = null;
let smartRows: SmartCrateRow[] = [];
let smartRoot: Root | null = null;
let mergePreview: MergePreview | null = null;
let mergeToken = 0;
let mergeLoading = false;
let mergeSampleOverwrite = false;
let replaceFromId: number | null = null;
let replaceToId: number | null = null;
let replacePreview: CratesReplacePreview | null = null;
let replaceToken = 0;
let replaceLoading = false;
let consentSettled = false;
let privacySync = false;
let relinkPlan: RelinkPlan | null = null;
let relinkLoading = false;
const relinkChosen = new Map<number, string>();
const relinkChecked = new Set<number>();

/**
 * Build the Rekordbox export URL for the current space and crate.
 *
 * The report form asks for the loss report as JSON. The file form is the
 * XML download, which starts only after the dialog is confirmed.
 * Hot loops sends ``hot_loops=1`` while the box is checked and
 * ``hot_loops=0`` while it is clear. The box starts clear.
 * Leave third-party cues out sends ``omit_third_party=1`` while checked
 * and ``omit_third_party=0`` while clear. The box starts clear.
 * ``frozen`` is omitted until a freeze box changes. Omitted freezes every
 * smart crate. ``frozen=none`` freezes none.
 * wireDialogs loads the saved dialog options before the person exports.
 * Off Crates the crate is ``all``, but the Rekordbox button does not fetch.
 *
 * @param {boolean} report True asks for the loss report instead of the file.
 * @returns {string} The request path and query.
 */
export function rekordboxExportUrl(report: boolean, changes = false) {
  const crate = playlistCrate() ?? "all";
  const memory = el("rekordbox-memory").checked ? "1" : "0";
  const hotLoops = el("rekordbox-hot-loops").checked ? "1" : "0";
  const omitThirdParty = el("rekordbox-omit-third-party").checked ? "1" : "0";
  const neverExport = el("rekordbox-never-export-skip").checked ? "0" : "1";
  const key = el("rekordbox-key").value;
  const frozen = frozenParam(frozenChoice);
  const previousPath = el("rekordbox-previous").value.trim();
  const previous = previousPath ? `&previous=${encodeURIComponent(previousPath)}` : "";
  const only = changes ? "&changes=1" : "";
  const base = `/api/export.rekordbox.xml?space=${encodeURIComponent(state.space)}&crate=${encodeURIComponent(crate)}&memory=${memory}&hot_loops=${hotLoops}&omit_third_party=${omitThirdParty}&never_export=${neverExport}&key=${encodeURIComponent(key)}${frozen}${previous}${only}`;
  return report ? `${base}&report=1` : base;
}

/**
 * Drop the smart-crate island and the freeze choice.
 *
 * The next export starts with every smart crate frozen. Call this before
 * a test replaces the page.
 *
 * @returns {void}
 */
export function unmountRekordboxSmart(): void {
  smartRoot?.unmount();
  smartRoot = null;
  frozenChoice = null;
  smartRows = [];
}

/**
 * Paint the smart-crate classes into the export dialog.
 *
 * The host is the adopted dialog markup. An empty list clears it.
 * Does not fetch.
 *
 * @returns {void}
 */
function paintRekordboxSmart(): void {
  const host = document.getElementById("rekordbox-smart");
  if (!(host instanceof HTMLElement)) return;
  smartRoot ??= createRoot(host);
  const rows = smartRows;
  flushSync(() => {
    smartRoot?.render(createElement(RekordboxSmartRules, {
      crates: rows,
      onFreeze: (id: number, frozen: boolean) => {
        frozenChoice = nextFrozenChoice(frozenChoice, smartRows, id, frozen);
        smartRows = smartRows.map((row) => (row.id === id ? { ...row, frozen } : row));
        paintRekordboxSmart();
        requestRekordboxReport();
      },
    }));
  });
}

/** Bumps when the Rekordbox options change, so a late settings response is ignored. */
let rekordboxToken = 0;
/** Bumps when a new report fetch starts, so a late report is ignored. */
let rekordboxReportToken = 0;

/**
 * Apply saved Rekordbox options to the three dialog controls.
 *
 * Only boolean cues and a known key notation are copied. A missing
 * section leaves the controls as they are. Does not fetch.
 *
 * @param {object} payload Settings object from the server.
 * @returns {void}
 */
export function applyRekordboxExport(payload: SettingsPayload): void {
  const section = payload.rekordbox;
  if (section == null) return;
  if (typeof section.hot_loops === "boolean") {
    el("rekordbox-hot-loops").checked = section.hot_loops;
  }
  if (typeof section.memory_cues === "boolean") {
    el("rekordbox-memory").checked = section.memory_cues;
  }
  if (typeof section.omit_third_party_cues === "boolean") {
    el("rekordbox-omit-third-party").checked = section.omit_third_party_cues;
  }
  if (
    section.key_notation === "asis"
    || section.key_notation === "camelot"
    || section.key_notation === "classical"
  ) {
    el("rekordbox-key").value = section.key_notation;
  }
}

/**
 * POST the Rekordbox dialog options.
 *
 * The body is the three controls as they are now. A failed request leaves
 * those controls in place, and the export reads them directly.
 *
 * @returns {Promise<void>}
 */
export async function saveRekordboxExport(): Promise<void> {
  const key = el("rekordbox-key").value;
  const notation = key === "camelot" || key === "classical" ? key : "asis";
  const token = ++rekordboxToken;
  try {
    const payload = await postJSON<SettingsPayload>("/api/settings", {
      rekordbox: {
        hot_loops: el("rekordbox-hot-loops").checked,
        memory_cues: el("rekordbox-memory").checked,
        omit_third_party_cues: el("rekordbox-omit-third-party").checked,
        key_notation: notation,
      },
    });
    if (token === rekordboxToken) applyRekordboxExport(payload);
  } catch {
    // The boxes stay as set. The export still uses them.
  }
}

/**
 * Fill the export dialog list with playlist counts, then each loss-report line.
 *
 * Text is set with textContent. The counts line is always first.
 *
 * @param lines Sentences from the export.
 * @param updated Playlists whose name and folder path already exist.
 * @param added Playlists this export adds.
 * @returns Nothing.
 */
const CARRY_ITEM: Record<string, MessageKey> = {
  crates: "rekordbox.carry.crates",
  hot_cues: "rekordbox.carry.hotCues",
  memory_cues: "rekordbox.carry.memoryCues",
  loops: "rekordbox.carry.loops",
  beatgrid: "rekordbox.carry.beatgrid",
  key: "rekordbox.carry.key",
  color: "rekordbox.carry.color",
  cue_colors: "rekordbox.carry.cueColors",
  cue_names: "rekordbox.carry.cueNames",
  wav_key: "rekordbox.carry.wavKey",
  flips: "rekordbox.carry.flips",
  stems: "rekordbox.carry.stems",
  analysis: "rekordbox.carry.analysis",
  smart_rules: "rekordbox.carry.smartRules",
  streaming: "rekordbox.carry.streaming",
  cloud: "rekordbox.carry.cloud",
  usb: "rekordbox.carry.usb",
};

const CARRY_NOTE: Record<string, MessageKey> = {
  crates: "rekordbox.carryNote.crates",
  hot_cues: "rekordbox.carryNote.hotCues",
  memory_cues: "rekordbox.carryNote.memoryCues",
  loops: "rekordbox.carryNote.loops",
  beatgrid: "rekordbox.carryNote.beatgrid",
  key: "rekordbox.carryNote.key",
  color: "rekordbox.carryNote.color",
  cue_colors: "rekordbox.carryNote.cueColors",
  cue_names: "rekordbox.carryNote.cueNames",
  wav_key: "rekordbox.carryNote.wavKey",
  flips: "rekordbox.carryNote.flips",
  stems: "rekordbox.carryNote.stems",
  analysis: "rekordbox.carryNote.analysis",
  smart_rules: "rekordbox.carryNote.smartRules",
  streaming: "rekordbox.carryNote.streaming",
  cloud: "rekordbox.carryNote.cloud",
  usb: "rekordbox.carryNote.usb",
};

function carryStatus(value: string | undefined): string {
  if (value === "yes") return t("rekordbox.carry.yes");
  if (value === "partial") return t("rekordbox.carry.partial");
  return t("rekordbox.carry.no");
}

/**
 * Paint the carry-over table and the OneLibrary player warning.
 *
 * Missing rows leave the table empty. Player names come from the report.
 *
 * @param rows Carry-over rows from the export.
 * @param warning OneLibrary player warning from the export.
 * @returns Nothing.
 */
function fillRekordboxCarry(
  rows: RekordboxCarryRow[] | undefined,
  warning: RekordboxOnelibraryWarning | undefined,
): void {
  const table = el("rekordbox-carry");
  const body = table.tBodies[0] ?? table.createTBody();
  body.replaceChildren();
  for (const row of rows ?? []) {
    const id = row.id || "";
    const itemKey = CARRY_ITEM[id];
    const noteKey = CARRY_NOTE[id];
    if (!itemKey || !noteKey) continue;
    const tr = document.createElement("tr");
    const item = document.createElement("th");
    item.scope = "row";
    item.textContent = t(itemKey);
    const status = document.createElement("td");
    status.textContent = carryStatus(row.carries);
    const note = document.createElement("td");
    note.textContent = t(noteKey);
    tr.append(item, status, note);
    body.append(tr);
  }
  const players = (warning?.players ?? []).filter((name) => name.trim());
  const line = el("rekordbox-onelibrary");
  if (!players.length) {
    line.textContent = t("rekordbox.convertStep");
    return;
  }
  const verified = warning?.verified === true ? "" : ` ${t("rekordbox.playersUnverified")}`;
  line.textContent = `${t("rekordbox.onelibrary", { players: players.join(", ") })} ${t("rekordbox.convertStep")}${verified}`;
}

/**
 * Compare Device Library and OneLibrary playlists on the stick named
 * in the export dialog. An empty path does not ask the server.
 *
 * @returns {Promise<void>}
 */
async function compareRekordboxStick(): Promise<void> {
  const drive = el("rekordbox-drift-drive").value.trim();
  const reportEl = el("rekordbox-drift-report");
  reportEl.replaceChildren();
  if (!drive) {
    reportEl.textContent = t("usbdrift.need");
    return;
  }
  try {
    const response = await fetch(`/api/usb-playlist-drift?drive=${encodeURIComponent(drive)}`);
    const payload = await response.json() as UsbPlaylistDriftReport;
    if (!response.ok || typeof payload.error === "string") {
      reportEl.textContent = serverMessage(payload, t("usbdrift.unreachable"));
      return;
    }
    const findings = payload.findings ?? [];
    const status = document.createElement("p");
    status.textContent = payload.in_sync
      ? t("usbdrift.none")
      : t("usbdrift.drift", { count: findings.length });
    reportEl.append(status);
    for (const row of findings) {
      const item = document.createElement("p");
      const kind = row.kind === "only_device"
        ? t("usbdrift.onlyDevice")
        : row.kind === "only_onelibrary"
          ? t("usbdrift.onlyOnelibrary")
          : row.kind === "tracks_differ"
            ? t("usbdrift.tracksDiffer")
            : (row.kind || "");
      item.textContent = row.name ? `${row.name} — ${kind}` : kind;
      reportEl.append(item);
    }
    const fix = document.createElement("p");
    fix.textContent = t("usbdrift.fix");
    reportEl.append(fix);
  } catch (error) {
    reportEl.textContent = failureOf(error).message || t("usbdrift.unreachable");
  }
}

function fillRekordboxReport(
  lines: string[],
  updated = 0,
  added = 0,
): void {
  const list = el("rekordbox-report");
  list.replaceChildren();
  const identity = document.createElement("li");
  identity.textContent = t("rekordbox.identity", { updated, added });
  list.append(identity);
  for (const line of lines) {
    const item = document.createElement("li");
    item.textContent = line;
    list.append(item);
  }
}

/**
 * Read updated and added playlist counts from a Rekordbox report.
 *
 * @param body Report JSON from the export.
 * @returns Counts. Missing fields are zero.
 */
function rekordboxIdentity(body: { playlists_updated?: unknown; playlists_added?: unknown }): {
  updated: number;
  added: number;
} {
  const updated = typeof body.playlists_updated === "number" ? body.playlists_updated : 0;
  const added = typeof body.playlists_added === "number" ? body.playlists_added : 0;
  return { updated, added };
}

/**
 * Open the Rekordbox report, after the quit-first prompt when Serato is open.
 *
 * Continuing still fetches the report. Not now does not. A later call
 * ignores an earlier reply. Failure writes the dialog status while the
 * dialog is open, and the notice bar otherwise.
 *
 * @returns {void}
 */
function requestRekordboxReport(): void {
  if (!state.seratoRunning) {
    fetchRekordboxReport();
    return;
  }
  void confirmFreshCrates().then((gate) => {
    if (gate === "cancel") return;
    fetchRekordboxReport();
  });
}

/**
 * Record a confirmed download so the next export can keep rekordbox edits (#529).
 *
 * A failure only means the next export has nothing to compare; the file
 * already downloaded, so it is not reported as an error.
 *
 * @param token The preview's record token, or empty for an older server.
 */
function recordRekordboxExport(token: string): void {
  if (!token) return;
  postJSON("/api/rekordbox-record", { token }).catch(() => {
    // The download already happened. The next export just has no base.
  });
}

function fetchRekordboxReport(): void {
  const token = ++rekordboxReportToken;
  rekordboxXml = "";
  rekordboxFilename = "rekordbox.xml";
  rekordboxFullXml = "";
  rekordboxFullToken = "";
  rekordboxChangesXml = "";
  rekordboxChangesToken = "";
  rekordboxChangesShown = false;
  fetch(rekordboxExportUrl(true))
    .then((response) => response.json().then((body) => ({ ok: response.ok, body })))
    .then(({ ok, body }) => {
      if (token !== rekordboxReportToken) return;
      if (!ok || typeof body.xml !== "string" || !body.xml.startsWith("<?xml")) {
        const message = serverMessage(body, t("rekordbox.failed"));
        if (el("rekordbox-dialog").open) el("rekordbox-status").textContent = message;
        else setNotice(message, "error");
        return;
      }
      rekordboxXml = body.xml;
      rekordboxRecordToken = typeof body.record_token === "string" ? body.record_token : "";
      rekordboxFilename = typeof body.filename === "string" && body.filename ? body.filename : "rekordbox.xml";
      rekordboxFullXml = rekordboxXml;
      rekordboxFullToken = rekordboxRecordToken;
      const counts = rekordboxIdentity(body);
      fillRekordboxReport(body.report || [], counts.updated, counts.added);
      lastCarryRows = body.carry_over;
      lastOnelibrary = body.onelibrary;
      fillRekordboxCarry(lastCarryRows, lastOnelibrary);
      smartRows = readSmartCrates(body);
      paintRekordboxSmart();
      const flush = body.session_flush as SessionFlush | undefined;
      el("rekordbox-status").textContent = flush?.crates_pending_flush ? t("sessionFlush.mayMiss") : "";
      if (!el("rekordbox-dialog").open) el("rekordbox-dialog").showModal();
    })
    .catch((error) => {
      if (token !== rekordboxReportToken) return;
      const message = failureOf(error).message;
      if (el("rekordbox-dialog").open) el("rekordbox-status").textContent = message;
      else setNotice(message, "error");
    });
}

/**
 * Read the keep-copy radio the dialog currently has selected.
 *
 * Falls back to the track selected in the list. Does not fetch.
 *
 * @returns {number|null} Asset id, or null when no radio is checked.
 */
function selectedMergeKeepId() {
  const checked = el("merge-choices").querySelector<HTMLInputElement>("input:checked");
  if (checked) return Number(checked.value);
  return state.selectedId;
}

/**
 * Format one merge-preview value for the dialog.
 *
 * Empty values read as "empty". A date added includes the year and the
 * seconds, so two copies added in the same minute still look different.
 * Other values stay as the server sent them. Does not fetch.
 *
 * @param {string} field Column name.
 * @param {unknown} value Value from the plan.
 * @returns {string} Text for one side of a change.
 */
function previewFieldValue(field: string, value: string | number | null | undefined) {
  if (value == null || value === "") return "empty";
  if (field === "time_added") {
    const date = new Date(Number(value) * 1000);
    if (!Number.isNaN(date.getTime())) {
      return date.toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric",
        hour: "numeric",
        minute: "2-digit",
        second: "2-digit",
      });
    }
  }
  return String(value);
}

/**
 * Name the frames a merge will copy.
 *
 * @param {object} copy Plan from ``cue_copy``.
 * @returns {string} "cues", "beatgrid", or both.
 */
function mergeCopyWhat(copy: MergeCueCopy): string {
  if (copy.markers && copy.beatgrid) return t("merge.copyCuesWhatBoth");
  if (copy.markers) return t("merge.copyCuesWhatMarkers");
  return t("merge.copyCuesWhatGrid");
}

/**
 * Build the planned or finished cue-copy sentence.
 *
 * @param {object} copy Plan from ``cue_copy``.
 * @param {boolean} done True after the frames have been written.
 * @returns {string} Localized sentence. No path.
 */
function mergeCopyLine(copy: MergeCueCopy, done: boolean): string {
  return t(done ? "merge.copiedCues" : "merge.copyCues", {
    file: copy.file ?? "",
    what: mergeCopyWhat(copy),
  });
}

/**
 * Show one merge plan in the dialog.
 *
 * The list is built with text nodes. File paths from the server are not
 * part of this payload. Does not fetch.
 *
 * @param {object|null} preview Plan from POST /api/duplicates/merge, or null while it loads.
 * @returns {void}
 */
export function renderMergePreview(preview: MergePreview | null) {
  el("merge-preview").replaceChildren();
  if (!preview) {
    const pending = document.createElement("p");
    pending.textContent = t("merge.readingPreview");
    el("merge-preview").append(pending);
    return;
  }
  const list = document.createElement("ul");
  list.className = "merge-preview";
  const added = preview.crates_added || [];
  const item = (text: string) => {
    const line = document.createElement("li");
    line.textContent = text;
    list.append(line);
  };
  if (added.length) {
    const names = added.map((crate) => (
      crate.space && crate.space !== state.space ? `${crate.name} (${crate.space})` : crate.name
    ));
    item(t("merge.addToCrates", { crates: names.join(", ") }));
  } else if ((preview.crates_kept || []).length) {
    item(t("merge.alreadyInCrates"));
  } else {
    item(t("merge.noCrates"));
  }
  for (const space of preview.spaces_added || []) item(t("merge.addToSpace", { space }));
  if ((preview.fields || []).length) {
    for (const field of preview.fields || []) {
      const before = previewFieldValue(field.field || "", field.before);
      const after = previewFieldValue(field.field || "", field.after);
      item(t("merge.fieldChange", { label: field.label ?? "", before, after }));
    }
  } else {
    item(t("merge.noFields"));
  }
  if (preview.history_repointed) {
    const count = Number(preview.history_entries) || 0;
    item(count
      ? t("merge.repointHistory", { count })
      : t("merge.noHistory"));
  } else {
    item(t("merge.noHistoryId"));
  }
  const removed = (preview.removed || []).length;
  item(t("merge.removeCopies", { count: removed }));
  for (const file of preview.files || []) {
    if (file.reason_code === "other_dj") {
      const apps = (file.used_by ?? []).join(", ");
      item(`${file.file ?? ""}: ${t("merge.otherDjUsesFile", { apps })}`);
    } else if (file.reason) {
      item(`${file.file}: ${sampleSentence(file.reason)}`);
    }
  }
  for (const row of preview.left_alone || []) {
    const name = row.file || row.from || "";
    const reason = sampleSentence(row.reason);
    item(name ? `${name}: ${reason}` : reason);
  }
  if ((preview.remaining_count || 0) > 0) {
    item(t("files.sampleRemaining", { count: Number(preview.remaining_count) }));
  }
  if (preview.sample === true) {
    const summary = sampleSentence(preview.summary);
    if (summary) item(summary);
    item(t("files.sampleCancelNote"));
  }
  const copy = preview.cue_copy;
  if (copy && (copy.markers || copy.beatgrid) && copy.status !== "failed") {
    item(mergeCopyLine(copy, copy.status === "copied"));
  }
  for (const line of mergeStemsLines(preview)) item(line);
  el("merge-preview").append(list);
  if (preview.cue_warning) {
    const warning = document.createElement("p");
    warning.className = "merge-warning";
    warning.textContent = preview.cue_warning;
    el("merge-preview").append(warning);
  }
  const files = document.createElement("p");
  files.id = "merge-file-note";
  files.className = "dialog-note";
  el("merge-preview").append(files);
}

/**
 * Match the Trash checkbox and the confirm button to the current plan.
 *
 * The checkbox stays off, and stays disabled, unless a duplicate file can
 * be moved safely. Does not fetch.
 *
 * @returns {void}
 */
function syncTrashChoice() {
  const receipt = mergePreview?.sample === true;
  const sampleRequired = Boolean(mergePreview?.sample_required) && !receipt;
  const files = mergePreview?.files || [];
  const trashable = files.filter((file) => file.on_disk && !file.blocks_trash);
  const blocked = files.some((file) => file.blocks_trash);
  el("merge-trash").disabled = !mergePreview || mergeLoading || blocked || trashable.length === 0;
  if (el("merge-trash").disabled) el("merge-trash").checked = false;
  const danger = el("merge-trash").checked;
  const confirm = el("merge-confirm");
  confirm.hidden = receipt;
  confirm.classList.toggle("danger", danger && !receipt);
  if (mergeLoading) confirm.textContent = t("merge.merging");
  else if (sampleRequired) confirm.textContent = t("files.sampleRun");
  else confirm.textContent = danger ? t("merge.confirmTrash") : t("merge.title");
  const confirmTip = mergeLoading
    ? tips.merging
    : sampleRequired
      ? tips.mergeSampleRun
      : danger
        ? tips.mergeConfirmTrash
        : tips.mergeConfirm;
  setTooltip(confirm, confirmTip);
  confirm.disabled = mergeLoading || !mergePreview || mergePreview.writable === false || receipt;
  const accept = el("merge-sample-accept");
  const restore = el("merge-sample-restore");
  accept.hidden = !receipt;
  restore.hidden = !receipt;
  accept.disabled = mergeLoading || !receipt || mergePreview?.writable === false;
  restore.disabled = mergeLoading || !receipt;
  setTooltip(accept, tips.mergeSampleAccept);
  setTooltip(restore, tips.mergeSampleRestore);
  el("merge-title").textContent = receipt ? t("files.sampleTitle") : t("merge.title");
  const note = el("merge-file-note");
  if (!note) return;
  if (danger) note.textContent = t("merge.trashFiles", { files: trashable.map((file) => file.file).join(", ") });
  else note.textContent = t("merge.filesStay");
}

/**
 * Ask for a merge plan for the selected keep copy.
 *
 * POST /api/duplicates/merge with preview true. A slow reply is ignored
 * when a newer choice has already been made. The dialog shows the error
 * and leaves the library unchanged.
 *
 * @returns {Promise<void>}
 */
async function refreshMergePreview() {
  const keepId = selectedMergeKeepId();
  const token = ++mergeToken;
  mergeLoading = false;
  mergePreview = null;
  mergeSampleOverwrite = false;
  el("merge-status").textContent = "";
  renderMergePreview(null);
  syncTrashChoice();
  el("merge-confirm").disabled = true;
  try {
    const preview = await postJSON("/api/duplicates/merge", {
      space: state.space,
      keep_id: keepId,
      preview: true,
    });
    if (token !== mergeToken) return;
    mergePreview = preview;
    renderMergePreview(preview);
    if (preview.writable === false) {
      el("merge-status").textContent = t("merge.quitSerato");
    }
    syncTrashChoice();
  } catch (error) {
    if (token !== mergeToken) return;
    mergePreview = null;
    el("merge-preview").replaceChildren();
    const failed = document.createElement("p");
    failed.textContent = t("merge.previewFailed");
    el("merge-preview").append(failed);
    el("merge-status").textContent = failureOf(error).message;
    syncTrashChoice();
  }
}

/**
 * Build the keep-copy radios for the selected duplicate group.
 *
 * The selected track starts checked. Changing the radio loads a new plan.
 * Does not write the library.
 *
 * @returns {void}
 */
function renderMergeChoices() {
  const group = selectedDuplicateGroup();
  el("merge-choices").replaceChildren();
  if (!group) return;
  for (const id of group.ids || []) {
    const track = state.byId.get(id) || { id, file: "", play_count: null, missing: false };
    const label = document.createElement("label");
    label.className = "merge-choice";
    label.htmlFor = `merge-keep-${id}`;
    const input = inputEl(keepCopy(track.file || `Track ${id}`));
    input.type = "radio";
    input.name = "merge-keep";
    input.id = `merge-keep-${id}`;
    input.value = String(id);
    input.checked = id === state.selectedId;
    input.addEventListener("change", () => {
      if (input.checked) refreshMergePreview().catch((error) => setNotice(failureOf(error).message, "error"));
    });
    const text = document.createElement("span");
    const name = document.createElement("span");
    name.textContent = track.file || t("track.numbered", { id: String(id) });
    const meta = document.createElement("span");
    meta.className = "merge-meta";
    const parts = [];
    if (track.play_count != null) parts.push(t("merge.plays", { count: Number(track.play_count) }));
    const crates = crateNamesFor(id);
    if (crates.length) parts.push(crates.join(", "));
    if (track.offline) parts.push(t("track.offlineBadge"));
    else if (track.missing) parts.push(t("track.missingBadge"));
    meta.textContent = parts.join(" · ");
    text.append(name, meta);
    label.append(input, text);
    el("merge-choices").append(label);
  }
}

/**
 * Open the merge dialog for the selected duplicate group.
 *
 * The Trash option starts off. The plan is loaded before Merge can be
 * pressed. Cancel closes the dialog without a request that writes.
 *
 * @returns {Promise<void>}
 */
async function openMergeDialog() {
  if (!selectedDuplicateGroup() || !state.writable) return;
  if (typeof el("merge-dialog").showModal !== "function") return;
  el("merge-trash").checked = false;
  el("merge-status").textContent = "";
  renderMergeChoices();
  if (!el("merge-dialog").open) el("merge-dialog").showModal();
  el("merge-cancel").focus();
  await refreshMergePreview();
}

/**
 * Merge the selected group into the chosen copy.
 *
 * POST /api/duplicates/merge with confirm true. Moving files also sends
 * confirm_delete_files. The button stays disabled until the request
 * finishes. A 409 locks the page and closes the dialog.
 *
 * @returns {Promise<void>}
 */
function mergeBody(keepId: number, extra: { accept?: boolean; sample_id?: string } = {}) {
  const trash = el("merge-trash").checked;
  return {
    space: state.space,
    keep_id: keepId,
    confirm: true,
    delete_files: trash,
    confirm_delete_files: trash,
    ...extra,
  };
}

/**
 * Close after a full merge. Keep the dialog open on a sample receipt.
 *
 * The receipt is painted again after the library reload.
 *
 * @param result Merge response.
 * @param keepId Copy that stays.
 * @returns {Promise<void>}
 */
async function applyMergeResult(result: MergePreview, keepId: number): Promise<void> {
  if (result.sample === true) {
    mergePreview = result;
    mergeSampleOverwrite = false;
    renderMergePreview(result);
    state.selectedId = keepId;
    await loadLibrary();
    if (state.mode === "duplicates") await loadDuplicates();
    mergePreview = result;
    renderMergePreview(result);
    syncTrashChoice();
    return;
  }
  el("merge-dialog").close();
  const count = (result.removed || []).length;
  const name = result.kept?.file || t("merge.keptCopy");
  const known = knownSampleSentence(result.summary);
  let message = known || t("merge.merged", { count, name });
  if (result.warning) message = `${message} ${result.warning}`;
  const copy = result.cue_copy;
  if (copy && (copy.markers || copy.beatgrid) && copy.status === "copied") {
    message = `${message} ${mergeCopyLine(copy, true)}`;
  }
  if (result.cue_warning) message = `${message} ${result.cue_warning}`;
  setNotice(message);
  state.selectedId = keepId;
  await loadLibrary();
  if (state.mode === "duplicates") await loadDuplicates();
  if (state.byId.has(keepId)) selectTrack(keepId);
}

function holdMerge(error: unknown): void {
  const failure = failureOf(error);
  el("merge-status").textContent = failure.message;
  if (failure.status === 409 && !sampleHold(failure.payload?.code)) {
    lockDown(error);
    el("merge-dialog").close();
  }
}

async function confirmMerge() {
  const keepId = selectedMergeKeepId();
  if (keepId == null || mergeLoading) return;
  mergeLoading = true;
  syncTrashChoice();
  el("merge-status").textContent = "";
  try {
    const result = await postJSON<MergePreview>("/api/duplicates/merge", mergeBody(keepId));
    if (isQueuedWrite(result)) {
      el("merge-dialog").close();
      setNotice(t("gigLock.queued"));
      return;
    }
    await applyMergeResult(result, keepId);
  } catch (error) {
    holdMerge(error);
  } finally {
    mergeLoading = false;
    syncTrashChoice();
  }
}

/**
 * Write the rest of a sample merge after the receipt is accepted.
 *
 * @returns {Promise<void>}
 */
async function acceptMergeSample(): Promise<void> {
  const keepId = selectedMergeKeepId();
  const sampleId = mergePreview?.sample_id;
  if (keepId == null || !sampleId || mergeLoading) return;
  mergeLoading = true;
  syncTrashChoice();
  el("merge-status").textContent = "";
  try {
    const result = await postJSON<MergePreview>("/api/duplicates/merge", mergeBody(keepId, {
      accept: true,
      sample_id: sampleId,
    }));
    if (isQueuedWrite(result)) {
      el("merge-dialog").close();
      setNotice(t("gigLock.queued"));
      return;
    }
    await applyMergeResult(result, keepId);
  } catch (error) {
    holdMerge(error);
  } finally {
    mergeLoading = false;
    syncTrashChoice();
  }
}

/**
 * Put the sample merge back. A later overwrite waits for a second click.
 *
 * @returns {Promise<void>}
 */
async function restoreMergeSample(): Promise<void> {
  const sampleId = mergePreview?.sample_id;
  if (!sampleId || mergeLoading) return;
  mergeLoading = true;
  syncTrashChoice();
  el("merge-status").textContent = "";
  try {
    await restoreSampleRun(sampleId, mergeSampleOverwrite);
    mergeSampleOverwrite = false;
    setNotice(t("files.sampleRestored"));
    el("merge-dialog").close();
    await loadLibrary();
    if (state.mode === "duplicates") await loadDuplicates();
  } catch (error) {
    const failure = failureOf(error);
    if (failure.status === 409 && failure.payload?.code === "restore_needs_overwrite") {
      mergeSampleOverwrite = true;
    }
    holdMerge(error);
  } finally {
    mergeLoading = false;
    syncTrashChoice();
  }
}

const REPLACE_CHOICE_LIMIT = 12;

/**
 * Rank tracks that can sit in the original track's crates.
 *
 * The original is excluded. A blank query keeps library order. A scored
 * query uses file, title, and artist. A pinned id stays first.
 *
 * @param {number} fromId Track whose crate slots are copied.
 * @param {string} query Search text. Blank keeps library order.
 * @param {number} [toId] Replacement already chosen, kept first.
 * @returns {object[]} At most twelve tracks.
 */
export function rankReplaceCandidates(fromId: number, query: string, toId?: number): Track[] {
  const others = state.tracks.filter((track) => track.id !== fromId);
  const trimmed = query.trim();
  let ranked: Track[];
  if (!trimmed) {
    ranked = others.slice();
  } else {
    const scored: Array<{ track: Track; score: number }> = [];
    for (const track of others) {
      const haystack = [track.file, track.name, track.artist].filter(Boolean).join(" ");
      const score = scoreQuery(trimmed, haystack);
      if (score != null) scored.push({ track, score });
    }
    scored.sort((a, b) => b.score - a.score);
    ranked = scored.map((item) => item.track);
  }
  if (toId != null) {
    const pinned = others.find((track) => track.id === toId);
    if (pinned) ranked = [pinned, ...ranked.filter((track) => track.id !== toId)];
  }
  return ranked.slice(0, REPLACE_CHOICE_LIMIT);
}

function replaceCrateLabel(crate: MergeCrate): string {
  const name = crate.name || "";
  return crate.space && crate.space !== state.space ? `${name} (${crate.space})` : name;
}

/**
 * Show one crate-replace plan in the dialog.
 *
 * The list is built with text nodes. Does not fetch.
 *
 * @param {object|null} preview Plan from POST /api/replace-in-crates, or null while it loads.
 * @returns {void}
 */
export function renderCratesReplacePreview(preview: CratesReplacePreview | null): void {
  el("crates-replace-preview").replaceChildren();
  if (!preview) {
    const pending = document.createElement("p");
    pending.textContent = t("cratesReplace.readingPreview");
    el("crates-replace-preview").append(pending);
    return;
  }
  const list = document.createElement("ul");
  list.className = "merge-preview";
  const item = (text: string) => {
    const line = document.createElement("li");
    line.textContent = text;
    list.append(line);
  };
  const added = preview.crates_added || [];
  const kept = preview.crates_kept || [];
  const removed = preview.crates_removed || [];
  if (added.length) {
    item(t("cratesReplace.addToCrates", { crates: added.map(replaceCrateLabel).join(", ") }));
  } else if (kept.length) {
    item(t("cratesReplace.alreadyInCrates"));
  } else {
    item(t("cratesReplace.noCrates"));
  }
  if (preview.retire && removed.length) {
    item(t("cratesReplace.removeFromCrates", { crates: removed.map(replaceCrateLabel).join(", ") }));
  }
  el("crates-replace-preview").append(list);
}

function syncReplaceConfirm(): void {
  const writable = replacePreview?.writable !== false;
  el("crates-replace-confirm").disabled = (
    replaceLoading || replaceToId == null || !replacePreview || !writable
  );
  el("crates-replace-confirm").textContent = replaceLoading
    ? t("cratesReplace.updating")
    : t("cratesReplace.confirm");
  setTooltip(el("crates-replace-confirm"), tips.cratesReplaceConfirm);
}

function renderReplaceChoices(): void {
  const fromId = replaceFromId;
  el("crates-replace-choices").replaceChildren();
  if (fromId == null) return;
  const ranked = rankReplaceCandidates(fromId, el("crates-replace-search").value, replaceToId ?? undefined);
  for (const track of ranked) {
    const label = document.createElement("label");
    label.className = "merge-choice";
    label.htmlFor = `crates-replace-to-${track.id}`;
    const input = inputEl(openReplaceCopy(track.file || `Track ${track.id}`));
    input.type = "radio";
    input.name = "crates-replace-to";
    input.id = `crates-replace-to-${track.id}`;
    input.value = String(track.id);
    input.checked = track.id === replaceToId;
    input.addEventListener("change", () => {
      if (!input.checked) return;
      replaceToId = track.id;
      refreshReplacePreview().catch((error) => setNotice(failureOf(error).message, "error"));
    });
    const text = document.createElement("span");
    const name = document.createElement("span");
    name.textContent = track.file || t("track.numbered", { id: String(track.id) });
    const meta = document.createElement("span");
    meta.className = "merge-meta";
    const parts = [];
    if (track.artist) parts.push(track.artist);
    if (track.name && track.name !== track.file) parts.push(track.name);
    meta.textContent = parts.join(" · ");
    text.append(name, meta);
    label.append(input, text);
    el("crates-replace-choices").append(label);
  }
}

/**
 * Ask for a crate-replace plan for the chosen replacement.
 *
 * POST /api/replace-in-crates with preview true. A slow reply is ignored
 * when a newer choice has already been made.
 *
 * @returns {Promise<void>}
 */
async function refreshReplacePreview(): Promise<void> {
  const fromId = replaceFromId;
  const toId = replaceToId;
  const token = ++replaceToken;
  replaceLoading = false;
  replacePreview = null;
  el("crates-replace-status").textContent = "";
  if (fromId == null || toId == null) {
    el("crates-replace-preview").replaceChildren();
    const missing = document.createElement("p");
    missing.textContent = t("cratesReplace.noReplacement");
    el("crates-replace-preview").append(missing);
    syncReplaceConfirm();
    return;
  }
  renderCratesReplacePreview(null);
  syncReplaceConfirm();
  el("crates-replace-confirm").disabled = true;
  try {
    const preview = await postJSON<CratesReplacePreview>("/api/replace-in-crates", {
      space: state.space,
      from_id: fromId,
      to_id: toId,
      preview: true,
      retire: el("crates-replace-retire").checked,
    });
    if (token !== replaceToken) return;
    replacePreview = preview;
    renderCratesReplacePreview(preview);
    if (preview.writable === false) {
      el("crates-replace-status").textContent = t("cratesReplace.quitSerato");
    }
    syncReplaceConfirm();
  } catch (error) {
    if (token !== replaceToken) return;
    replacePreview = null;
    el("crates-replace-preview").replaceChildren();
    const failed = document.createElement("p");
    failed.textContent = t("cratesReplace.previewFailed");
    el("crates-replace-preview").append(failed);
    el("crates-replace-status").textContent = failureOf(error).message;
    syncReplaceConfirm();
  }
}

/**
 * Open the crate-replace dialog for one library track.
 *
 * Keep both starts on. The plan loads when a replacement is already
 * chosen. Cancel closes the dialog without a write.
 *
 * @param {number} fromId Track whose crate slots are copied.
 * @param {number} [toId] Replacement already chosen from Other copies.
 * @returns {Promise<void>}
 */
async function openCratesReplaceDialog(fromId: number, toId?: number): Promise<void> {
  if (!state.writable) return;
  if (typeof el("crates-replace-dialog").showModal !== "function") return;
  replaceFromId = fromId;
  replaceToId = toId ?? null;
  replacePreview = null;
  replaceLoading = false;
  el("crates-replace-keep").checked = true;
  el("crates-replace-retire").checked = false;
  el("crates-replace-search").value = "";
  el("crates-replace-status").textContent = "";
  renderReplaceChoices();
  if (!el("crates-replace-dialog").open) el("crates-replace-dialog").showModal();
  el("crates-replace-cancel").focus();
  await refreshReplacePreview();
}

/**
 * Put the replacement in the original track's crates.
 *
 * POST /api/replace-in-crates with confirm true. The button stays
 * disabled until the request finishes. A 409 locks the page and closes
 * the dialog.
 *
 * @returns {Promise<void>}
 */
async function confirmReplaceInCrates(): Promise<void> {
  const fromId = replaceFromId;
  const toId = replaceToId;
  if (fromId == null || toId == null || replaceLoading) return;
  replaceLoading = true;
  syncReplaceConfirm();
  el("crates-replace-status").textContent = "";
  try {
    const result = await postJSON<CratesReplacePreview>("/api/replace-in-crates", {
      space: state.space,
      from_id: fromId,
      to_id: toId,
      confirm: true,
      retire: el("crates-replace-retire").checked,
    });
    if (isQueuedWrite(result)) {
      el("crates-replace-dialog").close();
      setNotice(t("gigLock.queued"));
      return;
    }
    el("crates-replace-dialog").close();
    const added = (result.crates_added || []).length;
    const removed = (result.crates_removed || []).length;
    const name = result.to?.file || result.to?.name || t("cratesReplace.title");
    let message = added
      ? t("cratesReplace.placed", { count: added, name })
      : t("cratesReplace.nothingToDo");
    if (result.retire && removed) {
      message = `${message} ${t("cratesReplace.retired", { name: result.from?.file || result.from?.name || "" })}`;
    }
    if (!added && removed && result.retire) message = t("cratesReplace.updated");
    if (result.warning) message = `${message} ${result.warning}`;
    setNotice(message);
    await loadLibrary();
    if (state.byId.has(fromId)) selectTrack(fromId);
  } catch (error) {
    el("crates-replace-status").textContent = failureOf(error).message;
    if (failureOf(error).status === 409) {
      lockDown(error);
      el("crates-replace-dialog").close();
    }
  } finally {
    replaceLoading = false;
    syncReplaceConfirm();
  }
}

/**
 * Paint open dialogs again in the active language.
 *
 * The merge plan, the sharing note, and the file dialog's confirm label
 * are built in code, so a language change repaints them here.
 *
 * @returns {void}
 */
export function repaintDialogs(): void {
  el("telemetry-note").textContent = telemetryNoteText();
  el("colorway-preview").alt = t("settings.colorwayPreview");
  if (el("merge-dialog").open) {
    renderMergePreview(mergeLoading ? null : mergePreview);
    syncTrashChoice();
  }
  if (el("crates-replace-dialog").open) {
    renderReplaceChoices();
    if (replaceToId == null) {
      el("crates-replace-preview").replaceChildren();
      const missing = document.createElement("p");
      missing.textContent = t("cratesReplace.noReplacement");
      el("crates-replace-preview").append(missing);
    } else {
      renderCratesReplacePreview(replaceLoading ? null : replacePreview);
    }
    syncReplaceConfirm();
  }
  if (el("relink-dialog").open) {
    fillRelinkBanner();
    renderRelinkRows();
  }
  if (el("rekordbox-dialog").open) {
    fillRekordboxCarry(lastCarryRows, lastOnelibrary);
  }
}

let lastCarryRows: RekordboxCarryRow[] | undefined;
let lastOnelibrary: RekordboxOnelibraryWarning | undefined;

async function saveConsent(value: boolean, status: HTMLElement) {
  return saveSharing(value, status);
}

/**
 * Open the first-launch dialog when the person has not chosen yet.
 *
 * Focus moves to Don't share. Escape and a failed save are handled by
 * the dialog listeners. No library fields are included.
 *
 * @returns {void}
 */
function showConsent() {
  if (typeof el("consent-dialog").showModal !== "function") return;
  if (el("consent-dialog").open) return;
  consentSettled = false;
  el("consent-status").textContent = "";
  el("consent-dialog").showModal();
  el("consent-decline").focus();
}

/**
 * Open setup when it is not finished, or when Settings asks to run it again.
 *
 * The wizard script is a separate bundle. A missing script falls through
 * to the sharing dialog. No library rows are sent.
 *
 * @param force Show setup again after it was completed.
 * @param returnFocus Control to focus when setup closes.
 * @returns True when the wizard script is present.
 */
function openWizard(force: boolean, returnFocus: HTMLElement): boolean {
  const wizard = (globalThis as { SeratoWizard?: { open: (options: OpenOptions) => void } }).SeratoWizard;
  if (!wizard || typeof wizard.open !== "function") return false;
  const options: OpenOptions = {
    force,
    returnFocus,
    onSettings(payload) {
      applyPrivacy(payload);
    },
    onStatus(info: LibraryStatusNotice) {
      applyStatus({
        message: info.message,
        writable: info.writable,
        open: info.open,
      });
    },
  };
  wizard.open(options);
  return true;
}

/**
 * Load sharing settings and show the prompt when no choice is saved.
 *
 * GET /api/settings. A failure leaves sharing off and says so. It does
 * not block the library view. Setup, when it is not finished, asks the
 * sharing question itself.
 *
 * @returns {Promise<void>}
 */
export async function loadPrivacy() {
  const token = rekordboxToken;
  const response = await fetch("/api/settings");
  const payload = await readJSONOr<SettingsPayload>(response, {});
  if (!response.ok) throw new Error(serverMessage(payload, t("sharing.loadFailed")));
  applyPrivacy(payload);
  applyLanguage(payload);
  applyLayout(payload);
  applyAppearance(payload);
  applyGigLock(payload);
  applyAcoustid(payload);
  applyProtected(payload);
  applyCopies(payload);
  applyShortcuts(payload);
  if (token === rekordboxToken) applyRekordboxExport(payload);
  if (!state.wizardComplete && openWizard(false, el("search"))) return;
  if (payload.needs_consent_prompt) showConsent();
}

function relinkReason(reason: string): string {
  if (reason === "same name and size") return t("relink.reason.nameAndSize");
  if (reason === "same name") return t("relink.reason.name");
  if (reason === "same size") return t("relink.reason.size");
  if (reason === "folder moved") return t("relink.reason.folder");
  return t("relink.reason.unknown", { reason });
}

function relinkConfidence(value: string): string {
  if (value === "high") return t("relink.confidence.high");
  if (value === "medium") return t("relink.confidence.medium");
  if (value === "low") return t("relink.confidence.low");
  return value;
}

function chosenCandidate(match: RelinkMatch): RelinkCandidate | undefined {
  const candidates = match.candidates || [];
  const path = relinkChosen.get(match.asset_id);
  return candidates.find((item) => item.path === path) || candidates[0];
}

function selectedRelinkMatches(): { id: number; path: string }[] {
  const matches: { id: number; path: string }[] = [];
  for (const match of relinkPlan?.matches || []) {
    if (!relinkChecked.has(match.asset_id)) continue;
    const chosen = chosenCandidate(match);
    if (!chosen?.path) continue;
    matches.push({ id: match.asset_id, path: chosen.path });
  }
  return matches;
}

function fillRelinkBanner(): void {
  const banner = el("relink-banner");
  const parts: string[] = [];
  if (relinkPlan?.truncated) parts.push(t("relink.truncated"));
  const unavailable = relinkPlan?.unavailable_drives || [];
  if (unavailable.length) parts.push(t("relink.unavailable", { count: unavailable.length }));
  for (const remap of relinkPlan?.remaps || []) {
    parts.push(t("relink.remap", {
      from: remap.from || "",
      to: remap.to || "",
      count: remap.count || 0,
    }));
  }
  if (typeof relinkPlan?.scanned === "number") {
    parts.push(t("relink.scanned", { count: relinkPlan.scanned }));
  }
  banner.textContent = parts.join(" ");
  banner.hidden = parts.length === 0;
}

function syncRelinkConfirm(refreshStatus = true): void {
  const confirm = el("relink-confirm");
  const accept = el("relink-accept-high");
  const find = el("relink-find");
  const selected = selectedRelinkMatches();
  confirm.disabled = relinkLoading || !state.writable || selected.length === 0;
  accept.disabled = relinkLoading || !relinkPlan;
  find.disabled = relinkLoading || !state.writable;
  if (refreshStatus && !relinkLoading && selected.length) {
    el("relink-status").textContent = t("relink.selected", { count: selected.length });
  }
}

function renderRelinkRows(): void {
  const body = el("relink-rows");
  body.replaceChildren();
  const matches = (relinkPlan?.matches || []).filter((item) => (item.candidates || []).length > 0);
  el("relink-empty").hidden = matches.length > 0;
  el("relink-empty").textContent = relinkPlan ? t("relink.empty") : t("relink.none");
  for (const match of matches) {
    const candidates = match.candidates || [];
    const chosen = chosenCandidate(match);
    const row = document.createElement("tr");
    const includeCell = document.createElement("td");
    const box = inputEl(tips.relinkInclude);
    box.type = "checkbox";
    box.checked = relinkChecked.has(match.asset_id);
    box.setAttribute("aria-label", t("relink.include"));
    box.addEventListener("change", () => {
      if (box.checked) relinkChecked.add(match.asset_id);
      else relinkChecked.delete(match.asset_id);
      syncRelinkConfirm();
    });
    includeCell.append(box);

    const trackCell = document.createElement("td");
    const title = document.createElement("div");
    title.textContent = match.title || "";
    const artist = document.createElement("div");
    artist.textContent = match.artist || "";
    trackCell.append(title, artist);

    const matchCell = document.createElement("td");
    if (candidates.length > 1) {
      const select = selectEl(tips.relinkPick);
      select.setAttribute("aria-label", t("relink.pick"));
      for (const candidate of candidates) {
        const option = document.createElement("option");
        option.value = candidate.path;
        option.textContent = candidate.path;
        if (candidate.path === chosen?.path) option.selected = true;
        select.append(option);
      }
      select.addEventListener("change", () => {
        relinkChosen.set(match.asset_id, select.value);
        renderRelinkRows();
      });
      matchCell.append(select);
    } else {
      const path = document.createElement("span");
      path.textContent = chosen?.path || "";
      matchCell.append(path);
    }

    const confidenceCell = document.createElement("td");
    confidenceCell.textContent = relinkConfidence(chosen?.confidence || "");
    const whyCell = document.createElement("td");
    whyCell.textContent = relinkReason(chosen?.reason || "");
    row.append(includeCell, trackCell, matchCell, confidenceCell, whyCell);
    body.append(row);
  }
  syncRelinkConfirm();
}

function seedRelinkChoices(plan: RelinkPlan): void {
  relinkChosen.clear();
  relinkChecked.clear();
  for (const match of plan.matches || []) {
    const first = (match.candidates || [])[0];
    if (!first) continue;
    relinkChosen.set(match.asset_id, first.path);
    if (first.confidence === "high") relinkChecked.add(match.asset_id);
  }
}

function acceptRelinkHigh(): void {
  for (const match of relinkPlan?.matches || []) {
    const chosen = chosenCandidate(match);
    if (chosen?.confidence === "high" && chosen.path) {
      relinkChecked.add(match.asset_id);
    }
  }
  renderRelinkRows();
}

async function scanRelink(): Promise<void> {
  if (relinkLoading || !state.writable) return;
  relinkLoading = true;
  el("relink-status").textContent = t("relink.finding");
  syncRelinkConfirm();
  try {
    const plan = await getRelink(state.space, el("relink-root").value);
    relinkPlan = plan;
    seedRelinkChoices(plan);
    fillRelinkBanner();
    renderRelinkRows();
    el("relink-status").textContent = "";
    syncRelinkConfirm();
  } catch (error) {
    el("relink-status").textContent = failureOf(error).message;
  } finally {
    relinkLoading = false;
    syncRelinkConfirm();
  }
}

async function openRelinkDialog(): Promise<void> {
  if (!state.writable) return;
  if (typeof el("relink-dialog").showModal !== "function") return;
  el("relink-status").textContent = "";
  if (!el("relink-dialog").open) el("relink-dialog").showModal();
  el("relink-cancel").focus();
  await scanRelink();
}

async function confirmRelink(): Promise<void> {
  const matches = selectedRelinkMatches();
  if (!matches.length || relinkLoading) return;
  relinkLoading = true;
  el("relink-confirm").disabled = true;
  el("relink-status").textContent = t("relink.previewing");
  try {
    const preview = await postJSON<FilesPayload>("/api/files", { action: "relink", matches });
    if (preview.serato) applyStatus(preview.serato);
    if (!preview.ok) {
      el("relink-status").textContent = preview.error || t("files.notSaved");
      return;
    }
    el("relink-status").textContent = preview.summary || t("relink.relinking");
    const result = await postJSON<FilesPayload>("/api/files", { action: "relink", matches, confirm: true });
    if (isQueuedWrite(result)) {
      el("relink-dialog").close();
      setNotice(t("gigLock.queued"));
      return;
    }
    if (result.serato) applyStatus(result.serato);
    el("relink-dialog").close();
    let message = t("relink.done", { count: matches.length });
    if (result.summary) message = result.summary;
    if (result.warning) message = `${message} ${result.warning}`;
    setNotice(message);
    await loadLibrary();
  } catch (error) {
    el("relink-status").textContent = failureOf(error).message;
    if (failureOf(error).status === 409) {
      lockDown(error);
      el("relink-dialog").close();
    }
  } finally {
    relinkLoading = false;
    syncRelinkConfirm(false);
  }
}

/**
 * Attach dialog listeners for export, merge, sharing, logs, and files.
 *
 * Called once from app.ts. A listener opens a dialog or posts only after
 * the matching control is used.
 *
 * @returns {void}
 */
export function wireDialogs(): void {
  mountSharedDialogs();
  const saveExportBar = () => {
    saveRekordboxExport().catch(() => {
      // saveRekordboxExport already keeps the boxes. This catch is the listener boundary.
    });
    if (el("rekordbox-dialog").open) requestRekordboxReport();
  };
  el("rekordbox-hot-loops").addEventListener("change", saveExportBar);
  el("rekordbox-memory").addEventListener("change", saveExportBar);
  el("rekordbox-omit-third-party").addEventListener("change", saveExportBar);
  el("rekordbox-never-export-skip").addEventListener("change", () => {
    if (el("rekordbox-dialog").open) requestRekordboxReport();
  });
  el("rekordbox-key").addEventListener("change", saveExportBar);
  el("rekordbox-previous").addEventListener("change", () => {
    if (el("rekordbox-dialog").open) requestRekordboxReport();
  });
  el("rekordbox-drift-run").addEventListener("click", () => {
    void compareRekordboxStick();
  });
  loadPrivacy().catch((error: unknown) => {
    setNotice(failureOf(error).message || t("sharing.loadFailedOff"), "error");
  });
  el("export-rekordbox").addEventListener("click", () => {
    if (playlistCrate() == null) return;
    frozenChoice = null;
    smartRows = [];
    el("rekordbox-never-export-skip").checked = false;
    paintRekordboxSmart();
    requestRekordboxReport();
  });

  el("rekordbox-cancel").addEventListener("click", () => {
    rekordboxXml = "";
    rekordboxFullXml = "";
    rekordboxChangesXml = "";
    rekordboxChangesShown = false;
    el("rekordbox-dialog").close();
  });

  const downloadHeld = (xml: string, token: string, filename: string) => {
    if (!xml.startsWith("<?xml")) {
      el("rekordbox-status").textContent = t("rekordbox.notXml");
      return;
    }
    const blob = new Blob([xml], { type: "application/xml" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    // Safari and Firefox need the object URL until the download has started.
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    recordRekordboxExport(token);
    rekordboxRecordToken = "";
    rekordboxXml = "";
    rekordboxFullXml = "";
    rekordboxChangesXml = "";
    rekordboxChangesShown = false;
    rekordboxFilename = "rekordbox.xml";
    el("rekordbox-dialog").close();
  };
  el("rekordbox-download").addEventListener("click", () => {
    downloadHeld(rekordboxFullXml, rekordboxFullToken, "rekordbox.xml");
  });
  el("rekordbox-download-changes").addEventListener("click", () => {
    if (rekordboxChangesShown && rekordboxChangesXml.startsWith("<?xml")) {
      downloadHeld(rekordboxChangesXml, rekordboxChangesToken, "rekordbox-changes.xml");
      return;
    }
    const token = ++rekordboxReportToken;
    fetch(rekordboxExportUrl(true, true))
      .then((response) => response.json().then((body) => ({ ok: response.ok, body })))
      .then(({ ok, body }) => {
        if (token !== rekordboxReportToken) return;
        if (!ok || typeof body.xml !== "string" || !body.xml.startsWith("<?xml")) {
          el("rekordbox-status").textContent = serverMessage(body, t("rekordbox.failed"));
          return;
        }
        rekordboxChangesXml = body.xml;
        rekordboxChangesToken = typeof body.record_token === "string" ? body.record_token : "";
        rekordboxChangesShown = true;
        const counts = rekordboxIdentity(body);
        fillRekordboxReport(body.report || [], counts.updated, counts.added);
        el("rekordbox-status").textContent = t("rekordbox.changesReady");
      })
      .catch((error) => {
        if (token !== rekordboxReportToken) return;
        el("rekordbox-status").textContent = failureOf(error).message;
      });
  });
  el("health-list-chrome").addEventListener("click", (event) => {
    const button = (event.target as Element).closest("button");
    if (button?.id === "merge-duplicates") {
      openMergeDialog().catch((error) => setNotice(failureOf(error).message, "error"));
      return;
    }
    if (button?.id === "open-relink") {
      openRelinkDialog().catch((error) => setNotice(failureOf(error).message, "error"));
    }
  });
  el("relink-cancel").addEventListener("click", () => el("relink-dialog").close());
  el("relink-find").addEventListener("click", () => {
    scanRelink().catch((error) => {
      el("relink-status").textContent = failureOf(error).message;
    });
  });
  el("relink-accept-high").addEventListener("click", () => acceptRelinkHigh());
  el("relink-confirm").addEventListener("click", () => {
    confirmRelink().catch((error) => setNotice(failureOf(error).message, "error"));
  });
  el("merge-cancel").addEventListener("click", () => el("merge-dialog").close());
  el("merge-confirm").addEventListener("click", () => {
    confirmMerge().catch((error) => setNotice(failureOf(error).message, "error"));
  });
  el("merge-sample-accept").addEventListener("click", () => {
    acceptMergeSample().catch((error) => setNotice(failureOf(error).message, "error"));
  });
  el("merge-sample-restore").addEventListener("click", () => {
    restoreMergeSample().catch((error) => setNotice(failureOf(error).message, "error"));
  });
  el("merge-trash").addEventListener("change", () => syncTrashChoice());
  el("crates-replace-cancel").addEventListener("click", () => el("crates-replace-dialog").close());
  el("crates-replace-confirm").addEventListener("click", () => {
    confirmReplaceInCrates().catch((error) => setNotice(failureOf(error).message, "error"));
  });
  el("crates-replace-search").addEventListener("input", () => {
    renderReplaceChoices();
  });
  el("crates-replace-keep").addEventListener("change", () => {
    if (el("crates-replace-keep").checked) {
      refreshReplacePreview().catch((error) => setNotice(failureOf(error).message, "error"));
    }
  });
  el("crates-replace-retire").addEventListener("change", () => {
    if (el("crates-replace-retire").checked) {
      refreshReplacePreview().catch((error) => setNotice(failureOf(error).message, "error"));
    }
  });
  el("consent-decline").addEventListener("click", () => {
    saveConsent(false, el("consent-status")).then((ok) => {
      if (!ok) return;
      consentSettled = true;
      el("consent-dialog").close();
    });
  });

  el("consent-accept").addEventListener("click", () => {
    saveConsent(true, el("consent-status")).then((ok) => {
      if (!ok) return;
      consentSettled = true;
      el("consent-dialog").close();
    });
  });

  el("consent-dialog").addEventListener("close", () => {
    if (consentSettled || state.telemetryConsent !== null) return;
    saveConsent(false, el("consent-status")).then((ok) => {
      if (ok) {
        consentSettled = true;
        return;
      }
      el("consent-dialog").showModal();
    });
  });

  el("open-settings").addEventListener("click", () => {
    openSettings();
  });

  bindRerunSetup(() => {
    closeSettings();
    openWizard(true, el("open-settings"));
  });

  if (!settingsIslandMounted()) {
    el("language-select").addEventListener("change", () => {
      void saveLanguage();
    });

    el("colorway-select").addEventListener("change", () => {
      void saveColorway();
    });

    el("icon-follows-theme").addEventListener("change", () => {
      void saveIconFollow();
    });

    el("gig-lock").addEventListener("change", () => {
      void saveGigLock();
    });

    el("settings-close").addEventListener("click", () => {
      closeSettings();
    });

    el("rerun-wizard").addEventListener("click", () => {
      closeSettings();
      openWizard(true, el("open-settings"));
    });

    el("telemetry-toggle").addEventListener("change", () => {
      if (privacySync) return;
      const want = el("telemetry-toggle").checked;
      el("telemetry-toggle").disabled = true;
      saveConsent(want, el("settings-status")).then((ok) => {
        el("telemetry-toggle").disabled = false;
        if (ok) {
          consentSettled = true;
          return;
        }
        privacySync = true;
        el("telemetry-toggle").checked = state.telemetryConsent === true;
        privacySync = false;
      });
    });

    el("open-logs").addEventListener("click", () => {
      const button = el("open-logs");
      button.disabled = true;
      el("settings-status").textContent = t("wizard.opening");
      postJSON("/api/logs/open", {})
        .then(() => {
          el("settings-status").textContent = t("logs.opened");
        })
        .catch(() => {
          el("settings-status").textContent = t("logs.openFailed");
        })
        .finally(() => {
          button.disabled = false;
        });
    });

    el("copy-logs").addEventListener("click", async () => {
      const button = el("copy-logs");
      button.disabled = true;
      el("settings-status").textContent = t("logs.copying");
      try {
        const response = await fetch("/api/logs");
        const payload = await readJSONOr<LogsPayload>(response, {});
        if (!response.ok) throw new Error(serverMessage(payload, t("logs.copyFailed")));
        const text = payload.text || "";
        if (!text) {
          el("settings-status").textContent = t("logs.empty");
          return;
        }
        let copied = false;
        if (navigator.clipboard && window.isSecureContext) {
          try {
            await navigator.clipboard.writeText(text);
            copied = true;
          } catch {
            copied = false;
          }
        }
        if (copied) {
          el("log-fallback").hidden = true;
          el("settings-status").textContent = payload.truncated
            ? t("logs.copiedTruncated")
            : t("logs.copied");
          return;
        }
        el("log-fallback").hidden = false;
        el("log-fallback").value = text;
        el("log-fallback").focus();
        el("log-fallback").select();
        el("settings-status").textContent = t("logs.copyManual");
      } catch {
        el("settings-status").textContent = t("logs.copyFailed");
      } finally {
        button.disabled = false;
      }
    });
  }
  mountFilesIslands();
  el("crate-rename-from-tags").addEventListener("click", (event) => {
    const crate = state.activeCrate;
    if (typeof crate !== "number") return;
    startRenameFromTags(event.currentTarget, "crate");
  });
}

bridge.openMergeDialog = openMergeDialog;
bridge.openReplaceInCratesDialog = openCratesReplaceDialog;

/**
 * Open the first-run wizard from the Files empty state.
 *
 * Cancel leaves the saved setup flag as it was. The button that opened
 * setup takes focus back when the wizard closes.
 *
 * @returns {void}
 */
function openSetup(): void {
  const trigger = document.getElementById("files-run-setup");
  openWizard(true, trigger instanceof HTMLElement ? trigger : el("search"));
}

bridge.openSetup = openSetup;

bindCrateActions({
  renameFromTags: (button) => {
    const crate = state.activeCrate;
    if (typeof crate !== "number") return;
    openFilesDialog("rename_from_tags", button, "crate");
  },
  exportRekordbox: () => {
    if (playlistCrate() == null) return;
    requestRekordboxReport();
  },
});
