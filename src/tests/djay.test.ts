/**
 * djay view (#559) asks GET /api/djay-view and paints what djay leaves out.
 * It reads only. A crate from another space is not sent, and a late reply
 * does not paint over a newer one.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DjayViewReport } from "../lib/api-types";
import { el } from "../lib/dom";
import { setLocale } from "../lib/i18n";
import {
  crateLine,
  cueLine,
  djayCrate,
  loadDjay,
  repaintDjay,
  trackLine,
  unmountDjay,
  wireDjay,
} from "../lib/gig/djay";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function report(extra: Partial<DjayViewReport> = {}): DjayViewReport {
  return {
    djay_version: "6.0.1",
    found: true,
    membership_query: "matches",
    crate: null,
    crate_count: 3,
    track_count: 40,
    crates: [],
    tracks: [],
    hidden_tracks: 0,
    cues: null,
    reads: ["rating"],
    not_read: ["bpm"],
    ...extra,
  };
}

beforeEach(() => {
  installPage();
  applyStaticTooltips(document);
  setLocale("en");
  state.space = "Serato Library";
  state.activeCrate = "all";
  state.crates = [];
  wireDjay();
});

afterEach(() => {
  unmountDjay();
  vi.unstubAllGlobals();
  setLocale("en");
});

describe("djay view", () => {
  it("stamps a tooltip on the new controls", () => {
    expect(el("djay-run").dataset.tooltip?.trim().length).toBeGreaterThan(10);
    expect(document.querySelector<HTMLElement>("[data-view='djay']")?.dataset.tooltipKey).toBe("tooltip.viewDjay");
  });

  it("asks for the whole library and says all clear", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      urls.push(String(url));
      return Promise.resolve(jsonResponse(report()));
    }));
    await loadDjay();
    expect(urls).toEqual(["/api/djay-view?crate=all"]);
    expect(el("djay-status").textContent).toBe(
      "djay lists 3 crates and 40 tracks. Every crate and track here shows in djay.",
    );
    expect(el("djay-report").textContent).toContain("Pick a crate to check its cues.");
    expect(el("djay-report").textContent).toContain("djay Pro 6.0.1");
    expect(el("djay-panel").getAttribute("aria-busy")).toBe("false");
    expect(el("djay-run").disabled).toBe(false);
  });

  it("lists a missing crate, a hidden track, and a missing cue", async () => {
    state.activeCrate = 7;
    state.crates = [{ id: 7, name: "Peak" } as (typeof state.crates)[number]];
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      urls.push(String(url));
      return Promise.resolve(jsonResponse(report({
        crate: 7,
        crates: [{ id: 9, name: "Visuals", space: "Serato Video", reason: "video_space", tracks: 2 }],
        tracks: [{ id: 4, name: "Lost", artist: "DJ", file: "lost.mp3", reason: "no_portable_id" }],
        hidden_tracks: 3,
        cues: {
          checked: 5,
          unread: 1,
          tracks: [{ id: 5, name: "Break", artist: "", file: "b.aiff", cues: 4, reason: "format_unconfirmed" }],
        },
      })));
    }));
    await loadDjay();
    expect(urls).toEqual(["/api/djay-view?crate=7"]);
    expect(el("djay-scope").textContent).toBe("Peak");
    const text = el("djay-report").textContent ?? "";
    expect(el("djay-status").textContent).toContain("Some items below will not show");
    expect(text).toContain("Visuals — In Serato Video. djay reads only Serato Library.");
    expect(text).toContain("Lost — DJ: No stored file path.");
    expect(text).toContain("2 more not shown here.");
    expect(text).toContain("Cues: 5 files read, 1 offline or missing.");
    expect(text).toContain("Break: 4 cues in an AIFF or WAV file.");
  });

  it("warns when the library lacks the column djay joins crates on", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(jsonResponse(report({ membership_query: "column_missing" })))));
    await loadDjay();
    expect(el("djay-report").textContent).toContain("djay may show these crates empty");
  });

  it("does not warn when the column is there", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(jsonResponse(report()))));
    await loadDjay();
    expect(el("djay-report").textContent).not.toContain("djay may show these crates empty");
  });

  it("says djay lists nothing without a Serato Library space", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(jsonResponse(report({ found: false })))));
    await loadDjay();
    expect(el("djay-status").textContent).toBe("This library has no Serato Library space. djay will list nothing from it.");
    expect(el("djay-report").childElementCount).toBe(0);
  });

  it("does not send a crate from another space", () => {
    state.space = "Serato Video";
    state.activeCrate = 7;
    expect(djayCrate()).toBeNull();
    state.space = "Serato Library";
    expect(djayCrate()).toBe(7);
  });

  it("shows the server sentence on failure", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(jsonResponse({ error: "Serato library not found" }, 404))));
    await loadDjay();
    expect(el("djay-status").textContent).toContain("Serato library not found");
    expect(el("djay-run").disabled).toBe(false);
  });

  it("drops a late reply", async () => {
    let release: (value: Response) => void = () => {};
    const first = new Promise<Response>((resolve) => {
      release = resolve;
    });
    const fetchMock = vi.fn()
      .mockReturnValueOnce(first)
      .mockReturnValueOnce(Promise.resolve(jsonResponse(report({ crate_count: 9 }))));
    vi.stubGlobal("fetch", fetchMock);
    const slow = loadDjay();
    await loadDjay();
    release(jsonResponse(report({ crate_count: 1 })));
    await slow;
    expect(el("djay-status").textContent).toContain("djay lists 9 crates");
  });

  it("repaints in Spanish", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(jsonResponse(report()))));
    await loadDjay();
    setLocale("es");
    repaintDjay();
    expect(el("djay-status").textContent).toContain("djay lista 3 crates");
  });

  it("labels each row kind", () => {
    expect(crateLine({ id: 1, name: "All", space: "Serato Library", reason: "all_tracks_hidden", tracks: 2 }))
      .toBe("All — Every track in it is hidden from djay, so it shows empty.");
    expect(trackLine({ id: 1, name: "", artist: "", file: "x.mp3", reason: "no_portable_id" }))
      .toBe("x.mp3: No stored file path. djay skips a track without one.");
    expect(cueLine({ id: 1, name: "T", artist: "A", file: "t.mp3", cues: null, reason: "track_hidden" }))
      .toBe("T — A: The track is hidden from djay, so its cues are too.");
  });
});
