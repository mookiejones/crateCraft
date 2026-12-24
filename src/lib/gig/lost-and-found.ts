/**
 * Lost-and-found text file on the gig USB (#378).
 *
 * GET /api/lost-and-found lists connected drives and does not open the
 * library. Preview is read-only. The file is written only when the DJ
 * opts in and has entered contact text. An existing file stays until
 * confirm. The library and the export databases are not written.
 */

import { postJSON, readJSON } from "../api";
import { el } from "../dom";
import { serverMessage, t } from "../i18n";
import { openConfirm } from "../ui/shared-dialog";
import { setNotice } from "../ui/notice-store";

interface DriveRow {
  key: string;
  name: string;
  root: string;
  role: string;
}

interface Listing {
  connected: DriveRow[];
  file_name?: string;
}

interface Plan {
  preview?: boolean;
  written?: boolean;
  opt_in?: boolean;
  exists?: boolean;
  would_write?: boolean;
  file_name?: string;
  text?: string;
  fingerprint?: string;
  snapshot_id?: string;
  stick?: string;
  error?: string;
  code?: string;
}

let token = 0;
let listing: Listing | null = null;
let busy = false;
let lastSnapshot = "";
let lastFingerprint = "";

/**
 * Attach lost-and-found controls on Ready.
 *
 * @returns {void}
 */
export function wireLostAndFound(): void {
  const panel = el("lost-found-panel");
  if (panel.dataset.lostFoundWired === "true") return;
  panel.dataset.lostFoundWired = "true";
  el("lost-found-preview").addEventListener("click", () => {
    void previewFile();
  });
  el("lost-found-apply").addEventListener("click", () => {
    void applyFile();
  });
  el("lost-found-undo").addEventListener("click", () => {
    void undoFile();
  });
}

/**
 * Drop a late reply after a test replaces the page.
 *
 * @returns {void}
 */
export function unmountLostAndFound(): void {
  token += 1;
  listing = null;
  busy = false;
  lastSnapshot = "";
  lastFingerprint = "";
}

/**
 * Load connected sticks. Nothing is written.
 *
 * @returns {Promise<void>}
 */
export async function loadLostAndFound(): Promise<void> {
  const mine = ++token;
  el("lost-found-panel").setAttribute("aria-busy", "true");
  try {
    const response = await fetch("/api/lost-and-found");
    if (mine !== token) return;
    const payload = await readJSON<Listing & { error?: string; code?: string }>(response).catch((): null => null);
    if (mine !== token) return;
    if (!response.ok || payload === null) {
      fail(serverMessage(payload, t("lostFound.unreachable")));
      return;
    }
    listing = {
      connected: Array.isArray(payload.connected) ? payload.connected : [],
    };
    if (typeof payload.file_name === "string") listing.file_name = payload.file_name;
    paint();
  } catch {
    if (mine !== token) return;
    fail(t("lostFound.unreachable"));
  } finally {
    if (mine !== token) return;
    el("lost-found-panel").setAttribute("aria-busy", "false");
    paintLocks();
  }
}

/**
 * Repaint labels after a language change.
 *
 * @returns {void}
 */
export function repaintLostAndFound(): void {
  paint();
  paintLocks();
}

function paint(): void {
  const sticks = (listing?.connected ?? []).filter((row) => row.role === "gig" || row.role === "backup");
  const stick = el("lost-found-stick");
  const keepStick = stick.value;
  stick.replaceChildren();
  for (const row of sticks) {
    const option = document.createElement("option");
    option.value = row.root || row.key;
    option.textContent = row.name || row.key;
    stick.append(option);
  }
  if (keepStick && [...stick.options].some((option) => option.value === keepStick)) stick.value = keepStick;
  if (!sticks.length) el("lost-found-status").textContent = t("lostFound.noStick");
}

function paintLocks(): void {
  el("lost-found-preview").disabled = busy;
  el("lost-found-apply").disabled = busy;
  el("lost-found-undo").disabled = busy || !lastSnapshot;
}

function fail(message: string): void {
  el("lost-found-status").textContent = message;
  setNotice(message, "error");
}

