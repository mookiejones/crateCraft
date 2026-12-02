/**
 * Lossless stick copies (#521).
 *
 * GET /api/stick-masters is read-only. POST apply with confirm writes the
 * stick. The master files are not in the request body.
 */

import { postJSON, readJSON, type ApiFailure } from "../api";
import type { ErrorBody, StickMastersReport } from "../api-types";
import { serverMessage, t } from "../i18n";
import type { StickMasterFormat } from "./stick-masters-view";

export type { StickMasterFormat } from "./stick-masters-view";

async function readReport(response: Response): Promise<StickMastersReport> {
  const payload = await readJSON<StickMastersReport & ErrorBody>(response).catch(
    (): StickMastersReport & ErrorBody => ({}),
  );
  if (!response.ok) {
    const error = new Error(serverMessage(payload, t("stickMasters.empty"))) as ApiFailure;
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

/**
 * Read-only plan for one stick and crate.
 */
export async function fetchStickMasters(
  stick: string,
  format: StickMasterFormat,
  space: string,
  crate: number | "all",
): Promise<StickMastersReport> {
  const params = new URLSearchParams({
    stick: stick.trim(),
    format,
    space,
    crate: crate === "all" ? "all" : String(crate),
  });
  const response = await fetch(`/api/stick-masters?${params.toString()}`);
  return await readReport(response);
}

/**
 * Write the reviewed copies, or put that write back.
 */
export async function postStickMasters(body: {
  action: "apply" | "undo";
  stick: string;
  format?: StickMasterFormat;
  space?: string;
  crate?: number | "all";
  confirm: boolean;
  fingerprint?: string;
  snapshot_id?: string;
}): Promise<StickMastersReport> {
  return await postJSON<StickMastersReport>("/api/stick-masters", {
    ...body,
    stick: body.stick.trim(),
    crate: body.crate === undefined ? "all" : body.crate,
  });
}
