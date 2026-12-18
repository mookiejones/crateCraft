/**
 * Download cloud-only tracks after confirm.
 *
 * A download without confirm does not read file bytes. Confirm reads
 * each file until it is local. Dismiss remembers the Optimize Mac
 * Storage note beside settings and does not write the Serato library.
 */

import { useState } from "react";

import { postJSON } from "../lib/api";
import { t } from "../lib/i18n";
import { tooltipRef } from "../lib/ui/tooltip";
import { tips } from "../lib/ui/tooltip-strings";

export interface CloudDownloadFailure {
  path: string;
  reason: string;
}

interface CloudDownloadResult {
  done?: number;
  total?: number;
  failures?: CloudDownloadFailure[];
}

export interface CloudDownloadControlsProps {
  idPrefix: string;
  count: number;
  paths: string[];
  optimizeWarning: boolean;
}

function failLine(row: CloudDownloadFailure): string {
  const path = row.path;
  if (row.reason === "not_found") return t("cloud.fail.not_found", { path });
  if (row.reason === "still_cloud") return t("cloud.fail.still_cloud", { path });
  return t("cloud.fail.read_failed", { path });
}

/** Count, Download, progress, failures, and the one-time Optimize note. */
export function CloudDownloadControls({
  idPrefix,
  count,
  paths,
  optimizeWarning,
}: CloudDownloadControlsProps) {
  const [dismissed, setDismissed] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [failures, setFailures] = useState<CloudDownloadFailure[]>([]);
  const showWarning = optimizeWarning && !dismissed;
  const id = (suffix: string) => `${idPrefix}-${suffix}`;

  async function preview(): Promise<void> {
    setBusy(true);
    try {
      await postJSON("/api/cloud-files", { action: "download", confirm: false, paths });
      setConfirming(true);
    } catch {
      setConfirming(false);
    } finally {
      setBusy(false);
    }
  }

  async function confirmDownload(): Promise<void> {
    setBusy(true);
    try {
      const result = await postJSON<CloudDownloadResult>("/api/cloud-files", {
        action: "download",
        confirm: true,
        paths,
      });
      setProgress({ done: result.done ?? 0, total: result.total ?? count });
      setFailures(Array.isArray(result.failures) ? result.failures : []);
      setConfirming(false);
    } catch {
      setConfirming(false);
    } finally {
      setBusy(false);
    }
  }

  async function dismiss(): Promise<void> {
    setBusy(true);
    try {
      await postJSON("/api/cloud-files", { action: "dismiss" });
      setDismissed(true);
    } catch {
      // Leave the note up when the request fails.
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {count > 0
        ? <p id={id("icloud-count")} className="gig-note">{t("cloud.icloudCount", { count })}</p>
        : null}
      {count > 0
        ? (
          <button
            type="button"
            id={id("download")}
            ref={tooltipRef(tips.cloudDownload)}
            disabled={busy}
            onClick={() => { void preview(); }}
          >
            {t("cloud.downloadButton")}
          </button>
        )
        : null}
      {confirming
        ? (
          <div id={id("download-dialog")} role="dialog" aria-labelledby={id("download-confirm-title")}>
            <p id={id("download-confirm-title")}>{t("cloud.downloadConfirm", { count })}</p>
            <button
              type="button"
              id={id("download-confirm")}
              ref={tooltipRef(tips.cloudConfirm)}
              disabled={busy}
              onClick={() => { void confirmDownload(); }}
            >
              {t("cloud.downloadButton")}
            </button>
            <button
              type="button"
              id={id("download-cancel")}
              ref={tooltipRef(tips.cloudCancel)}
              disabled={busy}
              onClick={() => setConfirming(false)}
            >
              {t("cloud.downloadCancel")}
            </button>
          </div>
        )
        : null}
      {progress
        ? (
          <p id={id("download-progress")} className="gig-note" role="status">
            {t("cloud.progress", { done: progress.done, total: progress.total })}
          </p>
        )
        : null}
      {failures.length
        ? (
          <ul id={id("download-failures")}>
            {failures.map((row) => <li key={`${row.reason}:${row.path}`}>{failLine(row)}</li>)}
          </ul>
        )
        : null}
      {showWarning
        ? (
          <p id={id("optimize-warning")} className="gig-note" role="status">
            {t("cloud.optimizeWarning")}
            {" "}
            <button
              type="button"
              id={id("optimize-dismiss")}
              ref={tooltipRef(tips.cloudOptimizeDismiss)}
              disabled={busy}
              onClick={() => { void dismiss(); }}
            >
              {t("cloud.optimizeDismiss")}
            </button>
          </p>
        )
        : null}
    </>
  );
}