function draft(): {
  stick: string;
  opt_in: boolean;
  name: string;
  phone: string;
  other: string;
} {
  return {
    stick: el("lost-found-stick").value,
    opt_in: el("lost-found-opt-in").checked,
    name: el("lost-found-name").value,
    phone: el("lost-found-phone").value,
    other: el("lost-found-other").value,
  };
}

function paintReport(plan: Plan): void {
  const report = el("lost-found-report");
  const lines: string[] = [];
  if (plan.file_name) lines.push(plan.file_name);
  if (plan.exists) lines.push(t("lostFound.exists"));
  if (plan.text) lines.push(plan.text.trim());
  if (!plan.would_write) lines.push(t("lostFound.optOut"));
  report.textContent = lines.join("\n");
}

async function previewFile(): Promise<void> {
  const body = draft();
  if (!body.stick) {
    fail(t("lostFound.noStick"));
    return;
  }
  busy = true;
  paintLocks();
  try {
    const plan = await postJSON<Plan>("/api/lost-and-found", { action: "preview", ...body });
    lastFingerprint = plan.fingerprint || "";
    paintReport(plan);
    el("lost-found-status").textContent = t("lostFound.previewed");
  } catch (error) {
    fail(error instanceof Error ? error.message : t("lostFound.unreachable"));
  } finally {
    busy = false;
    paintLocks();
  }
}

async function applyFile(): Promise<void> {
  const body = draft();
  if (!body.stick) {
    fail(t("lostFound.noStick"));
    return;
  }
  if (!body.opt_in) {
    el("lost-found-status").textContent = t("lostFound.optOut");
    paintReport({ would_write: false, exists: false });
    return;
  }
  if (!body.name.trim() && !body.phone.trim() && !body.other.trim()) {
    fail(t("lostFound.needContact"));
    return;
  }
  busy = true;
  paintLocks();
  try {
    let plan = await postJSON<Plan>("/api/lost-and-found", { action: "preview", ...body });
    lastFingerprint = plan.fingerprint || "";
    paintReport(plan);
    const stickName = el("lost-found-stick").selectedOptions[0]?.textContent || body.stick;
    const confirmed = await openConfirm({
      title: t("lostFound.applyTitle"),
      message: t("lostFound.applyConfirm", { stick: stickName }),
      confirmLabel: t("lostFound.apply"),
    });
    if (!confirmed) {
      el("lost-found-status").textContent = t("lostFound.cancelled");
      return;
    }
    let overwrite = false;
    if (plan.exists) {
      overwrite = await openConfirm({
        title: t("lostFound.replaceTitle"),
        message: t("lostFound.replaceAsk"),
        confirmLabel: t("lostFound.replaceConfirm"),
      });
      if (!overwrite) {
        el("lost-found-status").textContent = t("lostFound.kept");
        return;
      }
      plan = await postJSON<Plan>("/api/lost-and-found", { action: "preview", ...body });
      lastFingerprint = plan.fingerprint || "";
    }
    const written = await postJSON<Plan>("/api/lost-and-found", {
      action: "apply",
      confirm: true,
      confirm_overwrite: overwrite,
      fingerprint: lastFingerprint,
      ...body,
    });
    lastSnapshot = written.snapshot_id || "";
    paintReport(written);
    el("lost-found-status").textContent = written.written ? t("lostFound.applied") : t("lostFound.optOut");
  } catch (error) {
    fail(error instanceof Error ? error.message : t("lostFound.unreachable"));
  } finally {
    busy = false;
    paintLocks();
  }
}

async function undoFile(): Promise<void> {
  const stick = el("lost-found-stick").value;
  if (!stick || !lastSnapshot) {
    el("lost-found-status").textContent = t("lostFound.undoNone");
    return;
  }
  const confirmed = await openConfirm({
    title: t("lostFound.undoTitle"),
    message: t("lostFound.undoConfirm"),
    confirmLabel: t("lostFound.undo"),
  });
  if (!confirmed) return;
  busy = true;
  paintLocks();
  try {
    await postJSON("/api/lost-and-found", {
      action: "undo",
      stick,
      snapshot_id: lastSnapshot,
      confirm: true,
    });
    lastSnapshot = "";
    el("lost-found-status").textContent = t("lostFound.undone");
  } catch (error) {
    fail(error instanceof Error ? error.message : t("lostFound.unreachable"));
  } finally {
    busy = false;
    paintLocks();
  }
}
