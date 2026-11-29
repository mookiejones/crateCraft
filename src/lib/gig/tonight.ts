/**
 * One-button tonight crates on Gig Ready (#429).
 *
 * POST /api/tonight preview, then create with confirm true, builds Newest
 * adds, Most played, and by-decade crates under `_crateCraft generated` /
 * `Tonight`. Re-run replaces only that Tonight folder. Undo asks whether a
 * preimage still matches, then restores it with confirm true. Serato must
 * be quit.
 */

import { failureOf, postJSON } from "../api";
import type { TonightPlan } from "../api-types";
import { bridge } from "../bridge";
import { isQueuedWrite } from "../crates/queue-notice";
import { el } from "../dom";
import { t } from "../i18n";
import { state } from "../state";
import { openConfirm } from "../ui/shared-dialog";

let busy = false;

function setBusy(active: boolean, status: string): void {
  busy = active;
  for (const id of ["tonight-build", "tonight-undo"] as const) {
    const button = el(id);
    button.disabled = active;
    button.setAttribute("aria-busy", active ? "true" : "false");
  }
  if (status) el("gig-status").textContent = status;
}

/**
 * Preview then create tonight crates under the generated folder.
 *
 * Confirm uses the shared MUI dialog. Serato must be quit.
 *
 * @returns {Promise<void>}
 */
export async function buildTonightCrates(): Promise<void> {
  if (busy) return;
  setBusy(true, t("gig.tonightBusy"));
  try {
    const preview = await postJSON<TonightPlan>("/api/tonight", {
      action: "preview",
      space: state.space,
    });
    if (isQueuedWrite(preview)) {
      el("gig-status").textContent = t("gigLock.queued");
      return;
    }
    const children = preview.children ?? [];
    const crateCount = children.length;
    if (!crateCount) {
      el("gig-status").textContent = t("gig.tonightEmpty");
      return;
    }
    const folder = String(preview.folder || "_crateCraft generated");
    const tonight = String(preview.tonight || "Tonight");
    if (!(await openConfirm({
      title: t("gig.tonight"),
      message: t("gig.tonightConfirm", { count: crateCount, folder, tonight }),
      confirmLabel: t("gig.tonight"),
    }))) {
      el("gig-status").textContent = "";
      return;
    }
    const created = await postJSON<TonightPlan>("/api/tonight", {
      action: "create",
      confirm: true,
      space: state.space,
    });
    if (isQueuedWrite(created)) {
      el("gig-status").textContent = t("gigLock.queued");
      return;
    }
    if (!created.written) {
      el("gig-status").textContent = t("gig.tonightEmpty");
      return;
    }
    await bridge.reloadLibrary();
    el("gig-status").textContent = created.warning || t("gig.tonightWritten", {
      folder: String(created.folder || folder),
      tonight: String(created.tonight || tonight),
      count: created.children?.length ?? crateCount,
    });
  } catch (error) {
    if (failureOf(error).status === 409) {
      bridge.lockDown(error);
      return;
    }
    el("gig-status").textContent = failureOf(error).message;
  } finally {
    setBusy(false, "");
  }
}

/**
 * Undo the last tonight write when its snapshot still matches.
 *
 * A probe without confirm does not write. Confirm uses the shared dialog,
 * then posts undo with confirm true.
 *
 * @returns {Promise<void>}
 */
export async function undoTonightCrates(): Promise<void> {
  if (busy) return;
  setBusy(true, t("gig.tonightUndoing"));
  try {
    const probe = await postJSON<TonightPlan>("/api/tonight", {
      action: "undo",
      space: state.space,
    });
    if (isQueuedWrite(probe)) {
      el("gig-status").textContent = t("gigLock.queued");
      return;
    }
    const snapshotId = probe.snapshot_id;
    if (!snapshotId) {
      el("gig-status").textContent = t("gig.tonightUndoNone");
      return;
    }
    if (!(await openConfirm({
      title: t("gig.tonightUndo"),
      message: t("gig.tonightUndoConfirm"),
      confirmLabel: t("gig.tonightUndo"),
    }))) {
      el("gig-status").textContent = "";
      return;
    }
    const undone = await postJSON<TonightPlan>("/api/tonight", {
      action: "undo",
      confirm: true,
      snapshot_id: snapshotId,
      space: state.space,
    });
    if (isQueuedWrite(undone)) {
      el("gig-status").textContent = t("gigLock.queued");
      return;
    }
    await bridge.reloadLibrary();
    el("gig-status").textContent = t("gig.tonightUndone");
  } catch (error) {
    const failed = failureOf(error);
    if (failed.status === 409 && failed.payload?.serato) {
      bridge.lockDown(error);
      return;
    }
    el("gig-status").textContent = failed.message;
  } finally {
    setBusy(false, "");
  }
}
