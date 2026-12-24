/**
 * Ready set-spacing block (#582).
 */

import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { GigSetSpacing } from "../components/GigSetSpacing";
import type { GigSetSpacing as Payload } from "../lib/api-types";
import { sameArtistLine, sameSongLine, spacingSummary } from "../lib/gig/set-spacing-view";
import { setLocale } from "../lib/i18n";

const remix: Payload = {
  same_song: [{
    artist: "Nova",
    stem: "club dub",
    tracks: [
      { id: 1, title: "Club Dub", artist: "Nova", crate: "Friday" },
      { id: 2, title: "Club Dub (Remix)", artist: "Nova", crate: "Friday" },
    ],
  }],
  same_artist: [],
};

const neighbours: Payload = {
  same_song: [],
  same_artist: [{
    artist: "Nova",
    crate: "Friday",
    first: { id: 1, title: "One", artist: "Nova", crate: "Friday" },
    second: { id: 2, title: "Two", artist: "Nova", crate: "Friday" },
  }],
};

const quiet: Payload = { same_song: [], same_artist: [] };

describe("set spacing words", () => {
  beforeEach(() => {
    setLocale("en");
  });

  it("names a remix pair and a same-artist pair", () => {
    expect(sameSongLine(remix.same_song[0]!)).toBe("Nova — Club Dub; Club Dub (Remix)");
    expect(sameArtistLine(neighbours.same_artist[0]!)).toBe("Nova — One then Two (Friday)");
  });

  it("summarises warnings and a quiet crate", () => {
    expect(spacingSummary(remix)).toBe("1 song has more than one version in this crate.");
    expect(spacingSummary(neighbours)).toBe("1 same-artist pair sits back to back.");
    expect(spacingSummary(quiet)).toBe("No same-song versions and no same artist back to back.");
  });

  it("has Spanish words", () => {
    setLocale("es");
    expect(spacingSummary(quiet)).toContain("mismo tema");
    expect(sameSongLine(remix.same_song[0]!)).toContain("Club Dub (Remix)");
    setLocale("en");
  });
});

describe("GigSetSpacing", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    setLocale("en");
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
  });

  it("lists the remix pair and says the crate was not changed", () => {
    flushSync(() => {
      root.render(<GigSetSpacing spacing={remix} />);
    });
    expect(host.querySelector("#gig-set-spacing-heading")?.textContent).toBe("Set spacing");
    expect(host.textContent).toContain("Club Dub (Remix)");
    expect(host.textContent).toContain("Nothing was removed, hidden, or reordered.");
    expect(host.querySelector("button")).toBeNull();
  });

  it("stays quiet when the crate has neither warning", () => {
    flushSync(() => {
      root.render(<GigSetSpacing spacing={quiet} />);
    });
    expect(host.textContent).toContain("No same-song versions and no same artist back to back.");
    expect(host.querySelector(".gig-set-spacing-list")).toBeNull();
  });
});
