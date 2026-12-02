/**
 * Played tonight mark and the buttons that change it.
 *
 * The chip is the visible mark. Mark and clear write the session file.
 * Save crate and undo are the library write.
 */

import { useState, type JSX } from "react";
import { t } from "../lib/i18n";
import {
  clearPlayedTonight,
  markPlayedTonight,
  playedTonightSpace,
  savePlayedTonightCrate,
  undoPlayedTonightCrate,
  usePlayedTonight,
} from "../lib/played-tonight";
import { setNotice } from "../lib/ui/notice-store";
import { tooltipRef } from "../lib/ui/tooltip";
import { tips } from "../lib/ui/tooltip-strings";

/**
 * Chip for a track that is played tonight.
 *
 * Hidden when the id is not in the set. History rows pass `entry` and
 * stay unmarked, because that id is not a library asset id.
 *
 * @param trackId Asset id.
 * @param entry True on a history row.
 */
export function PlayedTonightMark({
  trackId,
  entry = false,
}: {
  trackId: number;
  entry?: boolean;
}): JSX.Element | null {
  const night = usePlayedTonight();
  if (entry || !night.ids.has(trackId)) return null;
  return (
    <span
      className="played-tonight-mark"
      tabIndex={0}
      aria-label={t("playedTonight.mark")}
      ref={tooltipRef(tips.playedTonightMark)}
    >
      <span className="played-tonight-word" aria-hidden="true">{t("playedTonight.mark")}</span>
    </span>
  );
}

/**
 * Mark, clear, save, and undo for one track.
 *
 * `bar` keeps mark and clear. `detail` also offers the crate.
 *
 * @param trackId Asset id. Null hides the controls.
 * @param variant Where the controls sit.
 */
export function PlayedTonightControls({
  trackId,
  variant,
}: {
  trackId: number | null;
  variant: "bar" | "detail";
}): JSX.Element | null {
  const night = usePlayedTonight();
  const [busy, setBusy] = useState(false);
  if (trackId === null) return null;
  const inOverlay = night.overlay.has(trackId);
  const label = inOverlay ? t("playedTonight.clear") : t("playedTonight.markAction");
  const tip = inOverlay ? tips.playedTonightClear : tips.playedTonightButton;

  async function run(task: () => Promise<void>): Promise<void> {
    if (busy) return;
    setBusy(true);
    try {
      await task();
    } catch (error) {
      const message = error instanceof Error ? error.message : t("error.internal");
      setNotice(message, "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="played-tonight-controls">
      <PlayedTonightMark trackId={trackId} />
      <button
        type="button"
        className="played-tonight-button"
        aria-label={label}
        ref={tooltipRef(tip)}
        disabled={busy}
        onClick={() => {
          const space = playedTonightSpace();
          void run(() =>
            inOverlay ? clearPlayedTonight(trackId, space) : markPlayedTonight(trackId, space),
          );
        }}
      >
        {label}
      </button>
      {variant === "detail" ? (
        <button
          type="button"
          className="played-tonight-button"
          aria-label={t("playedTonight.save")}
          ref={tooltipRef(tips.playedTonightSave)}
          disabled={busy}
          onClick={() => {
            void run(() => savePlayedTonightCrate(playedTonightSpace()));
          }}
        >
          {t("playedTonight.save")}
        </button>
      ) : null}
      {variant === "detail" && night.canUndo ? (
        <button
          type="button"
          className="played-tonight-button"
          aria-label={t("playedTonight.undo")}
          ref={tooltipRef(tips.playedTonightUndo)}
          disabled={busy}
          onClick={() => {
            void run(() => undoPlayedTonightCrate(playedTonightSpace()));
          }}
        >
          {t("playedTonight.undo")}
        </button>
      ) : null}
    </span>
  );
}
