/**
 * Swap streaming rows in the open crate for matching local files (#646).
 *
 * Preview posts when the dialog opens and writes nothing. Apply swaps each
 * proposed row in place after confirm. Undo puts the preimage back.
 */

import { useEffect, useState } from "react";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import { tooltipRef } from "./tooltip-ref";
import { failureOf, postJSON, seratoFrom } from "../lib/api";
import { bridge } from "../lib/bridge";
import {
  crateRelinkBody,
  crateRelinkCanApply,
  crateRelinkReason,
  crateRelinkSummary,
  type CrateRelinkReply,
  type CrateRelinkRow,
} from "../lib/crates/crate-relink";
import { isQueuedWrite } from "../lib/crates/queue-notice";
import { t } from "../lib/i18n";
import { state } from "../lib/state";
import { tips } from "../lib/ui/tooltip-strings";

const LIST_LIMIT = 50;

export type CrateRelinkDialogProps = {
  open: boolean;
  space: string;
  crate: number | null;
  onClose: () => void;
  onLocked?: (error: unknown) => void;
};

function trackLabel(row: CrateRelinkRow): string {
  if (row.artist) return `${row.artist} — ${row.title}`;
  return row.title || t("crateRelink.untitled");
}

function lockIfSeratoOpen(error: unknown, onLocked?: (error: unknown) => void): void {
  if (failureOf(error).status === 409 && seratoFrom(error)) onLocked?.(error);
}

/**
 * Preview, apply, and undo an in-place streaming swap for one crate.
 */
export function CrateRelinkDialog({
  open,
  space,
  crate,
  onClose,
  onLocked,
}: CrateRelinkDialogProps) {
  const [reply, setReply] = useState<CrateRelinkReply | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{ count: number; snapshot: string } | null>(null);
  const [undoId, setUndoId] = useState<string | null>(null);
  const [undone, setUndone] = useState(false);
  const [queued, setQueued] = useState(false);

  useEffect(() => {
    if (!open || crate === null) return;
    let cancel = false;
    setLoading(true);
    setError("");
    setReply(null);
    setDone(null);
    setUndoId(null);
    setUndone(false);
    setQueued(false);
    postJSON<CrateRelinkReply>("/api/crate-relink", crateRelinkBody("preview", space, crate))
      .then(async (body) => {
        if (cancel) return;
        setReply(body);
        try {
          const probe = await postJSON<CrateRelinkReply>("/api/crate-relink", {
            action: "undo",
            confirm: false,
            space,
          });
          if (!cancel && typeof probe.snapshot_id === "string" && probe.snapshot_id) {
            setUndoId(probe.snapshot_id);
          }
        } catch {
          // A missing undo record is not a preview failure.
        }
        if (!cancel) setLoading(false);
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
      const body = await postJSON<CrateRelinkReply>(
        "/api/crate-relink",
        crateRelinkBody("apply", space, crate),
      );
      if (isQueuedWrite(body)) {
        setQueued(true);
        setError(t("gigLock.queued"));
        return;
      }
      setReply(body);
      if (body.written && body.snapshot_id) {
        setDone({ count: body.swap_count ?? 0, snapshot: body.snapshot_id });
        setUndoId(body.snapshot_id);
        await bridge.reloadLibrary();
      }
    } catch (err: unknown) {
      const failure = failureOf(err);
      setError(failure.message);
      lockIfSeratoOpen(err, onLocked);
    } finally {
      setBusy(false);
    }
  }

  async function undo(): Promise<void> {
    const snapshot = done?.snapshot ?? undoId;
    if (!snapshot) return;
    setBusy(true);
    setError("");
    try {
      const body = await postJSON<CrateRelinkReply>("/api/crate-relink", {
        action: "undo",
        confirm: true,
        snapshot_id: snapshot,
      });
      if (isQueuedWrite(body)) {
        setQueued(true);
        setError(t("gigLock.queued"));
        return;
      }
      setUndone(true);
      setUndoId(null);
      await bridge.reloadLibrary();
    } catch (err: unknown) {
      const failure = failureOf(err);
      setError(failure.message);
      lockIfSeratoOpen(err, onLocked);
    } finally {
      setBusy(false);
    }
  }

  const rows = reply?.crates?.[0]?.rows ?? [];
  const canUndo = !undone && Boolean(done?.snapshot ?? undoId);
  let summary = "";
  if (loading) summary = t("crateRelink.loading");
  else if (queued) summary = t("gigLock.queued");
  else if (error) summary = error;
  else if (undone) summary = t("crateRelink.undone");
  else if (done) summary = t("crateRelink.done", { count: done.count });
  else if (reply) summary = crateRelinkSummary(reply);

  return (
    <Dialog
      open={open}
      onClose={(_event, reason) => {
        if (reason === "backdropClick") return;
        onClose();
      }}
      aria-labelledby="crate-relink-title"
      fullWidth
      maxWidth="sm"
    >
      <DialogTitle id="crate-relink-title">{t("crateRelink.title")}</DialogTitle>
      <DialogContent>
        <DialogContentText id="crate-relink-safety">{t("crateRelink.safety")}</DialogContentText>
        <DialogContentText id="crate-relink-summary" aria-live="polite">
          {summary}
        </DialogContentText>
        {!done && !queued && rows.length ? (
          <ul id="crate-relink-list" aria-label={t("crateRelink.listLabel")}>
            {rows.slice(0, LIST_LIMIT).map((row) => (
              <li key={row.membership_id}>
                <strong>{trackLabel(row)}</strong>
                <br />
                <span>{crateRelinkReason(row)}</span>
              </li>
            ))}
            {rows.length > LIST_LIMIT ? (
              <li>{t("crateRelink.more", { count: rows.length - LIST_LIMIT })}</li>
            ) : null}
          </ul>
        ) : null}
        {!done && !queued && reply && rows.length === 0 && !loading ? (
          <DialogContentText id="crate-relink-empty">{t("crateRelink.empty")}</DialogContentText>
        ) : null}
      </DialogContent>
      <DialogActions>
        {canUndo ? (
          <Button
            id="crate-relink-undo"
            type="button"
            ref={tooltipRef(tips.crateRelinkUndo)}
            disabled={busy}
            onClick={() => {
              void undo();
            }}
          >
            {t("crateRelink.undo")}
          </Button>
        ) : null}
        <Button
          id="crate-relink-cancel"
          type="button"
          ref={tooltipRef(tips.crateRelinkCancel)}
          onClick={onClose}
        >
          {done || undone ? t("common.close") : t("common.cancel")}
        </Button>
        {done || undone ? null : (
          <Button
            id="crate-relink-apply"
            type="button"
            variant="contained"
            ref={tooltipRef(tips.crateRelinkApply)}
            disabled={
              loading || busy || queued || error !== "" || !state.writable || !crateRelinkCanApply(reply)
            }
            onClick={() => {
              void apply();
            }}
          >
            {t("crateRelink.apply")}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
