/**
 * Venue repeat guard client (#520).
 *
 * GET lists History session tags. POST tag and untag write crateCraft's
 * store only. Flags are a read-only crate view. Create and undo write a
 * Fresh crate after confirm, with Serato quit.
 */

import { postJSON, readJSONOr } from "../api";
import { t } from "../i18n";

export type VenueSession = {
  id: number;
  name: string;
  start_time?: number | string | null;
  day?: string | null;
  venue: string | null;
  tagged: boolean;
  suggested_venue?: string | null;
};

export type VenueBooking = {
  venue: string;
  date?: string | null;
};

export type VenueRepeatTrack = {
  id: number;
  name: string;
  artist: string;
  last_played: string | null;
  last_played_unix?: number | null;
};

export type VenueRepeatReport = {
  ok?: boolean;
  preview?: boolean;
  written?: boolean;
  undone?: boolean;
  queued?: boolean;
  space?: string;
  sessions?: VenueSession[];
  venues?: string[];
  bookings?: VenueBooking[];
  days?: number;
  crate?: number;
  crate_name?: string;
  venue?: string | null;
  repeats?: VenueRepeatTrack[];
  repeat_count?: number;
  fresh?: VenueRepeatTrack[];
  fresh_count?: number;
  fresh_crate?: string;
  folder?: string;
  snapshot_id?: string | null;
  existing?: boolean;
  tagged_session?: number;
  store_written?: boolean;
  error?: string;
};

/**
 * Load History sessions with venue tags.
 *
 * @param space Space name.
 */
export async function loadVenueSessions(space: string): Promise<VenueRepeatReport> {
  const response = await fetch(`/api/venue-repeat?space=${encodeURIComponent(space)}`);
  const payload = await readJSONOr<VenueRepeatReport>(response, {});
  if (!response.ok) {
    throw new Error(payload.error || t("venueRepeat.readFailed"));
  }
  return payload;
}

/**
 * Flag repeats in one crate for a venue. Read-only.
 *
 * @param space Space name.
 * @param crate Crate id.
 * @param venue Venue name.
 * @param days Lately window.
 */
export async function loadVenueFlags(
  space: string,
  crate: number,
  venue: string,
  days: number,
): Promise<VenueRepeatReport> {
  const query = new URLSearchParams({
    space,
    crate: String(crate),
    venue,
    days: String(days),
  });
  const response = await fetch(`/api/venue-repeat?${query.toString()}`);
  const payload = await readJSONOr<VenueRepeatReport>(response, {});
  if (!response.ok) {
    throw new Error(payload.error || t("venueRepeat.readFailed"));
  }
  return payload;
}

/**
 * Save a venue tag for one History session.
 *
 * @param space Space name.
 * @param session History session id.
 * @param venue Venue name.
 */
export async function tagVenueSession(
  space: string,
  session: number,
  venue: string,
): Promise<VenueRepeatReport> {
  return postJSON<VenueRepeatReport>("/api/venue-repeat", {
    action: "tag",
    space,
    session,
    venue,
  });
}

/**
 * Clear the venue tag for one History session.
 *
 * @param space Space name.
 * @param session History session id.
 */
export async function untagVenueSession(
  space: string,
  session: number,
): Promise<VenueRepeatReport> {
  return postJSON<VenueRepeatReport>("/api/venue-repeat", {
    action: "untag",
    space,
    session,
  });
}

/**
 * Preview a Fresh for venue crate. Does not write.
 *
 * @param space Space name.
 * @param crate Prep crate id.
 * @param venue Venue name.
 * @param days Lately window.
 */
export async function previewFreshCrate(
  space: string,
  crate: number,
  venue: string,
  days: number,
): Promise<VenueRepeatReport> {
  return postJSON<VenueRepeatReport>("/api/venue-repeat", {
    action: "preview",
    space,
    crate,
    venue,
    days,
  });
}

/**
 * Write the Fresh for venue crate after confirm.
 *
 * @param space Space name.
 * @param crate Prep crate id.
 * @param venue Venue name.
 * @param days Lately window.
 */
export async function createFreshCrate(
  space: string,
  crate: number,
  venue: string,
  days: number,
): Promise<VenueRepeatReport> {
  return postJSON<VenueRepeatReport>("/api/venue-repeat", {
    action: "create",
    confirm: true,
    space,
    crate,
    venue,
    days,
  });
}

/**
 * Ask whether a Fresh crate undo is available.
 *
 * @param space Space name.
 */
export async function previewFreshUndo(space: string): Promise<VenueRepeatReport> {
  return postJSON<VenueRepeatReport>("/api/venue-repeat", {
    action: "undo",
    space,
  });
}

/**
 * Restore the library snapshot taken before the Fresh crate write.
 *
 * @param space Space name.
 * @param snapshotId Id from create.
 */
export async function undoFreshCrate(
  space: string,
  snapshotId: string,
): Promise<VenueRepeatReport> {
  return postJSON<VenueRepeatReport>("/api/venue-repeat", {
    action: "undo",
    confirm: true,
    space,
    snapshot_id: snapshotId,
  });
}

/**
 * Session line: venue name, or untagged.
 *
 * @param session Session row.
 */
export function venueSessionLabel(session: VenueSession): string {
  if (session.tagged && session.venue) return session.venue;
  return t("venueRepeat.untagged");
}
