/**
 * Ask to quit Serato before a backup, export, or readiness check.
 *
 * Serato writes new crates and deletions into `_Serato_` when it quits.
 * The prompt is advisory. Continuing still runs the read, and the result
 * says today's crates may be missing. Cancelling leaves the read unrun
 * so it can be started again after Serato quits.
 */

import type { SessionFlush } from "./api-types";
import { t } from "./i18n";
import { state } from "./state";
import { refreshStatus } from "./ui/status-poll";
import { openConfirm } from "./ui/shared-dialog";
import { mountSharedDialogs } from "./ui/shared-dialog-mount";

export type FlushGate = "fresh" | "stale" | "cancel";

/**
 * Prompt when Serato DJ is running.
 *
 * A quit that the status poll has already seen skips the prompt. While
 * Serato is still open, Cancel returns `cancel` and Continue returns
 * `stale`.
 *
 * @returns Whether the read should run, and whether it may miss crates.
 */
export async function confirmFreshCrates(): Promise<FlushGate> {
  if (!state.seratoRunning) return "fresh";
  await refreshStatus();
  if (!state.seratoRunning) return "fresh";
  mountSharedDialogs();
  const ok = await openConfirm({
    title: t("sessionFlush.title"),
    message: t("sessionFlush.message"),
    confirmLabel: t("sessionFlush.continue"),
    cancelLabel: t("sessionFlush.wait"),
    confirmTip: "tooltip.sessionFlushContinue",
    cancelTip: "tooltip.sessionFlushWait",
  });
  return ok ? "stale" : "cancel";
}

/**
 * Sentence for a result taken while Serato was open.
 *
 * @param flush Field from the read that just finished.
 * @returns The may-miss sentence, or empty when Serato was quit.
 */
export function flushNote(flush: SessionFlush | null | undefined): string {
  if (!flush?.crates_pending_flush) return "";
  return t("sessionFlush.mayMiss");
}
