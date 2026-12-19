/**
 * Tag the open History session with a venue (#520).
 *
 * The tag lives in crateCraft. History stays read-only. A missing venue
 * is shown as untagged. A #389 booking can fill the field when one exists.
 */

import { useEffect, useState, type FormEvent, type JSX } from "react";
import { tooltipRef } from "./tooltip-ref";
import { useHistory } from "../containers/HistoryContext";
import { failureOf } from "../lib/api";
import {
  loadVenueSessions,
  tagVenueSession,
  untagVenueSession,
  venueSessionLabel,
  type VenueRepeatReport,
  type VenueSession,
} from "../lib/history/venue-repeat";
import { t } from "../lib/i18n";
import { state } from "../lib/state";
import { setNotice } from "../lib/ui/notice-store";
import { tips } from "../lib/ui/tooltip-strings";

/**
 * Venue field for the selected History session.
 */
export function VenueTagPanel(): JSX.Element {
  const history = useHistory();
  const [report, setReport] = useState<VenueRepeatReport | null>(null);
  const [venue, setVenue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sessionId = history.historyId;

  useEffect(() => {
    let cancel = false;
    void loadVenueSessions(state.space)
      .then((body) => {
        if (cancel) return;
        setReport(body);
        setError("");
      })
      .catch((caught: unknown) => {
        if (cancel) return;
        setError(failureOf(caught).message);
      });
    return () => {
      cancel = true;
    };
  }, [sessionId, history.sessions.length]);

  const current: VenueSession | undefined = report?.sessions?.find((row) => row.id === sessionId);

  useEffect(() => {
    if (!current) {
      setVenue("");
      return;
    }
    setVenue(current.venue || current.suggested_venue || "");
  }, [current?.id, current?.venue, current?.suggested_venue]);

  async function save(event: FormEvent): Promise<void> {
    event.preventDefault();
    if (sessionId === null || busy) return;
    setBusy(true);
    try {
      const body = await tagVenueSession(state.space, sessionId, venue);
      setReport(body);
      setNotice(t("venueRepeat.tagged", { venue: body.venue || venue }));
    } catch (caught: unknown) {
      setNotice(failureOf(caught).message, "error");
    } finally {
      setBusy(false);
    }
  }

  async function clear(): Promise<void> {
    if (sessionId === null || busy) return;
    setBusy(true);
    try {
      const body = await untagVenueSession(state.space, sessionId);
      setReport(body);
      setVenue("");
      setNotice(t("venueRepeat.cleared"));
    } catch (caught: unknown) {
      setNotice(failureOf(caught).message, "error");
    } finally {
      setBusy(false);
    }
  }

  const bookings = report?.bookings ?? [];
  const status = current ? venueSessionLabel(current) : t("venueRepeat.chooseSession");

  return (
    <section id="venue-tag" className="venue-tag operations" aria-labelledby="venue-tag-heading">
      <h2 id="venue-tag-heading" className="operations-heading">
        {t("venueRepeat.tagHeading")}
      </h2>
      <p id="venue-tag-status">{status}</p>
      {error ? <p role="alert">{error}</p> : null}
      {sessionId === null ? null : (
        <form className="venue-tag-form" onSubmit={(event) => void save(event)}>
          <label className="venue-tag-field" htmlFor="venue-tag-name">
            <span>{t("venueRepeat.venueLabel")}</span>
            <input
              id="venue-tag-name"
              type="text"
              value={venue}
              maxLength={80}
              autoComplete="off"
              aria-label={t("venueRepeat.venueLabel")}
              ref={tooltipRef(tips.venueRepeatName)}
              onChange={(event) => setVenue(event.target.value)}
            />
          </label>
          {bookings.length > 0 ? (
            <label className="venue-tag-field" htmlFor="venue-tag-booking">
              <span>{t("venueRepeat.bookingLabel")}</span>
              <select
                id="venue-tag-booking"
                aria-label={t("venueRepeat.bookingLabel")}
                ref={tooltipRef(tips.venueRepeatBooking)}
                value=""
                onChange={(event) => {
                  if (event.target.value) setVenue(event.target.value);
                }}
              >
                <option value="">{t("venueRepeat.bookingNone")}</option>
                {bookings.map((booking) => (
                  <option key={`${booking.venue}-${booking.date ?? ""}`} value={booking.venue}>
                    {booking.date ? `${booking.venue} (${booking.date})` : booking.venue}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {current?.suggested_venue && !current.tagged ? (
            <p>{t("venueRepeat.suggested", { venue: current.suggested_venue })}</p>
          ) : null}
          <div className="venue-tag-actions">
            <button
              id="venue-tag-save"
              type="submit"
              disabled={busy || !venue.trim()}
              aria-label={t("venueRepeat.save")}
              ref={tooltipRef(tips.venueRepeatSave)}
            >
              {t("venueRepeat.save")}
            </button>
            <button
              id="venue-tag-clear"
              type="button"
              disabled={busy || !current?.tagged}
              aria-label={t("venueRepeat.clear")}
              ref={tooltipRef(tips.venueRepeatClear)}
              onClick={() => void clear()}
            >
              {t("venueRepeat.clear")}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
