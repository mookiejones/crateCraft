/**
 * Flag venue repeats in the open crate and build a Fresh crate (#520).
 *
 * Flagging is a read-only view. Building the Fresh crate asks first, then
 * writes while Serato is quit. Undo puts that snapshot back.
 */

import { useEffect, useState, type JSX } from "react";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import { tooltipRef } from "./tooltip-ref";
import { failureOf } from "../lib/api";
import { isQueuedWrite } from "../lib/crates/queue-notice";
import {
  createFreshCrate,
  loadVenueFlags,
  loadVenueSessions,
  previewFreshUndo,
  undoFreshCrate,
  type VenueRepeatReport,
} from "../lib/history/venue-repeat";
import { t } from "../lib/i18n";
import { openConfirm } from "../lib/ui/shared-dialog";
import { tips } from "../lib/ui/tooltip-strings";

export type VenueRepeatDialogProps = {
  open: boolean;
  space: string;
  crate: number | null;
  onClose: () => void;
  onLocked?: (error: unknown) => void;
};

/**
 * Venue picker, repeat list, and Fresh crate actions for one crate.
 */
export function VenueRepeatDialog({
  open,
  space,
  crate,
  onClose,
  onLocked,
}: VenueRepeatDialogProps): JSX.Element {
  const [venues, setVenues] = useState<string[]>([]);
  const [venue, setVenue] = useState("");
  const [days, setDays] = useState(90);
  const [report, setReport] = useState<VenueRepeatReport | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [snapshot, setSnapshot] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancel = false;
    setError("");
    setReport(null);
    void loadVenueSessions(space)
      .then((body) => {
        if (cancel) return;
        const names = body.venues ?? [];
        setVenues(names);
        setVenue((current) => current || names[0] || "");
        setSnapshot(body.snapshot_id ?? null);
      })
      .catch((caught: unknown) => {
        if (cancel) return;
        setError(failureOf(caught).message);
      });
    return () => {
      cancel = true;
    };
  }, [open, space]);

  useEffect(() => {
    if (!open || crate === null || !venue.trim()) {
      setReport(null);
      return;
    }
    let cancel = false;
    setLoading(true);
    setError("");
    void loadVenueFlags(space, crate, venue.trim(), days)
      .then((body) => {
        if (cancel) return;
        setReport(body);
        setSnapshot(body.snapshot_id ?? snapshot);
        setLoading(false);
      })
      .catch((caught: unknown) => {
        if (cancel) return;
        setError(failureOf(caught).message);
        setLoading(false);
      });
    return () => {
      cancel = true;
    };
  }, [open, space, crate, venue, days]);

  async function build(): Promise<void> {
    if (crate === null || !venue.trim() || busy) return;
    const count = report?.fresh_count ?? 0;
    const ok = await openConfirm({
      title: t("venueRepeat.freshTitle", { venue: venue.trim() }),
      message: t("venueRepeat.confirmFresh", { count, venue: venue.trim() }),
      confirmLabel: t("venueRepeat.build"),
    });
    if (!ok) return;
    setBusy(true);
    try {
      const made = await createFreshCrate(space, crate, venue.trim(), days);
      if (isQueuedWrite(made)) {
        setError(t("venueRepeat.queued"));
        return;
      }
      setReport(made);
      setSnapshot(made.snapshot_id ?? null);
    } catch (caught: unknown) {
      if (failureOf(caught).status === 409) onLocked?.(caught);
      setError(failureOf(caught).message);
    } finally {
      setBusy(false);
    }
  }

  async function undo(): Promise<void> {
    if (busy) return;
    const probe = await previewFreshUndo(space);
    const id = probe.snapshot_id;
    if (!id) {
      setError(t("venueRepeat.undoMissing"));
      return;
    }
    const ok = await openConfirm({
      title: t("venueRepeat.undo"),
      message: t("venueRepeat.confirmUndo"),
      confirmLabel: t("venueRepeat.undo"),
    });
    if (!ok) return;
    setBusy(true);
    try {
      const undone = await undoFreshCrate(space, id);
      if (isQueuedWrite(undone)) {
        setError(t("venueRepeat.queued"));
        return;
      }
      setSnapshot(null);
    } catch (caught: unknown) {
      if (failureOf(caught).status === 409) onLocked?.(caught);
      setError(failureOf(caught).message);
    } finally {
      setBusy(false);
    }
  }

  const repeats = report?.repeats ?? [];
  const fresh = report?.fresh ?? [];

  return (
    <Dialog open={open} onClose={onClose} aria-labelledby="venue-repeat-title">
      <DialogTitle id="venue-repeat-title">{t("venueRepeat.title")}</DialogTitle>
      <DialogContent>
        <DialogContentText>{t("venueRepeat.help")}</DialogContentText>
        {crate === null ? <p>{t("venueRepeat.needsCrate")}</p> : null}
        <label className="venue-repeat-field" htmlFor="venue-repeat-venue">
          <span>{t("venueRepeat.venueLabel")}</span>
          <input
            id="venue-repeat-venue"
            type="text"
            list="venue-repeat-venues"
            value={venue}
            maxLength={80}
            aria-label={t("venueRepeat.venueLabel")}
            ref={tooltipRef(tips.venueRepeatPick)}
            onChange={(event) => setVenue(event.target.value)}
          />
        </label>
        <datalist id="venue-repeat-venues">
          {venues.map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>
        <label className="venue-repeat-field" htmlFor="venue-repeat-days">
          <span>{t("venueRepeat.daysLabel")}</span>
          <input
            id="venue-repeat-days"
            type="number"
            min={1}
            max={3650}
            value={days}
            aria-label={t("venueRepeat.daysLabel")}
            ref={tooltipRef(tips.venueRepeatDays)}
            onChange={(event) => setDays(Number(event.target.value) || 90)}
          />
        </label>
        {loading ? <p>{t("venueRepeat.loading")}</p> : null}
        {error ? <p role="alert">{error}</p> : null}
        {report ? (
          <>
            <h3>{t("venueRepeat.repeatsHeading")}</h3>
            {repeats.length === 0 ? (
              <p>{t("venueRepeat.noRepeats")}</p>
            ) : (
              <ul>
                {repeats.map((row) => (
                  <li key={row.id}>
                    {t("venueRepeat.repeatLine", {
                      title: row.name,
                      artist: row.artist,
                      date: row.last_played || t("venueRepeat.unknownDate"),
                    })}
                  </li>
                ))}
              </ul>
            )}
            <h3>{t("venueRepeat.freshHeading", { venue: venue.trim() })}</h3>
            {fresh.length === 0 ? (
              <p>{t("venueRepeat.noFresh")}</p>
            ) : (
              <ul>
                {fresh.map((row) => (
                  <li key={row.id}>
                    {row.artist ? `${row.name} — ${row.artist}` : row.name}
                  </li>
                ))}
              </ul>
            )}
          </>
        ) : null}
      </DialogContent>
      <DialogActions>
        <Button
          id="venue-repeat-build"
          type="button"
          disabled={busy || crate === null || !venue.trim() || (report?.fresh_count ?? 0) === 0}
          aria-label={t("venueRepeat.build")}
          ref={tooltipRef(tips.venueRepeatBuild)}
          onClick={() => void build()}
        >
          {t("venueRepeat.build")}
        </Button>
        <Button
          id="venue-repeat-undo"
          type="button"
          disabled={busy || !snapshot}
          aria-label={t("venueRepeat.undo")}
          ref={tooltipRef(tips.venueRepeatUndo)}
          onClick={() => void undo()}
        >
          {t("venueRepeat.undo")}
        </Button>
        <Button
          id="venue-repeat-close"
          type="button"
          aria-label={t("common.close")}
          ref={tooltipRef(tips.venueRepeatClose)}
          onClick={onClose}
        >
          {t("common.close")}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
