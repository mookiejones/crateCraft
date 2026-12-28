/**
 * Words for the Ready set-spacing block (#582). Pure.
 */

import type { GigSameArtist, GigSameSong, GigSetSpacing } from "../api-types";
import { t } from "../i18n";

/** One same-song group as a single line. */
export function sameSongLine(group: GigSameSong): string {
  const titles = group.tracks.map((track) => track.title).filter(Boolean).join("; ");
  return t("gig.spacingSameSong", { artist: group.artist, titles });
}

/** One same-artist neighbour pair as a single line. */
export function sameArtistLine(pair: GigSameArtist): string {
  return t("gig.spacingSameArtist", {
    artist: pair.artist,
    first: pair.first.title,
    second: pair.second.title,
    crate: pair.crate,
  });
}

/** Summary above the spacing lists. */
export function spacingSummary(check: GigSetSpacing): string {
  const songs = check.same_song.length;
  const artists = check.same_artist.length;
  if (!songs && !artists) return t("gig.spacingClear");
  if (songs && artists) {
    return `${t("gig.spacingSongs", { count: songs })} ${t("gig.spacingArtists", { count: artists })}`;
  }
  if (songs) return t("gig.spacingSongs", { count: songs });
  return t("gig.spacingArtists", { count: artists });
}
