/**
 * Snapshot and restore rekordbox 7.3 stick databases on Check drive (#580).
 *
 * Snapshot copies export.pdb, exportExt.pdb, exportLibrary.db, and
 * exportSyncCore.db beside settings. Restore deletes the sync file, then
 * puts the snapshotted export files back. DeviceLibBackupPreMerge is an extra
 * source and is never the default. Audio files are not covered.
 */

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import Button from "@mui/material/Button";
import Checkbox from "@mui/material/Checkbox";
import FormControlLabel from "@mui/material/FormControlLabel";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import type { StickRekordboxReport } from "../lib/api-types";
import { failureOf } from "../lib/api";
import { t } from "../lib/i18n";
import { fetchStickRekordbox, postStickRekordbox } from "../lib/gig/stick-rekordbox";
import {
  stickRekordboxHasPremerge,
  stickRekordboxStatusText,
} from "../lib/gig/stick-rekordbox-view";
import { portableDriveRoot, portableSnapshot, subscribePortable } from "../lib/gig/portable";
import { tooltipRef } from "./tooltip-ref";
import { tips } from "../lib/ui/tooltip-strings";

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

/**
 * Snapshot, preview restore, confirm restore, and undo.
 */
export function StickRekordboxPanel() {
  const live = useSyncExternalStore(subscribePortable, portableSnapshot, portableSnapshot);
  const drive = portableDriveRoot(live.stickDrive || "");
  const [report, setReport] = useState<StickRekordboxReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [premergeFolder, setPremergeFolder] = useState("");
  const [usePremerge, setUsePremerge] = useState(false);
  const tokenRef = useRef(0);
  const ready = Boolean(drive) && !busy;

  useEffect(() => {
    if (!drive) {
      setReport(null);
      return;
    }
    const token = ++tokenRef.current;
    setError("");
    void fetchStickRekordbox(drive)
      .then((payload) => {
        if (token !== tokenRef.current) return;
        setReport(payload);
      })
      .catch((caught) => {
        if (token !== tokenRef.current) return;
        setError(failureOf(caught).message);
      });
  }, [drive]);

  async function run(body: Record<string, unknown>): Promise<void> {
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const payload = await postStickRekordbox({ drive, ...body });
      if (token !== tokenRef.current) return;
      setReport(payload);
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  const folders = report?.premerge?.folders ?? [];
  const restoreSource = usePremerge ? "premerge" : "snapshot";

  async function confirmRestore(): Promise<void> {
    const { openConfirm } = await import("../lib/ui/shared-dialog");
    const ok = await openConfirm({
      title: t("stickRekordbox.restore"),
      message: t("stickRekordbox.restoreConfirm"),
      confirmLabel: t("stickRekordbox.restore"),
    });
    if (!ok) return;
    await run({
      action: "restore",
      confirm: true,
      source: restoreSource,
      premerge_folder: premergeFolder,
    });
  }

  async function confirmUndo(): Promise<void> {
    const { openConfirm } = await import("../lib/ui/shared-dialog");
    const ok = await openConfirm({
      title: t("stickRekordbox.undo"),
      message: t("stickRekordbox.undoConfirm"),
      confirmLabel: t("stickRekordbox.undo"),
    });
    if (!ok) return;
    await run({
      action: "undo",
      confirm: true,
      undo_id: report?.undo_id ?? "",
    });
  }
  const canRestore =
    ready
    && (restoreSource === "snapshot"
      ? Boolean(report?.snapshot_id)
      : Boolean(premergeFolder));

  return (
    <section id="stick-rekordbox" className="operations" aria-labelledby="stick-rekordbox-heading">
      <h2 id="stick-rekordbox-heading" className="operations-heading">
        {t("stickRekordbox.heading")}
      </h2>
      <p className="notice">{t("stickRekordbox.intro")}</p>
      <p className="notice">{t("stickRekordbox.audio")}</p>
      <Stack direction="row" spacing={1} sx={{ mt: 1, flexWrap: "wrap", gap: 1 }}>
        <Button
          id="stick-rekordbox-snapshot"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!ready}
          ref={tooltipRef(tips.stickRekordboxSnapshot)}
          onClick={() => {
            void run({ action: "snapshot" });
          }}
        >
          {t("stickRekordbox.snapshot")}
        </Button>
        <Button
          id="stick-rekordbox-preview"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!canRestore}
          ref={tooltipRef(tips.stickRekordboxPreview)}
          onClick={() => {
            void run({
              action: "preview",
              source: restoreSource,
              premerge_folder: premergeFolder,
            });
          }}
        >
          {t("stickRekordbox.preview")}
        </Button>
        <Button
          id="stick-rekordbox-restore"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!canRestore}
          ref={tooltipRef(tips.stickRekordboxRestore)}
          onClick={() => {
            void confirmRestore();
          }}
        >
          {t("stickRekordbox.restore")}
        </Button>
        <Button
          id="stick-rekordbox-undo"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!ready || !report?.undo_id}
          ref={tooltipRef(tips.stickRekordboxUndo)}
          onClick={() => {
            void confirmUndo();
          }}
        >
          {t("stickRekordbox.undo")}
        </Button>
      </Stack>
      {stickRekordboxHasPremerge(report) ? (
        <Stack spacing={1} sx={{ mt: 1 }}>
          <FormControlLabel
            control={
              <Checkbox
                id="stick-rekordbox-premerge"
                checked={usePremerge}
                slotProps={{ input: { ref: tooltipRef(tips.stickRekordboxPremerge) } }}
                onChange={(event) => {
                  setUsePremerge(event.target.checked);
                }}
              />
            }
            label={t("stickRekordbox.premerge")}
          />
          <TextField
            id="stick-rekordbox-folder"
            select
            size="small"
            label={t("stickRekordbox.folder")}
            value={premergeFolder}
            disabled={!usePremerge}
            inputRef={tooltipRef(tips.stickRekordboxFolder)}
            onChange={(event) => setPremergeFolder(event.target.value)}
          >
            {folders.map((folder) => (
              <MenuItem key={folder.name} value={folder.name ?? ""}>
                {folder.name}
              </MenuItem>
            ))}
          </TextField>
        </Stack>
      ) : null}
      <p id="stick-rekordbox-status" className="notice" role="status" aria-live="polite">
        {error || stickRekordboxStatusText(report)}
      </p>
    </section>
  );
}
