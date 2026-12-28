/**
 * Ready set-spacing block (#582): same-song versions and same-artist
 * neighbours in the selected crate. Read-only. Nothing is removed,
 * hidden, or reordered.
 */

import type { GigSetSpacing as GigSetSpacingPayload } from "../lib/api-types";
import { t } from "../lib/i18n";
import { sameArtistLine, sameSongLine, spacingSummary } from "../lib/gig/set-spacing-view";

export type GigSetSpacingProps = { spacing: GigSetSpacingPayload };

/** Crate spacing summary and the flagged pairs. */
export function GigSetSpacing({ spacing }: GigSetSpacingProps) {
  return (
    <section id="gig-set-spacing" className="gig-set-spacing" aria-labelledby="gig-set-spacing-heading">
      <h4 id="gig-set-spacing-heading" className="detail-kicker">{t("gig.spacingHeading")}</h4>
      <p className="gig-note" role="status">{spacingSummary(spacing)}</p>
      {spacing.same_song.length
        ? (
          <ul className="gig-set-spacing-list">
            {spacing.same_song.map((group) => (
              <li key={`${group.artist}:${group.stem}`}>{sameSongLine(group)}</li>
            ))}
          </ul>
        )
        : null}
      {spacing.same_artist.length
        ? (
          <ul className="gig-set-spacing-list">
            {spacing.same_artist.map((pair) => (
              <li key={`${pair.crate}:${pair.first.id}:${pair.second.id}`}>{sameArtistLine(pair)}</li>
            ))}
          </ul>
        )
        : null}
      <p className="gig-note">{t("gig.spacingUnchanged")}</p>
    </section>
  );
}
