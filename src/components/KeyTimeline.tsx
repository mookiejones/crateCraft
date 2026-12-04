/**
 * Key changes inside the open track (#540).
 *
 * Nothing is fetched until Show key changes: it reads the cache, and
 * analyses only when there is no saved result. Then each key segment is
 * listed with its times, with the key at the playhead while this track
 * plays, and Analyse again. Analysis runs on this
 * computer and is cached beside settings. The Serato key field is not
 * changed.
 */

import { useEffect, useState } from "react";
import { failureOf } from "../lib/api";
import { t } from "../lib/i18n";
import { getPlayerState, subscribe } from "../lib/player/player";
import {
  analyzeTimeline,
  fetchTimeline,
  redoTimeline,
  segmentAt,
  segmentLine,
  timelineSummary,
  type KeyTimelineReply,
} from "../lib/tracks/key-timeline";
import { tooltipRef } from "../lib/ui/tooltip";
import { tips } from "../lib/ui/tooltip-strings";

export type KeyTimelineProps = { trackId: number; space: string; seratoKey: string };

/** Key segments, the key now playing, and Find or Redo. */
export function KeyTimeline({ trackId, space, seratoKey }: KeyTimelineProps) {
  const [reply, setReply] = useState<KeyTimelineReply | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [player, setPlayer] = useState(() => {
    const now = getPlayerState();
    return { trackId: now.trackId, currentTime: now.currentTime };
  });
  useEffect(
    () => subscribe((next) => setPlayer({ trackId: next.trackId, currentTime: next.currentTime })),
    [],
  );

  useEffect(() => {
    setReply(null);
    setError("");
  }, [trackId, space]);

  async function run(redo: boolean): Promise<void> {
    setBusy(true);
    setError("");
    try {
      if (redo) {
        setReply(await redoTimeline(trackId, space));
        return;
      }
      const saved = await fetchTimeline(trackId, space);
      setReply(saved.available ? saved : await analyzeTimeline(trackId, space));
    } catch (err: unknown) {
      setError(failureOf(err).message);
    } finally {
      setBusy(false);
    }
  }

  const segments = reply?.available ? reply.segments ?? [] : [];
  const now = player.trackId === trackId ? segmentAt(segments, player.currentTime) : null;
  return (
    <div className="key-timeline" data-key-timeline="">
      <h4 className="detail-kicker">{t("keyTimeline.heading")}</h4>
      <p className="detail-kicker" aria-live="polite">
        {busy
          ? t("keyTimeline.working")
          : error || (reply?.available ? timelineSummary(reply, seratoKey) : t("keyTimeline.notYet"))}
      </p>
      {now ? <p className="key-now" data-key-now="">{t("keyTimeline.now", { key: now.key, name: now.name })}</p> : null}
      {segments.length ? (
        <ol className="key-segments" aria-label={t("keyTimeline.heading")}>
          {segments.map((segment) => (
            <li key={segment.start} aria-current={segment === now ? "true" : undefined}>
              {segmentLine(segment)}
            </li>
          ))}
        </ol>
      ) : null}
      {!reply?.available ? (
        <button type="button" className="text-button" data-key-analyze="" disabled={busy} ref={tooltipRef(tips.keyAnalyze)} onClick={() => void run(false)}>
          {t("keyTimeline.analyze")}
        </button>
      ) : null}
      {reply?.available ? (
        <button type="button" className="text-button" data-key-redo="" disabled={busy} ref={tooltipRef(tips.keyRedo)} onClick={() => void run(true)}>
          {t("keyTimeline.redo")}
        </button>
      ) : null}
    </div>
  );
}
