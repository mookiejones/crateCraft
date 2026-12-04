/**
 * Compact waveform in a crate list row (#541).
 *
 * Clicking a point plays that track from there in the in-window player.
 * The thumbnail comes from the local waveform cache only; a track with no
 * cached waveform shows nothing. Playback does not write the file or Serato.
 */

import { useRef, useState, type MouseEvent, type KeyboardEvent } from "react";
import { t } from "../lib/i18n";
import { playFrom } from "../lib/player/player";
import { loadThumb, previewSeconds, type WaveThumb } from "../lib/tracks/wave-preview";
import { tooltipRef } from "../lib/ui/tooltip";
import { tips } from "../lib/ui/tooltip-strings";

export type WavePreviewProps = {
  trackId: number;
  name: string;
  space: string;
  /** Length from the library row, used when the cache has none. */
  lengthMs: number | null;
};

/**
 * One row's preview strip.
 *
 * The cached thumbnail is fetched on first hover or focus, so painting a
 * long list makes no requests. Until then, and when the waveform is not
 * cached, a flat line stands in and a click still plays from that point.
 */
export function WavePreview({ trackId, name, space, lengthMs }: WavePreviewProps) {
  const [thumb, setThumb] = useState<WaveThumb | null>(null);
  const asked = useRef(false);
  const duration = (thumb?.available && thumb.duration_ms) || lengthMs || 0;
  const points = thumb?.available ? thumb.points : [];
  const count = points.length || 1;
  if (duration <= 0 && !points.length) return null;

  function wake(): void {
    if (asked.current) return;
    asked.current = true;
    void loadThumb(trackId, space).then(setThumb);
  }

  function start(fraction: number): void {
    playFrom(trackId, previewSeconds(fraction, duration));
  }

  function onClick(event: MouseEvent<HTMLButtonElement>): void {
    event.stopPropagation();
    const box = event.currentTarget.getBoundingClientRect();
    start(box.width > 0 ? (event.clientX - box.left) / box.width : 0);
  }

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>): void {
    // Number keys 1–9 jump to 10%–90%; Enter and Space start at 0.
    if (/^[1-9]$/.test(event.key)) {
      event.preventDefault();
      event.stopPropagation();
      start(Number(event.key) / 10);
    }
  }

  return (
    <button
      type="button"
      className="wave-preview"
      data-wave-preview={String(trackId)}
      aria-label={t("wavePreview.label", { name })}
      ref={tooltipRef(tips.wavePreview)}
      data-wave-ready={points.length ? "true" : "false"}
      onClick={onClick}
      onKeyDown={onKeyDown}
      onPointerEnter={wake}
      onFocus={wake}
    >
      <svg viewBox={`0 0 ${count} 32`} preserveAspectRatio="none" aria-hidden="true" focusable="false">
        {points.length
          ? points.map((value, index) => {
            const height = Math.max(1, (value / 255) * 30);
            return <rect key={index} x={index + 0.1} width={0.8} y={16 - height / 2} height={height} />;
          })
          : <rect x={0} width={1} y={15.5} height={1} />}
      </svg>
    </button>
  );
}
