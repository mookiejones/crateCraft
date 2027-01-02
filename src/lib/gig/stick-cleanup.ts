/**
 * Stick clutter cleanup.
 *
 * GET /api/stick-cleanup lists files. POST preview lists again. Cleanup
 * stays off until the checkbox is on. Delete asks first and sends the
 * listed fingerprint. The stick check itself stays read-only.
 */

import { failureOf, postJSON, readJSON } from "../api";
import { el } from "../dom";
import { t } from "../i18n";
import { setNotice } from "../ui/notice-store";
import { openConfirm } from "../ui/shared-dialog";

export interface StickCleanupFile {
  name?: string;
  rel?: string;
  size?: number;
}

export interface StickCleanupPlan {
  preview?: boolean;
  written?: boolean;
  cleanup?: boolean;
  files?: StickCleanupFile[];
  count?: number;
  fingerprint?: string;
  snapshot_id?: string;
  stick?: string;
  error?: string;
}

let token = 0;
let last: StickCleanupPlan | null = null;
let listed = false;

/**
 * Attach stick cleanup controls.
 *
 * Called once at startup. A later call is a no-op. The checkbox starts off.
 *
 * @returns {void}
 */
export function wireStickCleanup(): void {
  const panel = el("stick-panel");
  if (panel.dataset.stickCleanupWired === "true") return;
  panel.dataset.stickCleanupWired = "true";
  el("stick-cleanup-opt").checked = false;
  el("stick-cleanup-opt").addEventListener("change", () => {
    paintCleanup();
  });
  el("stick-cleanup-list").addEventListener("click", () => {
    void listCleanup();
  });
  el("stick-cleanup-delete").addEventListener("click", () => {
    void deleteCleanup();
  });
  el("stick-cleanup-undo").addEventListener("click", () => {
    void undoCleanup();
  });
  el("stick-drive").addEventListener("change", () => {
    listed = false;
    last = null;
    el("stick-cleanup-status").textContent = "";
    el("stick-cleanup-files").replaceChildren();
    paintCleanup();
  });
  paintCleanup();
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountStickCleanup(): void {
  token += 1;
  last = null;
  listed = false;
}

/**
 * Paint the last cleanup list in the active language.
 *
 * @returns {void}
 */
export function repaintStickCleanup(): void {
  paintCleanup();
}

async function listCleanup(): Promise<void> {
  const drive = el("stick-drive").value.trim();
  if (!drive) {
    last = null;
    listed = false;
    el("stick-cleanup-status").textContent = t("stick.cleanupNeedDrive");
    paintCleanup();
    return;
  }
  const mine = ++token;
  try {
    const plan = await postJSON<StickCleanupPlan>("/api/stick-cleanup", {
      action: "preview",
      drive,
      cleanup: el("stick-cleanup-opt").checked,
    });
    if (mine !== token) return;
    last = plan;
    listed = true;
    el("stick-cleanup-status").textContent = t("stick.cleanupListed", {
      count: (plan.files ?? []).length,
    });
    paintCleanup();
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("stick.cleanupUnreachable"));
  }
}

async function deleteCleanup(): Promise<void> {
  const drive = el("stick-drive").value.trim();
  if (!el("stick-cleanup-opt").checked) {
    el("stick-cleanup-status").textContent = t("stick.cleanupOff");
    return;
  }
  if (!listed || last == null) {
    el("stick-cleanup-status").textContent = t("stick.cleanupNeedList");
    return;
  }
  const files = last.files ?? [];
  const names = files.map((row) => row.rel || row.name || "").filter(Boolean);
  const confirmed = await openConfirm({
    title: t("stick.cleanupDeleteTitle"),
    message: t("stick.cleanupDeleteAsk", { count: names.length, files: names.join(", ") }),
    confirmLabel: t("stick.cleanupDelete"),
    confirmTip: "tooltip.stickCleanupDelete",
  });
  if (!confirmed) {
    el("stick-cleanup-status").textContent = t("stick.cleanupCancelled");
    return;
  }
  const mine = ++token;
  try {
    const written = await postJSON<StickCleanupPlan>("/api/stick-cleanup", {
      action: "apply",
      drive,
      cleanup: true,
      confirm: true,
      fingerprint: last.fingerprint || "",
    });
    if (mine !== token) return;
    last = {
      ...written,
      files: [],
    };
    if (written.snapshot_id) last.snapshot_id = written.snapshot_id;
    else delete last.snapshot_id;
    listed = false;
    el("stick-cleanup-status").textContent = written.written
      ? t("stick.cleanupDeleted", { count: files.length })
      : t("stick.cleanupEmpty");
    paintCleanup();
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("stick.cleanupUnreachable"));
  }
}

async function undoCleanup(): Promise<void> {
  const drive = el("stick-drive").value.trim();
  const snapshot = last?.snapshot_id || "";
  if (!drive || !snapshot) {
    el("stick-cleanup-status").textContent = t("stick.cleanupUndoMissing");
    return;
  }
  const confirmed = await openConfirm({
    title: t("stick.cleanupUndoTitle"),
    message: t("stick.cleanupUndoAsk"),
    confirmLabel: t("stick.cleanupUndo"),
    confirmTip: "tooltip.stickCleanupUndo",
  });
  if (!confirmed) return;
  const mine = ++token;
  try {
    const restored = await postJSON<StickCleanupPlan>("/api/stick-cleanup", {
      action: "undo",
      drive,
      snapshot_id: snapshot,
      confirm: true,
    });
    if (mine !== token) return;
    last = {
      ...restored,
      files: [],
    };
    listed = false;
    el("stick-cleanup-files").replaceChildren();
    el("stick-cleanup-status").textContent = t("stick.cleanupUndone");
    paintCleanup();
  } catch (error) {
    if (mine !== token) return;
    fail(failureOf(error).message || t("stick.cleanupUnreachable"));
  }
}

function paintCleanup(): void {
  const opt = el("stick-cleanup-opt");
  const files = last?.files ?? [];
  const list = el("stick-cleanup-files");
  list.replaceChildren();
  if (listed) {
    if (!files.length) {
      const empty = document.createElement("li");
      empty.textContent = t("stick.cleanupEmpty");
      list.append(empty);
    } else {
      for (const row of files) {
        const item = document.createElement("li");
        item.textContent = row.rel || row.name || "";
        list.append(item);
      }
    }
  }
  el("stick-cleanup-delete").disabled = !opt.checked || !listed || files.length === 0;
  el("stick-cleanup-undo").disabled = !(last?.snapshot_id);
}

function fail(message: string): void {
  el("stick-cleanup-status").textContent = message;
  setNotice(message, "error");
}

/**
 * Read a cleanup listing. Used by tests that stub fetch.
 *
 * @param drive Stick path.
 * @returns The listing.
 */
export async function fetchStickCleanup(drive: string): Promise<StickCleanupPlan> {
  const response = await fetch(`/api/stick-cleanup?drive=${encodeURIComponent(drive)}`);
  return readJSON<StickCleanupPlan>(response);
}
