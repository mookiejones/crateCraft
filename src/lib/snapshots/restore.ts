/**
 * Snapshot list and restore dialog engine.
 *
 * Typed against the dry-run fields POST /api/snapshots returns. Confirm
 * stays off when restore_blocked is set. Nothing is written until confirm.
 * The list and dialog are React islands on SnapshotsContext.
 */

import { createElement } from "react";
import { failureOf, postJSON, readJSON } from "../api";
import type {
  DeletedCrate,
  DriveBackup,
  DriveCopy,
  Job,
  OperationList,
  RestoreHome,
  RestorePlan,
  RestoreStripBar,
  SnapshotList,
  TrashItem,
} from "../api-types";
import { isQueuedWrite } from "../crates/queue-notice";
import { startJob } from "../jobs/job-store";
import { toastText } from "../jobs/job-view";
import { setNotice } from "../ui/notice-store";
import { mountIsland, type IslandRoot } from "../../app/mount";
import { RestoreDialog } from "../../pages/RestoreDialog";
import { SnapshotsPanel } from "../../pages/SnapshotsPanel";
import type { RestorePart, SnapshotsSnapshot } from "../../containers/SnapshotsContext";
import { messageParams, serverMessage, t } from "../i18n";
import { state } from "../state";
import { openConfirm, openCratePrompt } from "../ui/shared-dialog";
import { compareCrateCounts, receiptSummaryText } from "./restore-view";
import { confirmFreshCrates } from "../session-flush";

let reloadLibrary: () => Promise<void> = async () => {};

export function bindLibraryReload(reload: () => Promise<void>): void {
  reloadLibrary = reload;
}

const hosts = new WeakMap<HTMLElement, IslandRoot>();
const listeners = new Set<() => void>();
let lastPlan: RestorePlan | null = null;
let planOpen = false;
let includeSpotifyAnalysis = false;
let includeSecrets = false;
let restoreDatabase = true;
let restoreDrives = true;
let restoreFrames = true;
let restoreSecrets = false;
let feedbackOpen = false;
let feedbackReceiptId = "";
let feedbackMissing = false;
let feedbackNote = "";
let feedbackReceiptSummary = "";
let feedbackStatus = "";
let feedbackBusy = false;
let planStatus = "";
let taking = false;
let backingDrives = false;
let confirming = false;
let driveNoteError = "";
let statusOverride = "";
let compareAnchor = "";
let home: RestoreHome = emptyRestoreHome();

/**
 * Backups home with no snapshots and no deleted crates.
 *
 * @returns Status, an empty strip, and an empty deleted list.
 */
export function emptyRestoreHome(): RestoreHome {
  return {
    safe_until: null,
    empty: true,
    files_restored: false,
    strip: [],
    deleted: [],
  };
}

function isStripBar(value: unknown): value is RestoreStripBar {
  if (!value || typeof value !== "object") return false;
  const row = value as RestoreStripBar;
  return typeof row.id === "string"
    && typeof row.created === "string"
    && typeof row.change === "number"
    && typeof row.deleted === "boolean"
    && typeof row.crates === "number";
}

function isDeletedCrate(value: unknown): value is DeletedCrate {
  if (!value || typeof value !== "object") return false;
  const row = value as DeletedCrate;
  return typeof row.snapshot_id === "string"
    && (row.disappeared === null || typeof row.disappeared === "string")
    && typeof row.after_newest === "boolean"
    && typeof row.name === "string"
    && typeof row.path === "string"
    && typeof row.drive_id === "string"
    && typeof row.source === "string"
    && Array.isArray(row.tracks)
    && row.tracks.every((track) => typeof track === "string")
    && typeof row.restore_name === "string";
}

/**
 * Keep a Backups home only when every field has the server shape.
 *
 * @param value JSON `home` from GET /api/snapshots.
 * @returns That home, or an empty home when a field is missing or wrong.
 */
export function restoreHomeFrom(value: unknown): RestoreHome {
  if (!value || typeof value !== "object") return emptyRestoreHome();
  const row = value as RestoreHome;
  if (typeof row.empty !== "boolean" || typeof row.files_restored !== "boolean") {
    return emptyRestoreHome();
  }
  if (row.safe_until !== null && typeof row.safe_until !== "string") return emptyRestoreHome();
  if (!Array.isArray(row.strip) || !row.strip.every(isStripBar)) return emptyRestoreHome();
  if (!Array.isArray(row.deleted) || !row.deleted.every(isDeletedCrate)) return emptyRestoreHome();
  return {
    safe_until: row.safe_until,
    empty: row.empty,
    files_restored: row.files_restored,
    strip: row.strip,
    deleted: row.deleted,
  };
}

