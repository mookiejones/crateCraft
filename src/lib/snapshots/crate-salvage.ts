/**
 * Salvage a damaged database V2 or crate (#546).
 *
 * GET is read-only. POST preview does not write. Apply and undo write
 * only when confirm is true.
 */

import { postJSON, readJSON, type ApiFailure } from "../api";
import type { ErrorBody } from "../api-types";
import { serverMessage, t } from "../i18n";

export interface SalvageRecord {
  path: string;
  source: string;
  title?: string;
  artist?: string;
  album?: string;
  bpm?: string;
  type?: string;
  serato_missing?: boolean;
}

export interface SalvageGap {
  name: string;
}

export interface SalvageReport {
  path?: string;
  kind?: string;
  readable?: SalvageRecord[];
  unreadable?: SalvageGap[];
  filled?: SalvageRecord[];
  sha256?: string;
  preview: boolean;
  written: boolean;
  snapshot_id?: string;
  message?: string;
  code?: string;
  restored?: boolean;
}

/**
 * Analyze one file. Nothing is written.
 *
 * @param path File inside a `_Serato_` folder.
 * @returns Readable records, gaps, and any backup fill.
 */
export async function fetchSalvage(path: string): Promise<SalvageReport> {
  const query = new URLSearchParams({ path });
  const response = await fetch(`/api/crate-salvage?${query.toString()}`);
  const payload = await readJSON<SalvageReport & ErrorBody>(response).catch((): SalvageReport & ErrorBody => ({
    preview: false,
    written: false,
  }));
  if (!response.ok) {
    const error = new Error(serverMessage(payload, t("error.requestFailed"))) as ApiFailure;
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

/**
 * Preview, replace, or undo one salvage.
 *
 * @param body Action fields. `confirm` true is what replaces or restores.
 * @returns The report.
 */
export async function postSalvage(body: {
  action: "preview" | "apply" | "undo";
  path?: string;
  confirm?: boolean;
  snapshot_id?: string;
}): Promise<SalvageReport> {
  return await postJSON<SalvageReport>("/api/crate-salvage", body);
}
