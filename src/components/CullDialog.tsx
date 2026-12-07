/**
 * Keep-or-cull pass for one crate (#527).
 *
 * The keep-or-cull idea is from SongSwipe (MIT). This dialog does not
 * reuse that source. Cull marks tracks for one batch. Confirm adds those
 * tracks to a crate named Cull. It does not delete files or rewrite audio.
 */

import { useEffect, useRef, useState } from "react";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import { tooltipRef } from "./tooltip-ref";
import { failureOf, postJSON, readJSONOr } from "../lib/api";
import {
  confirmEnabled,
  type CullList,
  type CullTrack,
  type CullWrite,
} from "../lib/crates/cull";
import { t } from "../lib/i18n";
import { pause, playFrom, subscribe } from "../lib/player/player";
import { tips } from "../lib/ui/tooltip-strings";

export type CullDialogProps = {
  open: boolean;
  space: string;
  crate: number | null;
  onClose: () => void;
  /** Called after a 409 so the page can lock writes. */
  onLocked?: (error: unknown) => void;
};

type StopAt = { trackId: number; until: number; armed: boolean };

/**
 * Review one crate track at a time, then write the culled ids.
 */
export function CullDialog({ open, space, crate, onClose, onLocked }: CullDialogProps) {
  const [tracks, setTracks] = useState<CullTrack[]>([]);
  const [index, setIndex] = useState(0);
  const [culled, setCulled] = useState<number[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [undone, setUndone] = useState(false);
  const stopRef = useRef<StopAt | null>(null);
  const started = useRef(false);

  function stopPreview(): void {
    stopRef.current = null;
    if (started.current) {
      pause();
      started.current = false;
    }
  }

  useEffect(() => {
    if (!open) {
      stopRef.current = null;
      if (started.current) {
        pause();
        started.current = false;
      }
      return;
    }
    return subscribe((snap) => {
      const stop = stopRef.current;
      if (!stop || snap.trackId !== stop.trackId) return;
      if (!stop.armed) {
        if (snap.currentTime <= 0.5) stop.armed = true;
        return;
      }
      if (snap.currentTime >= stop.until) {
        stopRef.current = null;
        pause();
        started.current = false;
      }
    });
  }, [open]);

  useEffect(() => {
    if (!open || crate === null) return;
    let cancel = false;
    setLoading(true);
    setError("");
    setTracks([]);
    setIndex(0);
    setCulled([]);
    setSaved(null);
    setUndone(false);
    const params = new URLSearchParams({ space, crate: String(crate) });
    fetch(`/api/cull?${params.toString()}`)
      .then(async (response) => {
        const payload = await readJSONOr<CullList & { error?: string }>(response, {
          crate,
          tracks: [],
        });
        if (!response.ok) throw new Error(payload.error || t("error.requestFailed"));
        return payload;
      })
      .then((body) => {
        if (cancel) return;
        setTracks(body.tracks);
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

  const track = tracks[index] ?? null;
  const atEnd = !loading && error === "" && tracks.length > 0 && track === null;
  const barsOff = track?.bars_32_reason != null;
  const dropOff = track?.drop_reason != null;

  function mark(keep: boolean): void {
    if (!track || busy || saved) return;
    stopPreview();
    setCulled((prev) => {
      if (keep) return prev.filter((id) => id !== track.id);
      return prev.includes(track.id) ? prev : [...prev, track.id];
    });
    setIndex((current) => current + 1);
  }

  function playIntro(): void {
    if (!track) return;
    stopRef.current = null;
    started.current = true;
    playFrom(track.id, track.intro_seconds);
  }

  function playBars(): void {
    if (!track || track.bars_32_seconds == null) return;
    started.current = true;
    stopRef.current = {
      trackId: track.id,
      until: track.intro_seconds + track.bars_32_seconds,
      armed: false,
    };
    playFrom(track.id, track.intro_seconds);
  }

  function playDrop(): void {
    if (!track || track.drop_seconds == null) return;
    stopRef.current = null;
    started.current = true;
    playFrom(track.id, track.drop_seconds);
  }

  async function confirm(): Promise<void> {
    if (crate === null || !confirmEnabled(culled.length)) return;
    setBusy(true);
    setError("");
    stopPreview();
    try {
      const body = await postJSON<CullWrite>("/api/cull", {
        action: "apply",
        confirm: true,
        space,
        crate,
        ids: culled,
      });
      if (body.written && body.snapshot_id) setSaved(body.snapshot_id);
      else setError(t("cull.nothingNew"));
    } catch (err: unknown) {
      const failure = failureOf(err);
      setError(failure.message);
      if (failure.status === 409) onLocked?.(err);
    } finally {
      setBusy(false);
    }
  }

  async function undo(): Promise<void> {
    if (!saved) return;
    setBusy(true);
    setError("");
    try {
      await postJSON("/api/cull", { action: "undo", confirm: true, snapshot_id: saved });
      setUndone(true);
    } catch (err: unknown) {
      const failure = failureOf(err);
      setError(failure.message);
      if (failure.status === 409) onLocked?.(err);
    } finally {
      setBusy(false);
    }
  }

  let status = "";
  if (loading) status = t("cull.loading");
  else if (undone) status = t("cull.undone");
  else if (saved) status = t("cull.saved");
  else if (error) status = error;
  else if (tracks.length === 0) status = t("cull.empty");
  else if (atEnd) status = t("cull.doneSwipe");

  return (
    <Dialog
      open={open}
      onClose={(_event, reason) => {
        if (reason === "backdropClick") return;
        stopPreview();
        onClose();
      }}
      aria-labelledby="cull-title"
      fullWidth
      maxWidth="sm"
    >
      <DialogTitle id="cull-title">{t("cull.title")}</DialogTitle>
      <DialogContent>
        <DialogContentText id="cull-safety">{t("cull.safety")}</DialogContentText>
        <DialogContentText id="cull-count" aria-live="polite">
          {t("cull.count", { count: culled.length })}
        </DialogContentText>
        {status ? (
          <DialogContentText id="cull-status" aria-live="polite">
            {status}
          </DialogContentText>
        ) : null}
        {track ? (
          <DialogContentText id="cull-track">
            <strong>{track.title || t("cull.untitled")}</strong>
            {track.artist ? ` — ${track.artist}` : ""}
            <br />
            {t("cull.position", { index: index + 1, total: tracks.length })}
          </DialogContentText>
        ) : null}
        {track && barsOff ? <DialogContentText id="cull-no-bpm">{t("cull.noBpm")}</DialogContentText> : null}
        {track && dropOff ? <DialogContentText id="cull-no-cue">{t("cull.noHotCue")}</DialogContentText> : null}
      </DialogContent>
      <DialogActions>
        {track && !saved ? (
          <Button id="cull-keep" type="button" ref={tooltipRef(tips.cullKeep)} disabled={busy} onClick={() => mark(true)}>
            {t("cull.keep")}
          </Button>
        ) : null}
        {track && !saved ? (
          <Button id="cull-mark" type="button" ref={tooltipRef(tips.cullMark)} disabled={busy} onClick={() => mark(false)}>
            {t("cull.cull")}
          </Button>
        ) : null}
        {track && !saved ? (
          <Button id="cull-intro" type="button" ref={tooltipRef(tips.cullIntro)} disabled={busy} onClick={playIntro}>
            {t("cull.intro")}
          </Button>
        ) : null}
        {track && !saved ? (
          <Button
            id="cull-bars"
            type="button"
            ref={tooltipRef(barsOff ? tips.cullBarsDisabled : tips.cullBars)}
            disabled={busy || barsOff}
            onClick={playBars}
          >
            {t("cull.bars")}
          </Button>
        ) : null}
        {track && !saved ? (
          <Button
            id="cull-drop"
            type="button"
            ref={tooltipRef(dropOff ? tips.cullDropDisabled : tips.cullDrop)}
            disabled={busy || dropOff}
            onClick={playDrop}
          >
            {t("cull.drop")}
          </Button>
        ) : null}
        {!saved && tracks.length > 0 ? (
          <Button
            id="cull-back"
            type="button"
            ref={tooltipRef(tips.cullBack)}
            disabled={busy || index === 0}
            onClick={() => {
              stopPreview();
              setIndex((current) => Math.max(0, current - 1));
            }}
          >
            {t("cull.back")}
          </Button>
        ) : null}
        {saved && !undone ? (
          <Button
            id="cull-undo"
            type="button"
            ref={tooltipRef(tips.cullUndo)}
            disabled={busy}
            onClick={() => {
              void undo();
            }}
          >
            {t("cull.undo")}
          </Button>
        ) : null}
        <Button
          id="cull-cancel"
          type="button"
          ref={tooltipRef(tips.cullCancel)}
          onClick={() => {
            stopPreview();
            onClose();
          }}
        >
          {saved ? t("common.close") : t("common.cancel")}
        </Button>
        {saved ? null : (
          <Button
            id="cull-confirm"
            type="button"
            variant="contained"
            ref={tooltipRef(confirmEnabled(culled.length) ? tips.cullConfirm : tips.cullConfirmOff)}
            disabled={loading || busy || error !== "" || !confirmEnabled(culled.length)}
            onClick={() => {
              void confirm();
            }}
          >
            {t("cull.confirm")}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