/**
 * Store the Backups home. A bad payload becomes an empty home.
 *
 * @param value JSON `home`, or null to clear it.
 * @returns {void}
 */
export function setRestoreHome(value: unknown): void {
  home = restoreHomeFrom(value);
}

export type SnapshotsListener = () => void;

function isTrashItem(value: unknown): value is TrashItem {
  if (!value || typeof value !== "object") return false;
  const row = value as TrashItem;
  return typeof row.id === "string"
    && (row.kind === "snapshot" || row.kind === "audio")
    && typeof row.name === "string"
    && typeof row.held_at === "string"
    && typeof row.purge_at === "string"
    && typeof row.purge_cancelled === "boolean"
    && (row.status === "held" || row.status === "restored" || row.status === "purged")
    && typeof row.days_left === "number"
    && (row.label === "held" || row.label === "due" || row.label === "cancelled");
}

function isDriveCopy(value: unknown): value is DriveCopy {
  if (!value || typeof value !== "object") return false;
  const record = value as DriveCopy;
  return typeof record.status === "string" && (record.label === undefined || typeof record.label === "string");
}

/**
 * Keep a drive report only when the server says the hashes matched.
 *
 * @param value JSON from `drive_backup`.
 * @returns The report, or null when it is missing or not verified.
 */
export function driveBackupFrom(value: unknown): DriveBackup | null {
  if (!value || typeof value !== "object") return null;
  const record = value as DriveBackup;
  if (record.verified !== true) return null;
  const drives = Array.isArray(record.drives) ? record.drives.filter(isDriveCopy) : [];
  return {
    folder: typeof record.folder === "string" ? record.folder : "",
    verified: true,
    drives,
  };
}

/**
 * Current snapshot list, plan, and busy flags.
 *
 * @returns A new object each call. The arrays are the live `state` rows.
 */
export function getSnapshotsState(): SnapshotsSnapshot {
  return {
    snapshots: state.snapshots,
    trash: state.trash,
    driveBackup: state.driveBackup,
    operations: state.operations,
    operationsLoading: state.operationsLoading,
    operationsError: state.operationsError,
    snapshotLoading: state.snapshotLoading,
    snapshotError: state.snapshotError,
    snapshotMessage: state.snapshotMessage,
    snapshotUndo: state.snapshotUndo,
    writeBlock: state.writeBlock,
    writeBlockCode: state.writeBlockCode,
    writeBlockParams: state.writeBlockParams,
    seratoRunning: state.seratoRunning,
    snapshotPlanId: state.snapshotPlanId,
    plan: lastPlan,
    planOpen,
    includeSpotifyAnalysis,
    includeSecrets,
    restoreDatabase,
    restoreDrives,
    restoreFrames,
    restoreSecrets,
    feedbackOpen,
    feedbackReceiptId,
    feedbackMissing,
    feedbackNote,
    feedbackReceiptSummary,
    feedbackStatus,
    feedbackBusy,
    planStatus,
    taking,
    backingDrives,
    confirming,
    driveNoteError,
    statusOverride,
    home,
  };
}

/**
 * Subscribe to snapshot-list changes.
 *
 * @param listener Called after a load, plan, or confirm updates the store.
 * @returns Unsubscribe.
 */
