/**
 * Left-alone marks and sample restore.
 *
 * A click reads the current list, then posts the opposite choice.
 * Nothing here fetches on mount.
 */

import { postJSON, readJSONOr, type ApiFailure } from "./api";
import { t } from "./i18n";

export interface SampleStatus {
  left_alone?: { crates?: number[]; folders?: string[] };
  ok?: boolean;
  restored?: boolean;
  error?: string;
  code?: string;
}

const SAMPLE_HOLD = new Set([
  "sample_stale",
  "sample_needs_accept",
  "sample_missing",
  "restore_needs_overwrite",
]);

const KNOWN_SENTENCE: Record<string, "files.sampleHeld" | "files.sampleFinished" | "files.sampleNothing" | "files.sampleLeftReason"> = {
  "The sample is already saved. Accept it before the rest runs.": "files.sampleHeld",
  "That sample already finished.": "files.sampleFinished",
  "Left alone. Nothing was written.": "files.sampleNothing",
  "Left alone.": "files.sampleLeftReason",
};

/**
 * Translate a fixed sample sentence when this page knows it.
 *
 * @param text English sentence from the server, if any.
 * @returns The active-language sentence, or the original text.
 */
export function sampleSentence(text: string | undefined): string {
  if (!text) return "";
  const key = KNOWN_SENTENCE[text];
  return key ? t(key) : text;
}

/**
 * Translate a sample sentence, or return empty when this page does not know it.
 *
 * @param text English sentence from the server, if any.
 * @returns The active-language sentence, or empty.
 */
export function knownSampleSentence(text: string | undefined): string {
  if (!text || !KNOWN_SENTENCE[text]) return "";
  return t(KNOWN_SENTENCE[text]);
}

/**
 * Return whether a 409 should stay in the dialog instead of locking the page.
 *
 * @param code Stable error code, if the server sent one.
 */
export function sampleHold(code: string | undefined): boolean {
  return SAMPLE_HOLD.has(code || "");
}

/**
 * Read left-alone rules and sample receipts.
 *
 * @returns The current list. Does not write.
 */
export async function loadSampleStatus(): Promise<SampleStatus> {
  const response = await fetch("/api/sample-run");
  const payload = await readJSONOr<SampleStatus>(response, {});
  if (!response.ok) {
    const error = new Error(payload.error || t("error.requestFailed")) as ApiFailure;
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

/**
 * Return whether this crate id is in the saved left-alone list.
 *
 * @param status List from `loadSampleStatus`.
 * @param crateId Crate id.
 */
export function crateIsLeftAlone(status: SampleStatus, crateId: number): boolean {
  return (status.left_alone?.crates ?? []).includes(crateId);
}

/**
 * Return whether this folder path is in the saved left-alone list.
 *
 * A trailing slash does not make a different folder.
 *
 * @param status List from `loadSampleStatus`.
 * @param path Absolute folder path the Files view is showing.
 */
export function folderIsLeftAlone(status: SampleStatus, path: string): boolean {
  const wanted = stripSlash(path);
  return (status.left_alone?.folders ?? []).some((folder) => stripSlash(folder) === wanted);
}

/**
 * Add or remove one left-alone crate.
 *
 * @param crateId Positive crate id.
 * @param leave True adds the crate. False removes it.
 * @returns The list after the write.
 */
export async function setCrateLeftAlone(crateId: number, leave: boolean): Promise<SampleStatus> {
  return postJSON<SampleStatus>("/api/sample-run", {
    action: "leave-crate",
    crate_id: crateId,
    leave,
  });
}

/**
 * Add or remove one left-alone folder.
 *
 * @param path Absolute folder path.
 * @param leave True adds the folder. False removes it.
 * @returns The list after the write.
 */
export async function setFolderLeftAlone(path: string, leave: boolean): Promise<SampleStatus> {
  return postJSON<SampleStatus>("/api/sample-run", {
    action: "leave-folder",
    path,
    leave,
  });
}

/**
 * Put a sample snapshot back.
 *
 * @param sampleId Receipt id.
 * @param overwrite True after the server asked before a later overwrite.
 * @returns The restore body.
 */
export async function restoreSampleRun(sampleId: string, overwrite: boolean): Promise<SampleStatus> {
  const body: { action: string; sample_id: string; confirm: boolean; overwrite?: boolean } = {
    action: "restore",
    sample_id: sampleId,
    confirm: true,
  };
  if (overwrite) body.overwrite = true;
  return postJSON<SampleStatus>("/api/sample-run", body);
}

function stripSlash(path: string): string {
  return path.replace(/[\\/]+$/, "");
}
