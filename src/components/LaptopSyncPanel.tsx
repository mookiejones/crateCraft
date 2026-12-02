/**
 * Backup laptop on Backups: one-way main Mac, drive, then this Mac.
 */

import { useRef, useState } from "react";
import Button from "@mui/material/Button";
import Checkbox from "@mui/material/Checkbox";
import FormControlLabel from "@mui/material/FormControlLabel";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import type { LaptopSyncReport } from "../lib/api-types";
import { failureOf } from "../lib/api";
import { t } from "../lib/i18n";
import { fetchLaptopSync, postLaptopSync } from "../lib/snapshots/laptop-sync";
import {
  hasSyncDrive,
  syncFileLine,
  syncStatusText,
  type LaptopSyncDirection,
} from "../lib/snapshots/laptop-sync-view";
import { tooltipRef } from "./tooltip-ref";
import { tips } from "../lib/ui/tooltip-strings";

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

/**
 * Preview and confirm the drive shuttle. Nothing is copied until confirm.
 */
export function LaptopSyncPanel() {
  const [drive, setDrive] = useState("");
  const [verify, setVerify] = useState(false);
  const [seen, setSeen] = useState("");
  const [report, setReport] = useState<LaptopSyncReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const tokenRef = useRef(0);
  const ready = hasSyncDrive(drive) && !busy;
  const fresh = seen === drive && report?.fingerprint;

  async function preview(direction: LaptopSyncDirection): Promise<void> {
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const payload = await fetchLaptopSync(drive.trim(), direction);
      if (token !== tokenRef.current) return;
      setReport(payload);
      setSeen(drive);
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  async function copy(direction: LaptopSyncDirection): Promise<void> {
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const payload = await postLaptopSync(
        direction,
        drive.trim(),
        true,
        verify,
        String(report?.fingerprint ?? ""),
      );
      if (token !== tokenRef.current) return;
      setReport(payload);
      setSeen(drive);
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  async function undo(): Promise<void> {
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const payload = await postLaptopSync(
        "undo",
        drive.trim(),
        true,
        false,
        "",
        String(report?.snapshot_id ?? ""),
      );
      if (token !== tokenRef.current) return;
      setReport(payload);
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  const skipped = (report?.skipped ?? []).slice(0, 8).map((row) => syncFileLine(
    row.file || row.rel || "",
    String(row.reason || "unknown"),
    false,
  ));
  const failed = (report?.preview === false ? (report.failed ?? []) : []).slice(0, 8).map((row) => syncFileLine(
    row.file || row.rel || "",
    String(row.reason || "unknown"),
    true,
  ));

  return (
    <section id="laptop-sync" className="operations" aria-labelledby="laptop-sync-heading">
      <h2 id="laptop-sync-heading" className="operations-heading">{t("laptopSync.heading")}</h2>
      <p className="notice">{t("laptopSync.intro")}</p>
      <TextField
        id="laptop-sync-drive"
        label={t("laptopSync.drive")}
        size="small"
        fullWidth
        value={drive}
        autoComplete="off"
        slotProps={{ htmlInput: { spellCheck: false, "aria-label": t("laptopSync.drive") } }}
        inputRef={tooltipRef(tips.laptopSyncDrive)}
        onChange={(event) => {
          setDrive(event.target.value);
          setSeen("");
        }}
      />
      <FormControlLabel
        control={(
          <Checkbox
            checked={verify}
            onChange={(event) => setVerify(event.target.checked)}
            slotProps={{
              input: {
                id: "laptop-sync-verify",
                "aria-label": t("laptopSync.verify"),
                ref: tooltipRef(tips.laptopSyncVerify),
              },
            }}
          />
        )}
        label={t("laptopSync.verify")}
      />
      <Stack direction="row" spacing={1} sx={{ mt: 1, flexWrap: "wrap", gap: 1 }}>
        <Button
          id="laptop-sync-preview-drive"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!ready}
          aria-label={t("laptopSync.previewDrive")}
          ref={tooltipRef(tips.laptopSyncPreviewDrive)}
          onClick={() => {
            void preview("to-drive");
          }}
        >
          {t("laptopSync.previewDrive")}
        </Button>
        <Button
          id="laptop-sync-copy-drive"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!ready || !fresh || report?.direction !== "to-drive"}
          aria-label={t("laptopSync.copyDrive")}
          ref={tooltipRef(tips.laptopSyncCopyDrive)}
          onClick={() => {
            void copy("to-drive");
          }}
        >
          {t("laptopSync.copyDrive")}
        </Button>
        <Button
          id="laptop-sync-preview-mac"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!ready}
          aria-label={t("laptopSync.previewMac")}
          ref={tooltipRef(tips.laptopSyncPreviewMac)}
          onClick={() => {
            void preview("to-mac");
          }}
        >
          {t("laptopSync.previewMac")}
        </Button>
        <Button
          id="laptop-sync-copy-mac"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!ready || !fresh || report?.direction !== "to-mac"}
          aria-label={t("laptopSync.copyMac")}
          ref={tooltipRef(tips.laptopSyncCopyMac)}
          onClick={() => {
            void copy("to-mac");
          }}
        >
          {t("laptopSync.copyMac")}
        </Button>
        <Button
          id="laptop-sync-undo"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={busy || !report?.snapshot_id}
          aria-label={t("laptopSync.undo")}
          ref={tooltipRef(tips.laptopSyncUndo)}
          onClick={() => {
            void undo();
          }}
        >
          {t("laptopSync.undo")}
        </Button>
      </Stack>
      <p id="laptop-sync-status" className="notice" role="status" aria-live="polite">
        {error || syncStatusText(report)}
      </p>
      {failed.length > 0 ? (
        <ul id="laptop-sync-failed">
          {failed.map((line) => <li key={line}>{line}</li>)}
        </ul>
      ) : null}
      {skipped.length > 0 ? (
        <ul id="laptop-sync-skipped">
          {skipped.map((line) => <li key={line}>{line}</li>)}
        </ul>
      ) : null}
    </section>
  );
}