export function subscribe(listener: SnapshotsListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function emit(): void {
  for (const listener of [...listeners]) listener();
}

function bindHost(host: HTMLElement | null, node: ReturnType<typeof createElement>): void {
  if (!host) return;
  const existing = hosts.get(host);
  hosts.set(host, mountIsland(host, node, existing));
}

/**
 * Paint the snapshot panel and restore dialog into their page hosts.
 *
 * Called once from app.ts. A missing host does nothing, so a test page
 * that has not installed the markup can still call `loadSnapshots`.
 */
export function mountSnapshots(): void {
  bindHost(document.getElementById("snapshots-panel"), createElement(SnapshotsPanel));
  bindHost(document.getElementById("snapshot-dialog-host"), createElement(RestoreDialog));
}

/**
 * Unmount the snapshot panel and restore-dialog islands.
 *
 * Tests replace `document.body` between cases. Unmount first so the
 * Data Grid scheduler does not run after jsdom tears the window down.
 *
 * @returns {void}
 */
export function unmountSnapshots(): void {
  for (const id of ["snapshots-panel", "snapshot-dialog-host"] as const) {
    const host = document.getElementById(id);
    if (!(host instanceof HTMLElement)) continue;
    const root = hosts.get(host);
    if (!root) continue;
    try {
      root.unmount();
    } catch {
      // installPage already dropped the host.
    }
    hosts.delete(host);
  }
}

function ensureMounted(): void {
  mountSnapshots();
}

function updateCrateFoot(): void {
  const foot = document.getElementById("crate-foot");
  if (!foot) return;
  foot.textContent = state.snapshotLoading
    ? t("snapshots.reading")
    : t("snapshots.count", { count: state.snapshots.length });
}

function paint(): void {
  ensureMounted();
  updateCrateFoot();
  emit();
}

/**
 * Load the snapshot list.
 *
 * Shows a reading line, then the rows or an empty explanation. A failure
 * stays in the panel with a retry. Does not restore anything.
 *
 * @returns {Promise<void>}
 */
export async function loadSnapshots() {
  state.snapshotLoading = true;
  state.snapshotError = "";
  statusOverride = "";
  const operationsPromise = loadOperations();
  paint();
  try {
    const response = await fetch("/api/snapshots");
    const payload = await readJSON<SnapshotList>(response);
    if (!response.ok) throw new Error(serverMessage(payload, t("snapshots.unreadable")));
    state.snapshots = payload.snapshots || [];
    state.trash = Array.isArray(payload.trash) ? payload.trash.filter(isTrashItem) : [];
    state.snapshotUndo = payload.pending_undo || null;
    state.writeBlock = payload.write_block || "";
    state.writeBlockCode = payload.write_block_code || "";
    state.writeBlockParams = messageParams(payload.write_block_params) ?? null;
    state.seratoRunning = Boolean(payload.serato_running);
    state.driveBackup = driveBackupFrom(payload.drive_backup);
    setRestoreHome(payload.home);
    state.snapshotLoading = false;
    paint();
  } finally {
    await operationsPromise;
  }
}

/**
 * Load the operation log.
 *
 * A failure stays in the log panel and does not change the snapshot list.
 * The log does not include file paths.
 *
 * @returns {Promise<void>}
 */
export async function loadOperations() {
  state.operationsLoading = true;
  state.operationsError = "";
  paint();
  try {
    const response = await fetch("/api/operations");
    const payload = await readJSON<OperationList>(response);
    if (!response.ok) throw new Error(serverMessage(payload, t("operations.unreadable")));
    state.operations = Array.isArray(payload.operations) ? payload.operations : [];
    state.operationsLoading = false;
  } catch (error) {
    state.operationsLoading = false;
    state.operationsError = failureOf(error).message || t("operations.unreadable");
  }
  paint();
}

/**
 * Show a snapshot-list failure.
 *
 * @param {Error} error Failed request.
 * @returns {void}
 */
export function failSnapshots(error: unknown) {
  state.snapshotLoading = false;
  state.snapshotError = failureOf(error).message || t("snapshots.unreadable");
  paint();
}

/**
 * Paint the snapshot list, the Serato 5 note, and an outside-change undo.
 *
 * Restore stays available as a button on each row; the dialog decides
 * whether confirm is allowed.
 *
 * @returns {void}
 */
export function renderSnapshots() {
  paint();
}

/**
 * Paint the operation log under the snapshot list.
 *
 * @returns {void}
 */
export function renderOperations() {
  paint();
}

/**
 * Ask for a restore plan and open the MUI dialog.
 *
 * The plan is a dry run. Confirm stays off when the server says the
 * restore is blocked. Open state is `planOpen`; this does not call
 * `showModal`.
 *
 * @param {string} snapshotId Snapshot to review.
 * @returns {Promise<void>}
 */
export async function openSnapshotPlan(snapshotId: string) {
  state.snapshotPlanId = snapshotId;
  lastPlan = null;
  planOpen = true;
  includeSpotifyAnalysis = false;
  resetRestoreParts();
  planStatus = "";
  paint();
  const plan = await postJSON<RestorePlan>("/api/snapshots", {
    action: "plan",
    id: snapshotId,
    include_analysis: false,
  });
  lastPlan = plan;
  paint();
}

/**
 * Show or hide analysis-only Spotify rows in the open restore plan.
 *
 * Posts the same dry run with include_analysis. Nothing is restored.
 *
 * @param include True asks the server to keep those rows in the shown diff.
 * @returns {Promise<void>}
 */
export async function setIncludeSpotifyAnalysis(include: boolean): Promise<void> {
  includeSpotifyAnalysis = include;
  paint();
  if (!planOpen || !state.snapshotPlanId) return;
  const plan = await postJSON<RestorePlan>("/api/snapshots", {
    action: "plan",
    id: state.snapshotPlanId,
    include_analysis: include,
  });
  lastPlan = plan;
  paint();
}

/**
 * Paint the open restore dialog again in the active language.
 *
 * @returns {void}
 */
export function repaintSnapshotPlan() {
  if (planOpen) paint();
}

/**
 * Copy each connected drive's Serato folder into the backup on this computer.
 *
 * The request does not change the library. An unplugged drive is listed
 * and skipped. A failure stays on the drive line. The snapshot list is
 * left in place.
 *
 * @returns {Promise<void>}
 */
export async function backupDriveCrates(): Promise<void> {
  backingDrives = true;
  driveNoteError = "";
  paint();
  try {
    const payload = await postJSON<SnapshotList & { created?: boolean }>("/api/snapshots", { action: "backup-drives" });
    state.driveBackup = driveBackupFrom(payload.drive_backup);
    state.snapshotMessage = payload.created ? "snapshots.drivesSaved" : "snapshots.drivesAlready";
    driveNoteError = "";
    paint();
  } catch (error) {
    state.snapshotMessage = "";
    driveNoteError = failureOf(error).message || t("snapshots.unreadable");
    paint();
  } finally {
    backingDrives = false;
    paint();
  }
}

/**
 * Set the restore dialog status line.
 *
 * @param {string} message Status text.
 * @returns {void}
 */
export function setSnapshotDialogStatus(message: string) {
  planStatus = message;
  paint();
}

/**
 * Close the restore dialog without writing.
 *
 * @returns {void}
 */
function resetRestoreParts(): void {
  restoreDatabase = true;
  restoreDrives = true;
  restoreFrames = true;
  restoreSecrets = false;
}

/**
 * Remember whether the next manual backup should store the saved key.
 *
 * The choice stays after the restore dialog closes. Take reads it.
 *
 * @param include True copies the saved key into that backup.
 * @returns {void}
 */
export function setIncludeSecrets(include: boolean): void {
  includeSecrets = include;
  paint();
}

/**
 * Turn one restore part on or off in the open plan.
 *
 * @param part Database, drive crates, cues and beatgrids, or the saved key.
 * @param on True includes that part when confirm runs.
 * @returns {void}
 */
export function setRestorePart(part: RestorePart, on: boolean): void {
  if (part === "database") restoreDatabase = on;
  else if (part === "drives") restoreDrives = on;
  else if (part === "frames") restoreFrames = on;
  else restoreSecrets = on;
  paint();
}

function secretsAllowed(): boolean {
  const row = state.snapshots.find((item) => item.id === state.snapshotPlanId);
  return row?.contains_secrets === true;
}

function selectedRestoreParts(): string[] {
  const parts: string[] = [];
  if (restoreDatabase) parts.push("database");
  if (restoreDrives) parts.push("drives");
  if (restoreFrames) parts.push("frames");
  if (restoreSecrets && secretsAllowed()) parts.push("secrets");
  return parts;
}

/**
 * Remember whether the open restore note says something was missing.
 *
 * @param missing True when the note is about a gap.
 * @returns {void}
 */
export function setFeedbackMissing(missing: boolean): void {
  feedbackMissing = missing;
  paint();
}

/**
 * Remember the open restore note. Submit sends it.
 *
 * @param note Text the person typed. A saved key is removed on the server.
 * @returns {void}
 */
export function setFeedbackNote(note: string): void {
  feedbackNote = note;
  paint();
}

/**
 * Close the restore question without saving a note.
 *
 * @returns {void}
 */
export function dismissRestoreFeedback(): void {
  feedbackOpen = false;
  feedbackReceiptId = "";
  feedbackNote = "";
  feedbackMissing = false;
  feedbackReceiptSummary = "";
  feedbackStatus = "";
  feedbackBusy = false;
  paint();
}

function openRestoreFeedback(receiptId: string): void {
  feedbackOpen = true;
  feedbackReceiptId = receiptId;
  feedbackNote = "";
  feedbackMissing = false;
  feedbackReceiptSummary = "";
  feedbackStatus = "";
  feedbackBusy = false;
}

/**
 * Load the receipt for the open restore question.
 *
 * The receipt names the parts and the backup. It does not contain the key.
 *
 * @returns {Promise<void>}
 */
export async function viewRestoreReceipt(): Promise<void> {
  if (!feedbackReceiptId) return;
  feedbackBusy = true;
  feedbackStatus = "";
  paint();
  try {
    const receipt = await postJSON<{ parts?: unknown; read_back?: unknown; restored?: unknown }>(
      "/api/snapshots",
      { action: "restore-receipt", id: feedbackReceiptId },
    );
    feedbackReceiptSummary = receiptSummaryText(receipt);
  } catch (error) {
    feedbackStatus = failureOf(error).message;
  } finally {
    feedbackBusy = false;
    paint();
  }
}

/**
 * Save the open restore note on this computer.
 *
 * Dismiss does not call this. The server does not upload the note.
 *
 * @returns {Promise<void>}
 */
export async function submitRestoreFeedback(): Promise<void> {
  if (!feedbackReceiptId) return;
  feedbackBusy = true;
  feedbackStatus = "";
  paint();
  try {
    await postJSON("/api/snapshots", {
      action: "restore-feedback",
      id: feedbackReceiptId,
      missing: feedbackMissing,
      note: feedbackNote,
    });
    dismissRestoreFeedback();
  } catch (error) {
    feedbackStatus = failureOf(error).message;
    feedbackBusy = false;
    paint();
  }
}

export function closePlan(): void {
  planOpen = false;
  includeSpotifyAnalysis = false;
  resetRestoreParts();
  paint();
}

/**
 * Save a manual snapshot and reload the list.
 *
 * @returns {Promise<void>}
 */
export async function takeSnapshot() {
  if (state.seratoRunning) {
    const gate = await confirmFreshCrates();
    if (gate === "cancel") return;
  }
  taking = true;
  paint();
  try {
    const saved = await postJSON<{ session_flush?: { crates_pending_flush?: boolean } }>(
      "/api/snapshots",
      { action: "create", include_secrets: includeSecrets },
    );
    state.snapshotMessage = saved.session_flush?.crates_pending_flush
      ? "sessionFlush.savedMayMiss"
      : "snapshots.saved";
    await loadSnapshots();
  } finally {
    taking = false;
    paint();
  }
}

/**
 * Preview a snapshot prune, then delete it after confirm.
 *
 * A short copy count stays on the status line and does not open confirm.
 *
 * @param snapshotId Manifest id to prune.
 * @returns {Promise<void>}
 */
export async function pruneSnapshot(snapshotId: string) {
  statusOverride = "";
  paint();
  const preview = await postJSON("/api/snapshots", { action: "prune", id: snapshotId });
  if (preview.ok === false) {
    statusOverride = serverMessage(preview, preview.error || t("error.copies_need_more", { n: 2 }));
    paint();
    return;
  }
  const ok = await openConfirm({
    title: t("snapshots.pruneTitle"),
    message: t("snapshots.pruneMessage"),
    confirmLabel: t("snapshots.prune"),
  });
  if (!ok) return;
  await postJSON("/api/snapshots", { action: "prune", id: snapshotId, confirm: true });
  state.snapshotMessage = "snapshots.pruned";
  await loadSnapshots();
}

/**
 * Create one deleted crate as a new crate after confirm.
 *
 * Cancel writes nothing. Confirm posts `restore-crate` and reloads the list.
 * The live crate stays. Audio files and cues inside files are not restored.
 *
 * @param snapshotId Snapshot that still has the crate.
 * @param path Library identity `container/{id}`.
 * @param name Visible name the confirm dialog shows.
 * @returns {Promise<void>}
 */
export async function restoreCrate(snapshotId: string, path: string, name: string): Promise<void> {
  const ok = await openConfirm({
    title: t("snapshots.restoreCrateTitle"),
    message: t("snapshots.restoreCrateMessage", { name }),
    confirmLabel: t("snapshots.restore"),
  });
  if (!ok) return;
  await postJSON("/api/snapshots", {
    action: "restore-crate",
    snapshot_id: snapshotId,
    path,
    confirm: true,
  });
  state.snapshotMessage = "snapshots.crateRestored";
  await loadSnapshots();
}

/**
 * Store a short label, or clear it when the field is blank.
 *
 * Cancel leaves the manifest alone. A new line is refused by the server.
 *
 * @param snapshotId Manifest id.
 * @param current Label already stored, or an empty string.
 * @returns {Promise<void>}
 */
export async function labelSnapshot(snapshotId: string, current: string) {
  const typed = await openCratePrompt({
    title: t("snapshots.labelTitle"),
    value: current,
    confirmLabel: t("snapshots.label"),
    fieldLabel: t("snapshots.label"),
  });
  if (typed === null) return;
  statusOverride = "";
  await postJSON("/api/snapshots", { action: "label", id: snapshotId, label: typed });
  state.snapshotMessage = "snapshots.labelSaved";
  await loadSnapshots();
}

/**
 * Hold a snapshot, or release a hold after confirm.
 *
 * The preview writes nothing. Release is the confirmed path that clears held.
 *
 * @param snapshotId Manifest id.
 * @param held True when the row is already held.
 * @returns {Promise<void>}
 */
export async function holdSnapshot(snapshotId: string, held: boolean) {
  const next = !held;
  statusOverride = "";
  paint();
  const preview = await postJSON("/api/snapshots", {
    action: "hold",
    id: snapshotId,
    held: next,
  });
  if (preview.ok === false) {
    statusOverride = serverMessage(preview, preview.error || t("snapshots.unreadable"));
    paint();
    return;
  }
  const ok = await openConfirm({
    title: t(held ? "snapshots.releaseTitle" : "snapshots.holdTitle"),
    message: t(held ? "snapshots.releaseMessage" : "snapshots.holdMessage"),
    confirmLabel: t(held ? "snapshots.release" : "snapshots.hold"),
  });
  if (!ok) return;
  await postJSON("/api/snapshots", {
    action: "hold",
    id: snapshotId,
    held: next,
    confirm: true,
  });
  state.snapshotMessage = held ? "snapshots.released" : "snapshots.heldSaved";
  await loadSnapshots();
}

/**
 * Pick two snapshot rows and show crate counts.
 *
 * The first click arms the compare. The second, different row posts compare.
 * Nothing is written.
 *
 * @param snapshotId Manifest id of the clicked row.
 * @returns {Promise<void>}
 */
export async function compareSnapshot(snapshotId: string) {
  if (!compareAnchor || compareAnchor === snapshotId) {
    compareAnchor = snapshotId;
    statusOverride = compareAnchor === snapshotId && statusOverride === t("snapshots.comparePick")
      ? t("snapshots.compareSame")
      : t("snapshots.comparePick");
    paint();
    return;
  }
  const base = compareAnchor;
  compareAnchor = "";
  const diff = await postJSON<{
    crates?: { added?: unknown[]; removed?: unknown[]; changed?: unknown[] };
  }>("/api/snapshots", { action: "compare", id: base, other: snapshotId });
  const counts = compareCrateCounts(diff);
  statusOverride = t("snapshots.compareResult", counts);
  paint();
}

type TrashReply = {
  ok?: boolean;
  error?: string;
  code?: string;
  params?: Record<string, string | number>;
};

function trashRefused(preview: TrashReply): boolean {
  if (preview.ok !== false) return false;
  statusOverride = serverMessage(preview, preview.error || t("snapshots.unreadable"));
  paint();
  return true;
}

/**
 * Preview putting one held item back, then write it after confirm.
 *
 * A refused preview stays on the status line. Nothing moves until confirm.
 *
 * @param itemId Trash id from the held list.
 * @returns {Promise<void>}
 */
export async function restoreTrash(itemId: string) {
  statusOverride = "";
  paint();
  const preview = await postJSON<TrashReply>("/api/snapshots", { action: "trash-restore", id: itemId });
  if (trashRefused(preview)) return;
  const ok = await openConfirm({
    title: t("snapshots.trashRestore"),
    message: t("snapshots.trashRestoreConfirm"),
    confirmLabel: t("snapshots.trashRestore"),
  });
  if (!ok) return;
  await postJSON("/api/snapshots", { action: "trash-restore", id: itemId, confirm: true });
  state.snapshotMessage = "snapshots.trashRestored";
  await loadSnapshots();
}

/**
 * Stop the timed removal of one held item.
 *
 * No confirm dialog. The item stays in the trash.
 *
 * @param itemId Trash id from the held list.
 * @returns {Promise<void>}
 */
export async function cancelTrash(itemId: string) {
  statusOverride = "";
  paint();
  await postJSON("/api/snapshots", { action: "trash-cancel", id: itemId });
  state.snapshotMessage = "snapshots.trashPurgeCancelled";
  await loadSnapshots();
}

/**
 * Preview a permanent delete, then delete after confirm.
 *
 * The server refuses this before the restore window ends, and when another
 * DJ app still uses the file. A refused preview stays on the status line.
 *
 * @param itemId Trash id from the held list.
 * @returns {Promise<void>}
 */
export async function purgeTrash(itemId: string) {
  statusOverride = "";
  paint();
  const preview = await postJSON<TrashReply>("/api/snapshots", { action: "trash-purge", id: itemId });
  if (trashRefused(preview)) return;
  const ok = await openConfirm({
    title: t("snapshots.trashPurge"),
    message: t("snapshots.trashDue"),
    confirmLabel: t("snapshots.trashPurge"),
  });
  if (!ok) return;
  await postJSON("/api/snapshots", { action: "trash-purge", id: itemId, confirm: true });
  state.snapshotMessage = "snapshots.trashPurged";
  await loadSnapshots();
}

/**
 * Confirm the open restore after the dry run.
 *
 * The default keeps crates and tracks added after the snapshot and omits
 * the exact fields. Exact rewind posts those fields. A backup with no
 * shared tracks posts overlap_confirm only after the second confirm.
 * Undo stays the existing exact put-back and does not send a restore mode.
 *
 * @param exact True when the person chose exact rewind.
 * @param overlapConfirm True when a backup with no shared tracks was confirmed again.
 * @returns {Promise<void>}
 */
export async function confirmSnapshotRestore(exact = false, overlapConfirm = false) {
  confirming = true;
  planStatus = "";
  paint();
  try {
    const undoing = state.snapshotUndo && state.snapshotUndo.restore_id === state.snapshotPlanId;
    if (undoing) {
      const result = await postJSON<RestorePlan>("/api/snapshots", { action: "undo", confirm: true });
      const skipped = result.crates_skipped || [];
      closePlan();
      state.snapshotMessage = skipped.length ? "" : "snapshots.restored";
      await loadSnapshots();
      await reloadLibrary();
      if (skipped.length) {
        const names = skipped.map((item) => item.name || item.path || t("plan.item")).join(", ");
        statusOverride = t("snapshots.skippedCrates", { count: skipped.length, names });
        paint();
      }
      return;
    }
    const parts = selectedRestoreParts();
    if (parts.length === 0) {
      planStatus = t("snapshots.choosePart");
      confirming = false;
      paint();
      return;
    }
    const body: Record<string, unknown> = {
      kind: "snapshot_restore",
      id: state.snapshotPlanId,
      confirm: true,
      parts,
    };
    if (exact) {
      body.restore_mode = "exact";
      body.exact_confirm = true;
    }
    if (overlapConfirm) body.overlap_confirm = true;
    const result = await startJob(body);
    if (isQueuedWrite(result)) {
      statusOverride = t("gigLock.queued");
      setNotice(t("gigLock.queued"));
      closePlan();
      return;
    }
    const job = result as Job;
    if (job.state === "failed" || job.state === "cancelled") {
      planStatus = toastText(job);
      confirming = false;
      await loadOperations();
      paint();
      return;
    }
    const skipped = job.errors;
    const receiptId = typeof job.receipt_id === "string" ? job.receipt_id : "";
    closePlan();
    if (receiptId) openRestoreFeedback(receiptId);
    state.snapshotMessage = skipped.length ? "" : "snapshots.restored";
    await loadSnapshots();
    await reloadLibrary();
    if (skipped.length) {
      const names = skipped.join(", ");
      statusOverride = t("snapshots.skippedCrates", { count: skipped.length, names });
      paint();
    }
  } catch (error) {
    planStatus = failureOf(error).message;
    confirming = false;
    await loadOperations();
    paint();
  } finally {
    confirming = false;
    paint();
  }
}
