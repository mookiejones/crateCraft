/**
 * Cull (#527): preview clocks, confirm gate, and the dialog.
 */

import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CullDialog } from "../components/CullDialog";
import {
  bars32Seconds,
  confirmEnabled,
  dropSeconds,
  introSeconds,
  type CullCue,
  type CullTrack,
} from "../lib/crates/cull";
import { setLocale, t } from "../lib/i18n";
import type { PlayerSnapshot } from "../lib/player/player";
import { installPage } from "./test-page";

const player = vi.hoisted(() => ({
  playFrom: vi.fn(),
  pause: vi.fn(),
  listener: null as ((snap: PlayerSnapshot) => void) | null,
}));

vi.mock("../lib/player/player", () => ({
  playFrom: player.playFrom,
  pause: player.pause,
  subscribe: (fn: (snap: PlayerSnapshot) => void) => {
    player.listener = fn;
    return () => {
      player.listener = null;
    };
  },
}));

function cue(index: number, start_ms: number, name: string): CullCue {
  return { index, start_ms, name };
}

function track(partial: Partial<CullTrack> & Pick<CullTrack, "id">): CullTrack {
  return {
    title: "Night",
    artist: "DJ",
    path: "Music/night.mp3",
    intro_seconds: 0,
    bars_32_seconds: 16,
    bars_32_reason: null,
    drop_seconds: 40,
    drop_reason: null,
    ...partial,
  };
}

function snap(currentTime: number, trackId: number): PlayerSnapshot {
  return {
    trackId,
    title: "Night",
    artist: "DJ",
    playing: true,
    currentTime,
    duration: 180,
    volume: 1,
    error: "",
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("cull preview clocks", () => {
  it("starts the intro at 0 and sizes 32 bars from BPM", () => {
    expect(introSeconds()).toBe(0);
    expect(bars32Seconds(120)).toBe(16);
    expect(bars32Seconds(null)).toBeNull();
    expect(bars32Seconds(0)).toBeNull();
    expect(bars32Seconds(Number.NaN)).toBeNull();
    expect(bars32Seconds(1000)).toBeNull();
  });

  it("prefers a drop name and disables when there is no hot cue", () => {
    expect(dropSeconds([cue(0, 1000, "Start"), cue(3, 40_000, "The Drop")])).toBe(40);
    expect(dropSeconds([cue(1, 5000, "Verse"), cue(2, 9000, "Break")])).toBe(9);
    expect(dropSeconds([cue(8, 1000, "Memory drop")])).toBeNull();
    expect(dropSeconds([])).toBeNull();
    expect(confirmEnabled(0)).toBe(false);
    expect(confirmEnabled(1)).toBe(true);
  });
});

describe("cull dialog", () => {
  let host: HTMLDivElement;
  let root: Root;
  const calls: Array<Record<string, unknown>> = [];

  beforeEach(() => {
    installPage();
    setLocale("en");
    calls.length = 0;
    player.playFrom.mockClear();
    player.pause.mockClear();
    player.listener = null;
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
    vi.unstubAllGlobals();
  });

  async function settle(): Promise<void> {
    for (let i = 0; i < 6; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
  }

  function list(): { crate: number; tracks: CullTrack[] } {
    return {
      crate: 5,
      tracks: [
        track({ id: 7, title: "Ready", drop_seconds: 40 }),
        track({
          id: 8,
          title: "Bare",
          bars_32_seconds: null,
          bars_32_reason: "no_bpm",
          drop_seconds: null,
          drop_reason: "no_hot_cue",
        }),
      ],
    };
  }

  it("keeps Confirm off until a track is culled", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) => {
        if (init?.body) {
          calls.push(JSON.parse(String(init.body)) as Record<string, unknown>);
          return json({ written: true, snapshot_id: "snap-1" });
        }
        return json(list());
      }),
    );
    flushSync(() => {
      root.render(<CullDialog open space="Serato Library" crate={5} onClose={() => undefined} />);
    });
    await settle();
    expect(document.getElementById("cull-safety")?.textContent).toBe(t("cull.safety"));
    const confirm = document.getElementById("cull-confirm") as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    expect(confirm.getAttribute("data-tooltip")).toBe(t("tooltip.cullConfirmOff"));
    expect(document.getElementById("cull-bars")?.getAttribute("data-tooltip")).toBe(t("tooltip.cullBars"));

    (document.getElementById("cull-mark") as HTMLButtonElement).click();
    await settle();
    expect((document.getElementById("cull-confirm") as HTMLButtonElement).disabled).toBe(false);
    expect(document.getElementById("cull-track")?.textContent).toContain("Bare");
    expect(document.getElementById("cull-no-bpm")?.textContent).toBe(t("cull.noBpm"));
    expect(document.getElementById("cull-no-cue")?.textContent).toBe(t("cull.noHotCue"));
    const bars = document.getElementById("cull-bars") as HTMLButtonElement;
    expect(bars.disabled).toBe(true);
    expect(bars.getAttribute("data-tooltip")).toBe(t("tooltip.cullBarsDisabled"));
    const drop = document.getElementById("cull-drop") as HTMLButtonElement;
    expect(drop.disabled).toBe(true);
    expect(drop.getAttribute("data-tooltip")).toBe(t("tooltip.cullDropDisabled"));

    (document.getElementById("cull-confirm") as HTMLButtonElement).click();
    await settle();
    expect(calls).toEqual([{ action: "apply", confirm: true, space: "Serato Library", crate: 5, ids: [7] }]);
    expect(document.getElementById("cull-status")?.textContent).toBe(t("cull.saved"));
  });

  it("leaves Confirm off when the crate is empty", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ crate: 5, tracks: [] })));
    flushSync(() => {
      root.render(<CullDialog open space="Serato Library" crate={5} onClose={() => undefined} />);
    });
    await settle();
    expect(document.getElementById("cull-status")?.textContent).toBe(t("cull.empty"));
    expect((document.getElementById("cull-confirm") as HTMLButtonElement).disabled).toBe(true);
    expect(document.getElementById("cull-mark")).toBeNull();
  });

  it("stops a 32-bar preview only after the playhead has reached the start", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(list())));
    flushSync(() => {
      root.render(<CullDialog open space="Serato Library" crate={5} onClose={() => undefined} />);
    });
    await settle();
    (document.getElementById("cull-bars") as HTMLButtonElement).click();
    expect(player.playFrom).toHaveBeenCalledWith(7, 0);
    const hear = player.listener;
    expect(hear).not.toBeNull();
    hear?.(snap(8, 7));
    expect(player.pause).not.toHaveBeenCalled();
    hear?.(snap(0.2, 7));
    expect(player.pause).not.toHaveBeenCalled();
    hear?.(snap(16, 7));
    expect(player.pause).toHaveBeenCalledTimes(1);
  });
});
