/**
 * Auto cues for the open crate (#111).
 *
 * Preview posts when the dialog opens and writes nothing. Add cues posts a
 * confirmed apply. Only tracks with no cues get the template, so hand-placed
 * cues are never overwritten. Undo puts the pre-write cue bytes back.
 */

import { useEffect, useState } from "react";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import { tooltipRef } from "./tooltip-ref";
import { failureOf, postJSON } from "../lib/api";
import {
  autoCuesBody,
  autoCuesCanApply,
  autoCuesLine,
  autoCuesSkipped,
  autoCuesSummary,
  type AutoCuesReply,
} from "../lib/crates/auto-cues";
import { lengthLabel } from "../lib/format";
import { t } from "../lib/i18n";
import { tips } from "../lib/ui/tooltip-strings";

const LIST_LIMIT = 50;

export type AutoCuesDialogProps = {
  open: boolean;
  space: string;
  crate: number | null;
  onClose: () => void;
  /** Called after a 409 so the page can lock writes. */
  onLocked?: (error: unknown) => void;
};

/**
 * Preview and apply the auto-cue template to the open crate.
 */
export function AutoCuesDialog({ open, space, crate, onClose, onLocked }: AutoCuesDialogProps) {
  const [reply, setReply] = useState<AutoCuesReply | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{ count: number; snapshot: string } | null>(null);
  const [undone, setUndone] = useState(false);

  useEffect(() => {
    if (!open || crate === null) return;
    let cancel = false;
    setLoading(true);
    setError("");
    setReply(null);
    setDone(null);
    setUndone(false);
    postJSON<AutoCuesReply>("/api/auto-cues", autoCuesBody("preview", space, crate))
      .then((body) => {
        if (cancel) return;
        setReply(body);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (cancel) return;
        setError(failureOf(err).message);
        setLoading(false);
      });
    return () => {
      cancel = true;
    };
  }, [open, space, crate]);

  async function apply(): Promise<void> {
    if (crate === null) return;
    setBusy(true);
    setError("");
    try {
      const body = await postJSON<AutoCuesReply>("/api/auto-cues", autoCuesBody("apply", space, crate));
      setReply(body);
      if (body.written && body.snapshot_id) {
        setDone({ count: body.written_ids?.length ?? 0, snapshot: body.snapshot_id });
      }
    } catch (err: unknown) {
      const failure = failureOf(err);
      setError(failure.message);
      if (failure.status === 409) onLocked?.(err);
    } finally {
      setBusy(false);
    }
  }

  async function undo(): Promise<void> {
    if (!done) return;
    setBusy(true);
    setError("");
    try {
      await postJSON("/api/auto-cues", { action: "undo", confirm: true, snapshot_id: done.snapshot });
      setUndone(true);
    } catch (err: unknown) {
      const failure = failureOf(err);
      setError(failure.message);
      if (failure.status === 409) onLocked?.(err);
    } finally {
      setBusy(false);
    }
  }

  const ready = reply?.tracks.filter((track) => track.status === "ready") ?? [];
  let summary = "";
  if (loading) summary = t("autoCues.loading");
  else if (error) summary = error;
  else if (undone) summary = t("autoCues.undone");
  else if (done) summary = t("autoCues.done", { count: done.count });
  else if (reply) summary = autoCuesSummary(reply);
  const skipped = reply && !done && !loading ? autoCuesSkipped(reply) : "";

  return (
    <Dialog
      open={open}
      onClose={(_event, reason) => {
        if (reason === "backdropClick") return;
        onClose();
      }}
      aria-labelledby="auto-cues-title"
      fullWidth
      maxWidth="sm"
    >
      <DialogTitle id="auto-cues-title">{t("autoCues.title")}</DialogTitle>
      <DialogContent>
        <DialogContentText id="auto-cues-summary" aria-live="polite">
          {summary}
        </DialogContentText>
        {skipped ? <DialogContentText id="auto-cues-skipped">{skipped}</DialogContentText> : null}
        {!done && ready.length ? (
          <ul id="auto-cues-list" className="auto-cues-list" aria-label={t("autoCues.listLabel")}>
            {ready.slice(0, LIST_LIMIT).map((track) => (
              <li key={track.id}>
                <strong>{track.name}</strong>
                {track.artist ? ` — ${track.artist}` : ""}
                <br />
                <span className="auto-cues-times">{autoCuesLine(track, (ms) => lengthLabel(ms))}</span>
              </li>
            ))}
            {ready.length > LIST_LIMIT ? (
              <li>{t("autoCues.more", { count: ready.length - LIST_LIMIT })}</li>
            ) : null}
          </ul>
        ) : null}
      </DialogContent>
      <DialogActions>
        {done && !undone ? (
          <Button
            id="auto-cues-undo"
            type="button"
            ref={tooltipRef(tips.autoCuesUndo)}
            disabled={busy}
            onClick={() => {
              void undo();
            }}
          >
            {t("autoCues.undo")}
          </Button>
        ) : null}
        <Button id="auto-cues-cancel" type="button" ref={tooltipRef(tips.autoCuesClose)} onClick={onClose}>
          {done ? t("common.close") : t("common.cancel")}
        </Button>
        {done ? null : (
          <Button
            id="auto-cues-apply"
            type="button"
            variant="contained"
            ref={tooltipRef(tips.autoCuesApply)}
            disabled={loading || busy || error !== "" || !autoCuesCanApply(reply)}
            onClick={() => {
              void apply();
            }}
          >
            {t("autoCues.apply")}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
