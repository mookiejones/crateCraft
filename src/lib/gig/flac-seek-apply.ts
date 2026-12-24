/**
 * Preview, confirm, write, and undo FLAC seek tables.
 *
 * The page engine registers reload and busy. This file does not import
 * that engine, so the mount cycle stays one way.
 */

import { failureOf, postJSON } from "../api";
import type { FlacSeekWrite } from "../api-types";
import { bridge } from "../bridge";
import { el } from "../dom";
import { t } from "../i18n";
import { state } from "../state";
import { setNotice } from "../ui/notice-store";
import { openConfirm } from "../ui/shared-dialog";

let applying = false;
let lastSnapshot: string | null = null;
let reloadFlacSeek: () => Promise<void> = async () => {};
let markBusy: (busy: boolean) => void = () => {};

/**
 * Register the check that runs after a seek-table write.
 *
 * @param reload Loads the open scope again.
 * @returns {void}
 */
export function onFlacSeekReload(reload: () => Promise<void>): void {
  reloadFlacSeek = reload;
}

/**
 * Register the busy flag the buttons read.
 *
 * @param mark Sets whether a write is in progress.
 * @returns {void}
 */
export function onFlacSeekBusy(mark: (busy: boolean) => void): void {
  markBusy = mark;
}

/**
 * Remember the snapshot from the last successful write.
 *
 * @returns Snapshot id, or null.
 */
export function flacSeekSnapshot(): string | null {
  return lastSnapshot;
}

function body(action: string, confirm: boolean): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    action,
    space: state.space,
    crate: state.activeCrate === "all" ? "all" : state.activeCrate,
    confirm,
  };
  return payload;
}

/**
 * Preview the write, then apply after confirm.
 *
 * @returns {Promise<void>}
 */
export async function applyFlacSeek(): Promise<void> {
  if (applying) return;
  applying = true;
  markBusy(true);
  try {
    const plan = await postJSON<FlacSeekWrite>("/api/flac-seek", body("preview", false));
    const writable = Array.isArray(plan.writable) ? plan.writable : [];
    const count = writable.length;
    const files = writable.map((row) => row.rel || row.file).join(", ");
    const ok = await openConfirm({
      title: t("flacseek.confirmTitle"),
      message: t("flacseek.confirm", { count, files }),
      confirmLabel: t("flacseek.apply"),
    });
    if (!ok) return;
    const written = await postJSON<FlacSeekWrite>("/api/flac-seek", {
      ...body("apply", true),
      files: writable.map((row) => ({
        id: row.id,
        file: row.file,
        rel: row.rel || row.file,
        fingerprint: row.fingerprint,
      })),
    });
    lastSnapshot = typeof written.snapshot_id === "string" ? written.snapshot_id : null;
    await reloadFlacSeek();
    const message = t("flacseek.written", { count: written.count ?? count });
    el("flacseek-status").textContent = message;
    setNotice(message);
  } catch (error) {
    if (failureOf(error).status === 409) {
      bridge.lockDown(error);
    }
    el("flacseek-status").textContent = failureOf(error).message;
  } finally {
    applying = false;
    markBusy(false);
  }
}

/**
 * Undo the last seek-table write after confirm.
 *
 * @returns {Promise<void>}
 */
export async function undoFlacSeek(): Promise<void> {
  if (applying || !lastSnapshot) return;
  applying = true;
  markBusy(true);
  try {
    const ok = await openConfirm({
      title: t("flacseek.undoTitle"),
      message: t("flacseek.undoConfirm"),
      confirmLabel: t("flacseek.undo"),
    });
    if (!ok) return;
    await postJSON("/api/flac-seek", {
      action: "undo",
      confirm: true,
      snapshot_id: lastSnapshot,
    });
    lastSnapshot = null;
    await reloadFlacSeek();
    const message = t("flacseek.undone");
    el("flacseek-status").textContent = message;
    setNotice(message);
  } catch (error) {
    if (failureOf(error).status === 409) {
      bridge.lockDown(error);
    }
    el("flacseek-status").textContent = failureOf(error).message;
  } finally {
    applying = false;
    markBusy(false);
  }
}
