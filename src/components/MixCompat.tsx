/**
 * Will-mix suggestions under related tracks (#543).
 *
 * Reads GET /api/mix-compat. A track is listed only when its key and tempo
 * both fit the open track. Rankings are cached beside settings; Rebuild
 * drops that cache. Nothing is written to Serato.
 */

import { useEffect, useState } from "react";
import { failureOf, postJSON, readJSONOr } from "../lib/api";
import { t } from "../lib/i18n";
import { play } from "../lib/player/player";
import { mixCompatUrl, mixReason, type MixCompatReply } from "../lib/tracks/mix-compat";
import { tooltipRef } from "../lib/ui/tooltip";
import { mixPrelisten, tips } from "../lib/ui/tooltip-strings";

export type MixCompatProps = {
  trackId: number;
  path: string;
  space: string;
  crate: number | null;
};

/**
 * Ranked list of tracks that mix with the open one, plus Rebuild.
 */
export function MixCompat({ trackId, path, space, crate }: MixCompatProps) {
  const [reply, setReply] = useState<MixCompatReply | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);

  useEffect(() => {
    if (!path) return;
    let cancelled = false;
    setBusy(true);
    setError("");
    void (async () => {
      try {
        const response = await fetch(mixCompatUrl(path, space, crate));
        const body = await readJSONOr<MixCompatReply>(response, { path, cached: false, built_at: null, suggestions: [] });
        if (cancelled) return;
        if (!response.ok) throw new Error(t("mixCompat.loadFailed"));
        setReply(body);
      } catch (err: unknown) {
        if (!cancelled) setError(failureOf(err).message);
      } finally {
        if (!cancelled) setBusy(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [path, space, crate, trackId, round]);

  async function rebuild(): Promise<void> {
    setBusy(true);
    try {
      await postJSON("/api/mix-compat", { action: "rebuild" });
      setRound((value) => value + 1);
    } catch (err: unknown) {
      setError(failureOf(err).message);
      setBusy(false);
    }
  }

  const rows = reply?.suggestions ?? [];
  let note = "";
  if (busy) note = t("mixCompat.loading");
  else if (error) note = error;
  else if (reply) note = rows.length ? t("mixCompat.intro") : t("mixCompat.none");

  return (
    <div className="mix-compat" data-mix-compat="">
      <h4 className="detail-kicker mix-compat-heading">{t("mixCompat.heading")}</h4>
      <p className="detail-kicker" aria-live="polite">{note}</p>
      {!busy && rows.length ? (
        <ul className="related-list" aria-label={t("mixCompat.heading")}>
          {rows.map((row) => {
            const name = row.title || t("track.untitled");
            return (
              <li key={row.asset_id} className="related-row">
                <div>
                  <span>{row.artist ? `${name} · ${row.artist}` : name}</span>
                  <p className="related-meta">{mixReason(row)}</p>
                </div>
                <button
                  type="button"
                  className="text-button"
                  data-mix-play={String(row.asset_id)}
                  aria-label={t("mixCompat.prelistenNamed", { name })}
                  ref={tooltipRef(mixPrelisten(name))}
                  onClick={() => play(row.asset_id)}
                >
                  {t("related.prelisten")}
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}
      <button
        type="button"
        className="text-button"
        data-mix-rebuild=""
        ref={tooltipRef(tips.mixRebuild)}
        disabled={busy}
        onClick={() => void rebuild()}
      >
        {t("mixCompat.rebuild")}
      </button>
    </div>
  );
}
