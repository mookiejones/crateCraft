/**
 * Launch check for an empty, unreadable, or unplugged library.
 *
 * GET /api/library-guard is read-only. The dialog opens only for empty,
 * unreadable, and offline. Restore and Use this folder post after the
 * second click. A failed check stays quiet. Close writes nothing.
 */

import { createElement } from "react";
import { mountIsland, type IslandRoot } from "../app/mount";
import { LibraryGuardDialog } from "../components/LibraryGuardDialog";
import { failureOf, postJSON } from "./api";

export type LibraryGuardHit = {
  path: string;
  size: number;
  crate_count: number;
  different_library: boolean;
};

export type LibraryGuardSnapshot = {
  id: string;
  created: string;
  label: string;
  database_size: number;
  crate_count: number;
};

export type LibraryGuardLive = {
  database_size: number;
  crate_count: number;
  serato_mtime: number | null;
  offline_drive: string | null;
};

export type LibraryGuardReport = {
  status: string;
  message: string;
  snapshot: LibraryGuardSnapshot | null;
  live: LibraryGuardLive;
  hits: LibraryGuardHit[];
  written: boolean;
  /** Snapshot tracks also in this library. Present on an empty report when the count could be read. */
  overlap_matched?: number;
  /** Snapshot tracks compared. Present on an empty report when the count could be read. */
  overlap_total?: number;
  /** none, low, or same. Omitted when the compare could not be read. */
  overlap_level?: "none" | "low" | "same";
  /** English count sentence. The page builds its own from the numbers. */
  overlap_note?: string;
};

const OPENS = new Set(["empty", "unreadable", "offline"]);

let root: IslandRoot | undefined;
let current: LibraryGuardReport | null = null;

/**
 * True when the JSON is a library-guard report.
 */
function isReport(value: unknown): value is LibraryGuardReport {
  if (typeof value !== "object" || value === null) return false;
  const row = value as Record<string, unknown>;
  return typeof row.status === "string" && Array.isArray(row.hits) && typeof row.live === "object" && row.live !== null;
}

/**
 * Host for the launch dialog. Created on first open.
 */
function host(): HTMLElement {
  const existing = document.getElementById("library-guard-host");
  if (existing) return existing;
  const node = document.createElement("div");
  node.id = "library-guard-host";
  document.body.appendChild(node);
  return node;
}

/**
 * Read the launch report. A bad reply throws.
 */
async function loadReport(): Promise<LibraryGuardReport> {
  const response = await fetch("/api/library-guard");
  if (!response.ok) throw new Error(String(response.status));
  const payload: unknown = await response.json();
  if (!isReport(payload)) throw new Error("library guard");
  return payload;
}

/**
 * Paint the dialog, or remove it when the library is fine.
 */
function show(report: LibraryGuardReport, error: string): void {
  current = report;
  if (!OPENS.has(report.status)) {
    unmountLibraryGuard();
    return;
  }
  const node = host();
  root = mountIsland(
    node,
    createElement(LibraryGuardDialog, {
      report,
      error,
      onRestore: (snapshotId: string) => {
        const body: {
          action: "restore";
          confirm: true;
          snapshot_id: string;
          overlap_confirm?: true;
        } = { action: "restore", confirm: true, snapshot_id: snapshotId };
        if (report.overlap_level === "none") body.overlap_confirm = true;
        void postAction(body);
      },
      onUseFolder: (path: string) => {
        void postAction({ action: "use-folder", confirm: true, path });
      },
      onRetry: () => {
        void retry();
      },
      onDismiss: () => {
        unmountLibraryGuard();
      },
    }),
    root,
  );
}

/**
 * Post a confirmed action. A failure stays on the dialog.
 */
async function postAction(body: {
  action: string;
  confirm: true;
  snapshot_id?: string;
  path?: string;
  overlap_confirm?: true;
}): Promise<void> {
  try {
    await postJSON("/api/library-guard", body);
    unmountLibraryGuard();
  } catch (error) {
    if (current) show(current, failureOf(error).message);
  }
}

/**
 * Check again. A failed check leaves the dialog up.
 */
async function retry(): Promise<void> {
  try {
    show(await loadReport(), "");
  } catch {
    // The dialog already on screen stays.
  }
}

/**
 * Ask once at launch. A failed check does not throw.
 */
export async function openLibraryGuard(): Promise<void> {
  try {
    show(await loadReport(), "");
  } catch {
    // Launch continues when the check cannot be read.
  }
}

/**
 * Remove the launch dialog.
 */
export function unmountLibraryGuard(): void {
  root?.unmount();
  root = undefined;
  current = null;
  document.getElementById("library-guard-host")?.remove();
}
