/**
 * Unfinished file writes above the Files toolbar.
 *
 * Each row names the file, the write that was attempted, and the reason.
 * Retry runs that file again. Restore puts the pre-batch save back.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import { failureOf } from "../lib/api";
import { bridge } from "../lib/bridge";
import { loadFolder } from "../lib/files/files";
import {
  UNFINISHED_EVENT,
  loadUnfinished,
  restoreUnfinished,
  retryUnfinished,
  unfinishedFileName,
  type UnfinishedWrite,
} from "../lib/files/unfinished";
import { codedText, t } from "../lib/i18n";
import { state } from "../lib/state";
import { tooltipRef } from "../lib/ui/tooltip";
import { tips } from "../lib/ui/tooltip-strings";

/**
 * List unfinished file writes and offer Retry and Restore.
 *
 * A failed read shows the empty line. It does not throw into the Files panel.
 */
export function UnfinishedWrites() {
  const live = useRef(true);
  const [rows, setRows] = useState<UnfinishedWrite[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [working, setWorking] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [overwrite, setOverwrite] = useState<ReadonlySet<string>>(() => new Set());

  const pull = useCallback(async () => {
    try {
      const next = await loadUnfinished();
      if (!live.current) return;
      setRows(next);
      setLoaded(true);
    } catch {
      if (!live.current) return;
      setRows([]);
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    live.current = true;
    const run = () => {
      void pull();
    };
    void pull();
    window.addEventListener(UNFINISHED_EVENT, run);
    return () => {
      live.current = false;
      window.removeEventListener(UNFINISHED_EVENT, run);
    };
  }, [pull]);

  async function reloadFolder(): Promise<void> {
    try {
      await loadFolder(state.filesPath || "", {
        keepMessage: true,
        elsewhere: state.filesElsewhere,
      });
      await bridge.reloadLibrary();
    } catch {
      // The unfinished list already matches the server.
    }
  }

  async function onRetry(row: UnfinishedWrite): Promise<void> {
    if (working) return;
    setWorking(row.id);
    setNote("");
    try {
      await retryUnfinished(row.id);
      if (!live.current) return;
      setOverwrite((prev) => {
        const next = new Set(prev);
        next.delete(row.id);
        return next;
      });
      await pull();
      await reloadFolder();
    } catch (error) {
      if (!live.current) return;
      const fail = failureOf(error);
      if (fail.status === 409) bridge.lockDown(error);
      setNote(fail.message);
    } finally {
      if (live.current) setWorking(null);
    }
  }

  async function onRestore(row: UnfinishedWrite): Promise<void> {
    if (working) return;
    const again = overwrite.has(row.id);
    setWorking(row.id);
    setNote("");
    try {
      await restoreUnfinished(row.id, again);
      if (!live.current) return;
      setOverwrite((prev) => {
        const next = new Set(prev);
        next.delete(row.id);
        return next;
      });
      await pull();
      await reloadFolder();
    } catch (error) {
      if (!live.current) return;
      const fail = failureOf(error);
      if (fail.status === 409 && fail.payload?.code === "restore_needs_overwrite") {
        setOverwrite((prev) => new Set(prev).add(row.id));
        setNote(codedText(fail.payload.error || fail.message, fail.payload.code, fail.payload.params));
        return;
      }
      if (fail.status === 409) bridge.lockDown(error);
      setNote(fail.message);
    } finally {
      if (live.current) setWorking(null);
    }
  }

  return (
    <Box
      id="files-unfinished"
      className="files-unfinished"
      component="section"
      aria-labelledby="files-unfinished-title"
      aria-busy={!loaded || working !== null}
    >
      <h2 id="files-unfinished-title">{t("files.unfinishedTitle")}</h2>
      {loaded && rows.length === 0 ? <p className="files-empty">{t("files.unfinishedEmpty")}</p> : null}
      {rows.length > 0 ? (
        <ul>
          {rows.map((row) => {
            const name = unfinishedFileName(row.file);
            return (
              <li key={row.id}>
                <span>{t("files.unfinishedFile")} {name}</span>
                <span>{t("files.unfinishedAttempted")} {row.attempted}</span>
                <span>{t("files.unfinishedReason")} {codedText(row.reason, row.code)}</span>
                <Button
                  id={`files-unfinished-retry-${row.id}`}
                  type="button"
                  size="small"
                  ref={tooltipRef(tips.filesUnfinishedRetry)}
                  aria-label={`${t("files.unfinishedRetry")} ${name}`}
                  disabled={working !== null}
                  onClick={() => { void onRetry(row); }}
                >
                  {t("files.unfinishedRetry")}
                </Button>
                <Button
                  id={`files-unfinished-restore-${row.id}`}
                  type="button"
                  size="small"
                  ref={tooltipRef(tips.filesUnfinishedRestore)}
                  aria-label={`${t("files.unfinishedRestore")} ${name}`}
                  disabled={working !== null}
                  onClick={() => { void onRestore(row); }}
                >
                  {t("files.unfinishedRestore")}
                </Button>
              </li>
            );
          })}
        </ul>
      ) : null}
      {note ? <p id="files-unfinished-note" role="status">{note}</p> : null}
    </Box>
  );
}
