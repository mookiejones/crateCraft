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
import { failureOf, postJSON } from "../lib/api";
import {
  crateRelinkBody,
  crateRelinkCanApply,
  crateRelinkReason,
  crateRelinkSummary,
  type CrateRelinkReply,
  type CrateRelinkRow,
} from "../lib/crates/crate-relink";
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
  const [undone, setUndone] = useState(false);

  useEffect(() => {
    if (!open || crate === null) return;
    let cancel = false;
    setLoading(true);
    setError("");
    setReply(null);
    setDone(null);
    setUndone(false);
    postJSON<CrateRelinkReply>("/api/crate-relink", crateRelinkBody("preview", space, crate))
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
      const body = await postJSON<CrateRelinkReply>(
        "/api/crate-relink",
        crateRelinkBody("apply", space, crate),
      );
      setReply(body);
      if (body.written && body.snapshot_id) {
        setDone({ count: body.swap_count ?? 0, snapshot: body.snapshot_id });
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
      await postJSON("/api/crate-relink", {
        action: "undo",
        confirm: true,
        snapshot_id: done.snapshot,
      });
      setUndone(true);
    } catch (err: unknown) {
      const failure = failureOf(err);
      setError(failure.message);
      if (failure.status === 409) onLocked?.(err);
    } finally {
      setBusy(false);
    }
  }

  const rows = reply?.crates?.[0]?.rows ?? [];
  let summary = "";
  if (loading) summary = t("crateRelink.loading");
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
        {!done && rows.length ? (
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
        {!done && reply && rows.length === 0 && !loading ? (
          <DialogContentText id="crate-relink-empty">{t("crateRelink.empty")}</DialogContentText>
        ) : null}
      </DialogContent>
      <DialogActions>
        {done && !undone ? (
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
          {done ? t("common.close") : t("common.cancel")}
        </Button>
        {done ? null : (
          <Button
            id="crate-relink-apply"
            type="button"
            variant="contained"
            ref={tooltipRef(tips.crateRelinkApply)}
            disabled={loading || busy || error !== "" || !state.writable || !crateRelinkCanApply(reply)}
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
