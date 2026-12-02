/**
 * Backup laptop (#519).
 *
 * GET /api/laptop-sync is a preview. POST copies only when confirm is true.
 */

import { postJSON, failureOf } from "../api";
import type { LaptopSyncReport } from "../api-types";
import { serverMessage, t } from "../i18n";
import { state } from "../state";
import type { LaptopSyncDirection } from "./laptop-sync-view";

export type { LaptopSyncDirection } from "./laptop-sync-view";

/**
 * Read the preview. Nothing is written.
 *
 * @param drive Backup-role drive.
 * @param direction to-drive or to-mac.
 * @returns The plan, including free space on the drive and this Mac.
 */
export async function fetchLaptopSync(drive: string, direction: LaptopSyncDirection): Promise<LaptopSyncReport> {
  const params = new URLSearchParams({
    drive,
    direction,
    space: state.space,
  });
  const response = await fetch(`/api/laptop-sync?${params.toString()}`);
  const payload = await response.json() as LaptopSyncReport;
  if (!response.ok) throw new Error(serverMessage(payload, t("laptopSync.noSpace")));
  return payload;
}

/**
 * POST one shuttle action.
 *
 * @param action preview, to-drive, to-mac, or undo.
 * @param drive Backup-role drive.
 * @param confirm True performs a copy or an undo.
 * @param verify True reads each copy back.
 * @param fingerprint Preview fingerprint. Required for a copy.
 * @param snapshotId Undo id from the backup Mac copy.
 * @returns The report.
 */
export async function postLaptopSync(
  action: "preview" | "to-drive" | "to-mac" | "undo",
  drive: string,
  confirm: boolean,
  verify: boolean,
  fingerprint = "",
  snapshotId = "",
): Promise<LaptopSyncReport> {
  try {
    return await postJSON<LaptopSyncReport>("/api/laptop-sync", {
      action,
      drive,
      direction: action === "to-mac" ? "to-mac" : "to-drive",
      space: state.space,
      confirm,
      verify,
      fingerprint,
      snapshot_id: snapshotId,
    });
  } catch (caught) {
    const failure = failureOf(caught);
    throw new Error(serverMessage(failure.payload, failure.message));
  }
}
