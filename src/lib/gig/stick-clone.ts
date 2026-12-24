/**
 * Stick clone API (#644).
 *
 * GET /api/stick-clone is read-only. POST clone or copy with confirm writes
 * the target USB only. The source stick is never written.
 */

import { postJSON, readJSON, type ApiFailure } from "../api";
import type { ErrorBody, StickCloneReport } from "../api-types";
import { serverMessage, t } from "../i18n";
import type { StickCloneMode } from "./stick-clone-view";

export type { StickCloneMode } from "./stick-clone-view";

async function getStickClone(source: string, dest?: string): Promise<StickCloneReport> {
  const params = new URLSearchParams({ source: source.trim() });
  if (dest && dest.trim()) params.set("dest", dest.trim());
  const response = await fetch(`/api/stick-clone?${params.toString()}`);
  const payload = await readJSON<StickCloneReport & ErrorBody>(response).catch(
    (): StickCloneReport & ErrorBody => ({}),
  );
  if (!response.ok) {
    const error = new Error(serverMessage(payload, t("musicMirror.unreadable"))) as ApiFailure;
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

/**
 * Crates and playlists on the source stick.
 */
export async function fetchStickCloneListing(source: string): Promise<StickCloneReport> {
  return await getStickClone(source);
}

/**
 * Read-only clone plan.
 */
export async function fetchStickClonePreview(
  source: string,
  dest: string,
): Promise<StickCloneReport> {
  return await getStickClone(source, dest);
}

/**
 * POST one stick-clone action.
 */
export async function postStickClone(body: {
  action: "preview" | "clone" | "copy" | "undo";
  source?: string;
  dest: string;
  mode?: StickCloneMode;
  crates?: string[];
  playlists?: string[];
  confirm: boolean;
  confirm_different?: boolean;
  confirm_extra?: boolean;
  fingerprint?: string;
  snapshot_id?: string;
}): Promise<StickCloneReport> {
  return await postJSON<StickCloneReport>("/api/stick-clone", body);
}
