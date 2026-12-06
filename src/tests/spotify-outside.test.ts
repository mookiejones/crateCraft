/**
 * Outside-change banner and the Spotify analysis checkbox.
 *
 * A broken kind check, a Lexicon source that wins over Spotify, or a
 * hidden path that still renders fails these tests.
 */

import { createElement } from "react";
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

const postJSON = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async () => {
  const actual = await vi.importActual<typeof import("../lib/api")>("../lib/api");
  return { ...actual, postJSON };
});

import { AppProviders } from "../app/providers";
import { SnapshotsProvider } from "../containers/SnapshotsContext";
import { setLocale, t } from "../lib/i18n";
import { closePlan, getSnapshotsState, openSnapshotPlan, setIncludeSpotifyAnalysis } from "../lib/snapshots/restore";
import { outsideChangeText } from "../lib/snapshots/restore-view";
import { snapshotsValue } from "../lib/storybook/fixtures";
import { state } from "../lib/state";
import { RestoreDialog } from "../pages/RestoreDialog";
import { SnapshotsPanel } from "../pages/SnapshotsPanel";
import { drainReactScheduler, installPage } from "./test-page";

const HIDDEN = "spotify:track:HIDDEN";
const SHOWN = "Music/local.mp3";

function mount(node: ReturnType<typeof createElement>): Root {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  flushSync(() => {
    root.render(node);
  });
  return root;
}

describe("spotify outside change", () => {
  const roots: Root[] = [];

  afterEach(async () => {
    setLocale("en");
    closePlan();
    state.snapshotUndo = null;
    state.snapshotPlanId = "";
    for (const root of roots) {
      try {
        root.unmount();
      } catch {
        // installPage already dropped the host.
      }
    }
    roots.length = 0;
    await drainReactScheduler();
  });

  it("names Spotify analysis and keeps Lexicon for every other kind", () => {
    expect(t("snapshots.spotifyAnalyzed", { count: 4 })).toBe("Serato analyzed 4 Spotify tracks");
    expect(t("snapshots.spotifyAnalyzed", { count: 1 })).toBe("Serato analyzed 1 Spotify track");
    expect(outsideChangeText({
      restore_id: "prev",
      kind: "spotify-analysis",
      spotify_count: 4,
      source: "Lexicon",
    })).toBe("Serato analyzed 4 Spotify tracks");
    expect(outsideChangeText({
      restore_id: "prev",
      kind: "other",
      spotify_count: 0,
      source: "Lexicon",
    })).toBe(t("snapshots.outsideChangeLexicon"));
    expect(outsideChangeText({ restore_id: "prev", kind: "mixed", spotify_count: 4 })).toBe(
      t("snapshots.outsideChange"),
    );
    expect(outsideChangeText({ kind: "spotify-analysis", spotify_count: 0 })).toBe(
      t("snapshots.outsideChange"),
    );
    setLocale("es");
    expect(outsideChangeText({
      kind: "spotify-analysis",
      spotify_count: 4,
    })).toBe("Serato analizó 4 temas de Spotify");
  });

  it("paints the Spotify banner only when a restore id is set", () => {
    state.snapshots = [];
    state.snapshotUndo = { kind: "spotify-analysis", spotify_count: 4 };
    roots.push(mount(createElement(AppProviders, { children: createElement(SnapshotsPanel) })));
    const hidden = document.getElementById("snapshots-undo");
    expect(hidden?.hidden).toBe(true);
    roots[0]?.unmount();
    roots.length = 0;

    state.snapshotUndo = {
      restore_id: "prev",
      kind: "spotify-analysis",
      spotify_count: 4,
      source: "Lexicon",
    };
    roots.push(mount(createElement(AppProviders, { children: createElement(SnapshotsPanel) })));
    const text = document.getElementById("snapshots-undo-text");
    expect(text?.textContent).toBe("Serato analyzed 4 Spotify tracks");
    expect(text?.textContent).not.toContain("Lexicon");
  });

  it("hides analysis-only Spotify paths until the checkbox asks", () => {
    installPage();
    const setInclude = vi.fn(async () => {});
    roots.push(mount(createElement(AppProviders, {
      children: createElement(SnapshotsProvider, {
        value: snapshotsValue({
          planOpen: true,
          includeSpotifyAnalysis: false,
          plan: {
            spotify_analysis_count: 2,
            include_analysis: false,
            analysis: [{ id: 1, path: SHOWN, spotify: false }],
            analysis_hidden: [{ id: 10, path: HIDDEN, spotify: true }],
          },
          setIncludeSpotifyAnalysis: setInclude,
        }),
        children: createElement(RestoreDialog),
      }),
    })));
    expect(document.body.textContent).toContain(SHOWN);
    expect(document.body.textContent).not.toContain(HIDDEN);
    const box = document.getElementById("include-spotify-analysis");
    expect(box).not.toBeNull();
    expect(box?.getAttribute("data-tooltip-key")).toBe("tooltip.includeSpotifyAnalysis");
    expect(box?.getAttribute("aria-label")).toBe("Include Spotify analysis");
    box?.click();
    expect(setInclude).toHaveBeenCalledWith(true);
    roots[0]?.unmount();
    roots.length = 0;

    roots.push(mount(createElement(AppProviders, {
      children: createElement(SnapshotsProvider, {
        value: snapshotsValue({
          planOpen: true,
          includeSpotifyAnalysis: true,
          plan: {
            spotify_analysis_count: 2,
            include_analysis: true,
            analysis: [
              { id: 1, path: SHOWN, spotify: false },
              { id: 10, path: HIDDEN, spotify: true },
            ],
            analysis_hidden: [],
          },
        }),
        children: createElement(RestoreDialog),
      }),
    })));
    expect(document.body.textContent).toContain(HIDDEN);
    expect((document.getElementById("include-spotify-analysis") as HTMLInputElement | null)?.checked).toBe(true);
  });

  it("posts include_analysis and resets the flag when the plan closes", async () => {
    postJSON.mockResolvedValue({
      include_analysis: true,
      spotify_analysis_count: 2,
      analysis: [],
      analysis_hidden: [],
    });
    await openSnapshotPlan("prev-1");
    expect(postJSON).toHaveBeenCalledWith("/api/snapshots", {
      action: "plan",
      id: "prev-1",
      include_analysis: false,
    });
    expect(getSnapshotsState().includeSpotifyAnalysis).toBe(false);
    await setIncludeSpotifyAnalysis(true);
    expect(postJSON).toHaveBeenLastCalledWith("/api/snapshots", {
      action: "plan",
      id: "prev-1",
      include_analysis: true,
    });
    expect(getSnapshotsState().includeSpotifyAnalysis).toBe(true);
    closePlan();
    expect(getSnapshotsState().includeSpotifyAnalysis).toBe(false);
    expect(getSnapshotsState().planOpen).toBe(false);
  });
});
