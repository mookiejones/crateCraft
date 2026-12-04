/**
 * Ready loudness block (#544): tracks far from the crate's loudness.
 *
 * Read-only. Measure loudness asks the gig check to decode files that have
 * no cached value; audio is opened read-only and the cache sits beside
 * settings. Structure flags wait for section analysis (#16).
 */

import type { GigLoudness as GigLoudnessPayload } from "../lib/api-types";
import { useGig } from "../containers/GigContext";
import { t } from "../lib/i18n";
import { loudnessOutlierLine, loudnessSummary } from "../lib/gig/loudness-view";
import { tooltipRef } from "../lib/ui/tooltip";
import { tips } from "../lib/ui/tooltip-strings";

export type GigLoudnessProps = { loudness: GigLoudnessPayload };

/** Crate loudness summary, outliers, and the Measure loudness button. */
export function GigLoudness({ loudness }: GigLoudnessProps) {
  const gig = useGig();
  return (
    <section id="gig-loudness" className="gig-loudness" aria-labelledby="gig-loudness-heading">
      <h4 id="gig-loudness-heading" className="detail-kicker">{t("gig.loudnessHeading")}</h4>
      <p className="gig-note" role="status">{loudnessSummary(loudness)}</p>
      {loudness.outliers.length
        ? (
          <ul className="gig-loudness-list">
            {loudness.outliers.map((row) => <li key={row.path}>{loudnessOutlierLine(row)}</li>)}
          </ul>
        )
        : null}
      {loudness.unmeasured
        ? <p className="gig-note">{t("gig.loudnessUnmeasured", { count: loudness.unmeasured })}</p>
        : null}
      {loudness.unreadable
        ? <p className="gig-note">{t("gig.loudnessUnreadable", { count: loudness.unreadable })}</p>
        : null}
      <p className="gig-note">{t("gig.structureUnavailable")}</p>
      {loudness.unmeasured
        ? (
          <button
            type="button"
            id="gig-measure-loudness"
            ref={tooltipRef(tips.gigMeasureLoudness)}
            onClick={() => gig.measureLoudness()}
          >
            {t("gig.measureLoudness")}
          </button>
        )
        : null}
    </section>
  );
}
