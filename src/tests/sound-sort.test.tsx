/**
 * Crate-list preview start time and Sort by sound (#541).
 */

import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Track } from "../lib/api-types";
import { compare, SOUND_SORT } from "../lib/format";
import { setLocale, t } from "../lib/i18n";
import { state } from "../lib/state";
import {
  applySoundOrder,
  bindSoundSort,
  dropSoundSort,
  ranksFrom,
  restoreSort,
  sortBySound,
  soundSortActive,
} from "../lib/tracks/sound-sort";
import { loadThumb, previewSeconds, resetThumbs } from "../lib/tracks/wave-preview";

vi.mock("../lib/player/player", () => ({ playFrom: vi.fn() }));
import { playFrom } from "../lib/player/player";
import { WavePreview } from "../components/WavePreview";

function track(id: number, name: string): Track {
  return { id, name } as Track;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

async function settle(): Promise<void> {
  for (let i = 0; i < 6; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

describe("preview start time", () => {
  it("maps the click to seconds and never starts past the last second", () => {
    expect(previewSeconds(0, 240_000)).toBe(0);
    expect(previewSeconds(0.25, 240_000)).toBe(60);
    expect(previewSeconds(0.5, 200_500)).toBe(100.3);
    expect(previewSeconds(1, 240_000)).toBe(239);
    expect(previewSeconds(1.7, 240_000)).toBe(239);
    expect(previewSeconds(-0.2, 240_000)).toBe(0);
    expect(previewSeconds(0.5, 0)).toBe(0);
    expect(previewSeconds(Number.NaN, 240_000)).toBe(0);
    expect(previewSeconds(0.9, 500)).toBe(0);
  });
});

describe("sound sort state", () => {
  beforeEach(() => {
    setLocale("en");
    state.sort = "bpm";
    state.sortDir = -1;
    state.soundOrder = null;
    state.soundPrevious = null;
  });

  it("ranks by the server order and puts unranked rows last, by id", () => {
    applySoundOrder({ order: [30, 10, 20], shaped: 3, unshaped: [], analyzed: 0 });
    expect(state.sort).toBe(SOUND_SORT);
    const rows = [track(20, "b"), track(99, "z"), track(10, "a"), track(30, "c"), track(5, "y")];
    rows.sort(compare);
    expect(rows.map((row) => row.id)).toEqual([30, 10, 20, 5, 99]);
    expect([...ranksFrom([4, 4, 2])]).toEqual([[4, 0], [2, 1]]);
  });

  it("is stable when sorted again and restores the previous sort", () => {
    applySoundOrder({ order: [2, 1, 3], shaped: 3, unshaped: [], analyzed: 0 });
    applySoundOrder({ order: [3, 2, 1], shaped: 3, unshaped: [], analyzed: 0 });
    const first = [track(1, "a"), track(2, "b"), track(3, "c")].sort(compare).map((row) => row.id);
    const second = [track(3, "c"), track(1, "a"), track(2, "b")].sort(compare).map((row) => row.id);
    expect(first).toEqual([3, 2, 1]);
    expect(second).toEqual(first);
    const render = vi.fn();
    bindSoundSort({ render, notice: vi.fn() });
    restoreSort();
    expect([state.sort, state.sortDir, state.soundOrder, soundSortActive()]).toEqual(["bpm", -1, null, false]);
    expect(render).toHaveBeenCalledTimes(1);
  });

  it("drops the order after a header sort", () => {
    applySoundOrder({ order: [1], shaped: 1, unshaped: [], analyzed: 0 });
    dropSoundSort();
    expect([state.soundOrder, state.soundPrevious]).toEqual([null, null]);
  });

  it("posts the visible ids with the selected track as anchor", async () => {
    state.space = "Serato Library";
    state.view = [track(1, "a"), track(2, "b"), track(3, "c")];
    state.selectedId = 2;
    const fetchMock = vi.fn(async () => json({ order: [2, 3, 1], shaped: 2, unshaped: [1], analyzed: 0 }));
    vi.stubGlobal("fetch", fetchMock);
    const notice = vi.fn();
    const render = vi.fn();
    bindSoundSort({ render, notice });
    await sortBySound();
    const call = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(call[0]).toBe("/api/track-shapes");
    expect(JSON.parse(String(call[1].body))).toEqual({ action: "sort", space: "Serato Library", ids: [1, 2, 3], anchor: 2 });
    expect(render).toHaveBeenCalledTimes(1);
    expect(notice).toHaveBeenLastCalledWith(t("soundSort.doneSome", { shaped: 2, count: 1 }));
    expect(soundSortActive()).toBe(true);
    vi.unstubAllGlobals();
  });

  it("refuses a list of one and reports a server error", async () => {
    const notice = vi.fn();
    bindSoundSort({ render: vi.fn(), notice });
    state.view = [track(1, "a")];
    await sortBySound();
    expect(notice).toHaveBeenCalledWith(t("soundSort.tooFew"));
    state.view = [track(1, "a"), track(2, "b")];
    vi.stubGlobal("fetch", vi.fn(async () => json({ error: "Sort at most 2000 tracks at a time.", code: "track_shapes_too_many" }, 400)));
    await sortBySound();
    expect(notice.mock.calls.at(-1)?.[1]).toBe("error");
    expect(soundSortActive()).toBe(false);
    vi.unstubAllGlobals();
  });
});

describe("WavePreview", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    setLocale("en");
    resetThumbs();
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    vi.mocked(playFrom).mockClear();
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
    vi.unstubAllGlobals();
  });

  it("does not fetch until hover, then plays from the clicked point", async () => {
    const fetchMock = vi.fn(async () => json({ available: true, duration_ms: 200_000, points: [10, 200, 90, 40] }));
    vi.stubGlobal("fetch", fetchMock);
    flushSync(() => {
      root.render(<WavePreview trackId={7} name="Night Drive" space="Serato Library" lengthMs={180_000} />);
    });
    const button = host.querySelector<HTMLButtonElement>('[data-wave-preview="7"]')!;
    expect(fetchMock).not.toHaveBeenCalled();
    expect(button.getAttribute("aria-label")).toBe(t("wavePreview.label", { name: "Night Drive" }));
    expect(button.getAttribute("data-tooltip")).toBe(t("tooltip.wavePreview"));
    expect(button.getAttribute("data-tooltip")).not.toBe(button.getAttribute("aria-label"));
    button.getBoundingClientRect = () => ({ left: 100, width: 200, top: 0, height: 24, right: 300, bottom: 24, x: 100, y: 0, toJSON: () => ({}) });
    button.click();
    expect(playFrom).toHaveBeenLastCalledWith(7, 0);

    button.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String((fetchMock.mock.calls[0] as unknown as [string])[0])).toBe("/api/waveform/thumb?id=7&space=Serato+Library");
    expect(button.getAttribute("data-wave-ready")).toBe("true");
    button.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: 150 }));
    expect(playFrom).toHaveBeenLastCalledWith(7, 50);
    button.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, key: "5" }));
    expect(playFrom).toHaveBeenLastCalledWith(7, 100);
  });

  it("asks for each thumbnail once and survives a failed request", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("offline"); }));
    const first = await loadThumb(3, "Serato Library");
    const again = await loadThumb(3, "Serato Library");
    expect(first.available).toBe(false);
    expect(again).toBe(first);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("shows nothing without a length or a thumbnail", () => {
    flushSync(() => {
      root.render(<WavePreview trackId={8} name="x" space="Serato Library" lengthMs={null} />);
    });
    expect(host.querySelector("[data-wave-preview]")).toBeNull();
  });
});
