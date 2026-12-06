/**
 * Salvage on Backups: analyze a damaged database V2 or crate, then replace it.
 */

import { useRef, useState } from "react";
import Button from "@mui/material/Button";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import { failureOf } from "../lib/api";
import { codedText, t } from "../lib/i18n";
import {
  fetchSalvage,
  postSalvage,
  type SalvageRecord,
  type SalvageReport,
} from "../lib/snapshots/crate-salvage";
import { canApply, sourceLabel } from "../lib/snapshots/crate-salvage-view";
import { openConfirm } from "../lib/ui/shared-dialog";
import { tips } from "../lib/ui/tooltip-strings";
import { tooltipRef } from "./tooltip-ref";

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

function mergeReport(current: SalvageReport | null, next: SalvageReport): SalvageReport {
  const report: SalvageReport = {
    path: next.path || current?.path || "",
    kind: next.kind || current?.kind || "",
    readable: next.readable ?? current?.readable ?? [],
    unreadable: next.unreadable ?? current?.unreadable ?? [],
    filled: next.filled ?? current?.filled ?? [],
    sha256: next.sha256 || current?.sha256 || "",
    preview: next.preview,
    written: next.written,
  };
  if (!next.restored) {
    const snapshotId = next.snapshot_id ?? current?.snapshot_id;
    if (snapshotId) report.snapshot_id = snapshotId;
  }
  if (next.message) report.message = next.message;
  if (next.code) report.code = next.code;
  return report;
}

function recordLine(row: SalvageRecord): string {
  const title = row.title ? `${row.title} — ` : "";
  return `${title}${row.path} · ${sourceLabel(row.source)}`;
}

/**
 * Path, analyze, preview, replace, and undo for one damaged crate file.
 */
export function CrateSalvagePanel() {
  const [path, setPath] = useState("");
  const [report, setReport] = useState<SalvageReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const tokenRef = useRef(0);
  const trimmed = path.trim();
  const ready = canApply(report);

  async function analyze(): Promise<void> {
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const next = await fetchSalvage(trimmed);
      if (token !== tokenRef.current) return;
      setReport((current) => mergeReport(current, next));
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  async function preview(): Promise<void> {
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const next = await postSalvage({ action: "preview", path: trimmed });
      if (token !== tokenRef.current) return;
      setReport((current) => mergeReport(current, next));
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  async function apply(): Promise<void> {
    if (!(await openConfirm({
      title: t("crateSalvage.confirmTitle"),
      message: t("crateSalvage.confirmMessage"),
      confirmLabel: t("crateSalvage.apply"),
    }))) return;
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const next = await postSalvage({ action: "apply", path: trimmed, confirm: true });
      if (token !== tokenRef.current) return;
      setReport((current) => mergeReport(current, next));
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  async function undo(): Promise<void> {
    const snapshotId = report?.snapshot_id;
    if (!snapshotId) return;
    if (!(await openConfirm({
      title: t("crateSalvage.undoTitle"),
      message: t("crateSalvage.undoMessage"),
      confirmLabel: t("crateSalvage.undo"),
    }))) return;
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const next = await postSalvage({ action: "undo", confirm: true, snapshot_id: snapshotId });
      if (token !== tokenRef.current) return;
      setReport((current) => mergeReport(current, next));
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  return (
    <section id="crate-salvage" className="operations" aria-labelledby="crate-salvage-heading" aria-busy={busy}>
      <h2 id="crate-salvage-heading" className="operations-heading">{t("crateSalvage.heading")}</h2>
      <p className="notice">{t("crateSalvage.intro")}</p>
      <TextField
        id="crate-salvage-path"
        label={t("crateSalvage.path")}
        size="small"
        fullWidth
        value={path}
        autoComplete="off"
        disabled={busy}
        slotProps={{ htmlInput: { spellCheck: false, "aria-label": t("crateSalvage.path") } }}
        inputRef={tooltipRef(tips.crateSalvagePath)}
        onChange={(event) => {
          setPath(event.target.value);
        }}
      />
      <Stack direction="row" spacing={1} sx={{ mt: 1, flexWrap: "wrap", gap: 1 }}>
        <Button
          id="crate-salvage-analyze"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={busy || trimmed === ""}
          aria-label={t("crateSalvage.analyze")}
          ref={tooltipRef(tips.crateSalvageAnalyze)}
          onClick={() => {
            void analyze();
          }}
        >
          {t("crateSalvage.analyze")}
        </Button>
        <Button
          id="crate-salvage-preview"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={busy || trimmed === ""}
          aria-label={t("crateSalvage.preview")}
          ref={tooltipRef(tips.crateSalvagePreview)}
          onClick={() => {
            void preview();
          }}
        >
          {t("crateSalvage.preview")}
        </Button>
        <Button
          id="crate-salvage-apply"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={busy || !ready}
          aria-label={t("crateSalvage.apply")}
          ref={tooltipRef(tips.crateSalvageApply)}
          onClick={() => {
            void apply();
          }}
        >
          {t("crateSalvage.apply")}
        </Button>
        <Button
          id="crate-salvage-undo"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={busy || !report?.snapshot_id}
          aria-label={t("crateSalvage.undo")}
          ref={tooltipRef(tips.crateSalvageUndo)}
          onClick={() => {
            void undo();
          }}
        >
          {t("crateSalvage.undo")}
        </Button>
      </Stack>
      {report?.message ? (
        <p id="crate-salvage-status" role="status">{codedText(report.message, report.code)}</p>
      ) : null}
      {error ? (
        <p id="crate-salvage-error" role="alert">{error}</p>
      ) : null}
      {report ? (
        <>
          <h3 id="crate-salvage-readable">{t("crateSalvage.readable")}</h3>
          <ul aria-labelledby="crate-salvage-readable">
            {(report.readable ?? []).length === 0
              ? <li>{t("crateSalvage.nothing")}</li>
              : (report.readable ?? []).map((row, index) => (
                <li key={`${row.path}-${row.source}-${index}`}>{recordLine(row)}</li>
              ))}
          </ul>
          <h3 id="crate-salvage-unreadable">{t("crateSalvage.unreadable")}</h3>
          <ul aria-labelledby="crate-salvage-unreadable">
            {(report.unreadable ?? []).length === 0
              ? <li>{t("crateSalvage.nothing")}</li>
              : (report.unreadable ?? []).map((row) => <li key={row.name}>{row.name}</li>)}
          </ul>
          <h3 id="crate-salvage-filled">{t("crateSalvage.filled")}</h3>
          <ul aria-labelledby="crate-salvage-filled">
            {(report.filled ?? []).length === 0
              ? <li>{t("crateSalvage.nothing")}</li>
              : (report.filled ?? []).map((row, index) => (
                <li key={`${row.path}-${row.source}-fill-${index}`}>{recordLine(row)}</li>
              ))}
          </ul>
        </>
      ) : null}
    </section>
  );
}
