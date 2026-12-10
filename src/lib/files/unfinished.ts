/**
 * Unfinished file writes: the list above the Files toolbar.
 *
 * GET /api/files?unfinished=1 is read-only. Retry and Restore post
 * /api/files with confirm. Restore sends overwrite only after the server
 * refuses a later library change.
 */

import { failureOf, postJSON, readJSONOr } from "../api";
import type { ErrorBody } from "../api-types";

export const UNFINISHED_EVENT = "cratecraft-unfinished";

export interface UnfinishedWrite {
  id: string;
  file: string;
  attempted: string;
  reason: string;
  action: string;
  snapshot_id: string;
  code?: string;
}

/**
 * Ask the Files list to read unfinished writes again.
 *
 * @returns {void}
 */
export function notifyUnfinished(): void {
  window.dispatchEvent(new Event(UNFINISHED_EVENT));
}

/**
 * Return the file name from a stored path.
 *
 * @param path Stored path. Slashes of either kind are separators.
 * @returns The last segment, or the path when it has none.
 */
export function unfinishedFileName(path: string): string {
  const cut = Math.max(path.lastIndexOf("/"), path.lastIndexOf("\\"));
  const name = cut >= 0 ? path.slice(cut + 1) : path;
  return name || path;
}

/**
 * Read unfinished writes for this library.
 *
 * A failed response throws. A body that is not a list is an empty list.
 *
 * @returns Rows the page can show.
 */
export async function loadUnfinished(): Promise<UnfinishedWrite[]> {
  const response = await fetch("/api/files?unfinished=1");
  const payload = await readJSONOr<{ unfinished?: unknown } & ErrorBody>(response, {});
  if (!response.ok) {
    const error = new Error(payload.error || "unfinished") as ReturnType<typeof failureOf>;
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return parseUnfinished(payload.unfinished);
}

/**
 * Run one listed file through the same save path.
 *
 * @param id Unfinished write id.
 * @returns The execute result.
 */
export function retryUnfinished(id: string): Promise<unknown> {
  return postJSON("/api/files", { action: "retry", id, confirm: true });
}

/**
 * Put the pre-batch snapshot back.
 *
 * @param id Unfinished write id.
 * @param overwrite When true, a library change after that save may be overwritten.
 * @returns The restore result.
 */
export function restoreUnfinished(id: string, overwrite: boolean): Promise<unknown> {
  const body: { action: "restore"; id: string; confirm: true; overwrite?: true } = {
    action: "restore",
    id,
    confirm: true,
  };
  if (overwrite) body.overwrite = true;
  return postJSON("/api/files", body);
}

function parseUnfinished(value: unknown): UnfinishedWrite[] {
  if (!Array.isArray(value)) return [];
  const rows: UnfinishedWrite[] = [];
  for (const item of value) {
    if (!item || typeof item !== "object") continue;
    const row = item as Record<string, unknown>;
    if (typeof row.id !== "string" || row.id === "" || typeof row.file !== "string" || row.file === "") continue;
    const parsed: UnfinishedWrite = {
      id: row.id,
      file: row.file,
      attempted: typeof row.attempted === "string" ? row.attempted : "",
      reason: typeof row.reason === "string" ? row.reason : "",
      action: typeof row.action === "string" ? row.action : "",
      snapshot_id: typeof row.snapshot_id === "string" ? row.snapshot_id : "",
    };
    if (typeof row.code === "string" && row.code !== "") parsed.code = row.code;
    rows.push(parsed);
  }
  return rows;
}
