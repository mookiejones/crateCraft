import { describe, expect, it } from "vitest";
import type { WrappedReport } from "../lib/api-types";
import {
  cardPlainText,
  shareText,
  wrappedCards,
} from "../lib/history/wrapped-cards";
import { setLocale } from "../lib/i18n";

function report(): WrappedReport {
  return {
    year: 2026,
    plays: 4,
    played_seconds: 680,
    played_time_known: 3,
    played_time_fields: ["history_entry.end_time", "asset.length_sec"],
    gigs: 2,
    top_tracks: [
      { title: "Night Drive", artist: "Ada", plays: 2 },
      { title: "/Users/dj/Music/secret.mp3", artist: "C:\\Users\\dj\\Music\\secret.mp3", plays: 1 },
      { title: "Club / Remix", artist: "Bea", plays: 1 },
    ],
    top_artists: [{ artist: "Ada", plays: 2 }],
    top_genres: [{ genre: "House", plays: 3 }],
    usual_tempo: 128,
    usual_keys: [{ key: "8A", plays: 2 }],
    first_time_plays: 1,
    first_plays: [{ title: "Night Drive", artist: "Ada" }],
    oldest: { title: "Night Drive", artist: "Ada", field: "year", value: "1972" },
    new_adds: 2,
    new_adds_played: 1,
  };
}

describe("DJ Wrapped cards", () => {
  it("drops paths and renders the year title", () => {
    setLocale("en");
    const text = cardPlainText(wrappedCards(report()));
    expect(text).toContain("DJ Wrapped 2026");
    expect(text).toContain("Night Drive");
    expect(text).toContain("Club / Remix");
    expect(text).toContain("11 min");
    expect(text).not.toContain("0 h");
    expect(text).not.toContain("/Users/dj");
    expect(text).not.toContain("C:\\Users");
    expect(text).not.toContain("secret.mp3");
    expect(text).not.toContain("history_entry");
    expect(shareText("Music/same-a.mp3")).toBe("");
    expect(shareText("C:\\Users\\dj\\Music\\secret.mp3")).toBe("");
  });
});
