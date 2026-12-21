/**
 * rekordbox stick snapshot API (#580).
 *
 * GET /api/stick-rekordbox is read-only. POST snapshot copies the four
 * databases beside settings. Restore writes the stick only after confirm.
 */

import { postJSON, readJSON, type ApiFailure } from "../api";
import type { ErrorBody, StickRekordboxReport } from "../api-types";
import { serverMessage, t } from "../i18n";
import type { StickRekordboxSource } from "./stick-rekordbox-view";

/**
 * Read stick database status. Does not write.
 *
 * @param drive Volume root.
 * @returns Status body.
 */
export async function fetchStickRekordbox(drive: string): Promise<StickRekordboxReport> {
  const params = new URLSearchParams({ drive: drive.trim() });
  const response = await fetch(`/api/stick-rekordbox?${params.toString()}`);
  const payload = await readJSON<StickRekordboxReport & ErrorBody>(response).catch(
    (): StickRekordboxReport & ErrorBody => ({}),
  );
  if (!response.ok) {
    const error = new Error(serverMessage(payload, t("stickRekordbox.unreadable"))) as ApiFailure;
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

/**
 * POST one stick-rekordbox action.
 *
 * @param body Action payload.
 * @returns Action result.
 */
export async function postStickRekordbox(
  body: Record<string, unknown>,
): Promise<StickRekordboxReport> {
  return await postJSON<StickRekordboxReport>("/api/stick-rekordbox", body);
}

/**
 * Restore source the DJ picked. Snapshot is the default.
 *
 * @param value Radio value.
 * @returns snapshot or premerge.
 */
export function stickRekordboxSource(value: string): StickRekordboxSource {
  return value === "premerge" ? "premerge" : "snapshot";
}
