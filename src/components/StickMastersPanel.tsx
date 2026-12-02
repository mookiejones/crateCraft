/**
 * WAV or AIFF copies of lossless masters on Check drive (#521).
 *
 * Review lists the copies. Write publishes them on a gig or backup stick
 * and checks the beatgrid. Undo puts that stick write back. Masters stay
 * in the library.
 */

import { useState, useSyncExternalStore } from "react";
import Button from "@mui/material/Button";
import Stack from "@mui/material/Stack";
import type { StickMastersReport } from "../lib/api-types";
import { failureOf } from "../lib/api";
import { activeCrateId } from "../lib/crates/crate-store";
import { fetchStickMasters, postStickMasters } from "../lib/gig/stick-masters";
import {
  stickMastersRow,
  stickMastersSkip,
  stickMastersStatus,
  type StickMasterFormat,
} from "../lib/gig/stick-masters-view";
import { portableDriveRoot, portableSnapshot, subscribePortable } from "../lib/gig/portable";
import { t } from "../lib/i18n";
import { state } from "../lib/state";
import { setNotice } from "../lib/ui/notice-store";
import { tips } from "../lib/ui/tooltip-strings";
import { tooltipRef } from "./tooltip-ref";

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

/**
 * Stick-format choice, review, write, and undo.
 */
export function StickMastersPanel() {
  const live = useSyncExternalStore(subscribePortable, portableSnapshot, portableSnapshot);
  const stick = portableDriveRoot(live.stickDrive || "");
  const [format, setFormat] = useState<StickMasterFormat>("wav");
  const [report, setReport] = useState<StickMastersReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function review(): Promise<void> {
    setBusy(true);
    setError("");
    try {
      const next = await fetchStickMasters(stick, format, state.space, activeCrateId() ?? "all");
      setReport(next);
    } catch (caught) {
      setReport(null);
      setError(failureOf(caught).message);
    } finally {
      setBusy(false);
    }
  }

  async function write(): Promise<void> {
    setBusy(true);
    setError("");
    try {
      const fingerprint = report?.fingerprint;
      const next = await postStickMasters({
        action: "apply",
        stick,
        format,
        space: state.space,
        crate: activeCrateId() ?? "all",
        confirm: true,
        ...(fingerprint ? { fingerprint } : {}),
      });
      setReport(next);
      if (next.written) setNotice(t("stickMasters.wrote", { count: next.count ?? 0 }));
    } catch (caught) {
      const message = failureOf(caught).message;
      setError(message);
      setNotice(message, "error");
    } finally {
      setBusy(false);
    }
  }

  async function undo(): Promise<void> {
    const snapshot = report?.snapshot_id;
    if (!snapshot) {
      setError(t("error.stick_masters_undo_missing"));
      return;
    }
    setBusy(true);
    setError("");
    try {
      const next = await postStickMasters({
        action: "undo",
        stick,
        confirm: true,
        snapshot_id: snapshot,
      });
      setReport(next);
      if (next.written) setNotice(t("stickMasters.undone"));
    } catch (caught) {
      const message = failureOf(caught).message;
      setError(message);
      setNotice(message, "error");
    } finally {
      setBusy(false);
    }
  }

  const detail = error || stickMastersStatus(report);
  const tracks = report?.tracks ?? [];
  const skipped = report?.skipped ?? [];

  return (
    <section id="stick-masters" className="operations" aria-labelledby="stick-masters-heading">
      <h2 id="stick-masters-heading" className="operations-heading">
        {t("stickMasters.heading")}
      </h2>
      <p className="notice">{t("stickMasters.intro")}</p>
      <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", gap: 1 }}>
        <Button
          id="stick-masters-wav"
          type="button"
          size="small"
          variant={format === "wav" ? "contained" : "outlined"}
          sx={BUTTON_SX}
          aria-pressed={format === "wav"}
          ref={tooltipRef(tips.stickMastersWav)}
          onClick={() => {
            setFormat("wav");
          }}
        >
          {t("stickMasters.wav")}
        </Button>
        <Button
          id="stick-masters-aiff"
          type="button"
          size="small"
          variant={format === "aiff" ? "contained" : "outlined"}
          sx={BUTTON_SX}
          aria-pressed={format === "aiff"}
          ref={tooltipRef(tips.stickMastersAiff)}
          onClick={() => {
            setFormat("aiff");
          }}
        >
          {t("stickMasters.aiff")}
        </Button>
        <Button
          id="stick-masters-review"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={busy}
          ref={tooltipRef(tips.stickMastersReview)}
          onClick={() => {
            void review();
          }}
        >
          {t("stickMasters.review")}
        </Button>
        <Button
          id="stick-masters-write"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={busy}
          ref={tooltipRef(tips.stickMastersWrite)}
          onClick={() => {
            void write();
          }}
        >
          {t("stickMasters.write")}
        </Button>
        <Button
          id="stick-masters-undo"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={busy}
          ref={tooltipRef(tips.stickMastersUndo)}
          onClick={() => {
            void undo();
          }}
        >
          {t("stickMasters.undo")}
        </Button>
      </Stack>
      <p id="stick-masters-status" className="notice" role="status" aria-live="polite">{detail}</p>
      <ul id="stick-masters-list">
        {tracks.map((track) => (
          <li key={`${track.rel ?? ""}-${track.id ?? track.file ?? ""}`}>
            {stickMastersRow(track.name || track.file || "", track.rel || "")}
          </li>
        ))}
      </ul>
      <ul id="stick-masters-skipped">
        {skipped.map((row) => (
          <li key={`${row.file ?? ""}-${row.reason ?? ""}`}>
            {stickMastersSkip(row.file || row.name || "", row.reason || "", format)}
          </li>
        ))}
      </ul>
    </section>
  );
}
