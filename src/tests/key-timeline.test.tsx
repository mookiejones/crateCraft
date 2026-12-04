/**
 * Key changes in the detail pane (#540).
 */

import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { KeyTimeline } from "../components/KeyTimeline";
import { setLocale, t } from "../lib/i18n";
import { clock, segmentAt, segmentLine, timelineSummary, type KeySegment } from "../lib/tracks/key-timeline";

const MOD: KeySegment[] = [
  { start: 0, end: 60, key: "8B", name: "C major", confidence: 0.92 },
  { start: 60, end: 125.4, key: "10B", name: "D major", confidence: 0.9 },
];

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

async function settle(): Promise<void> {
  for (let i = 0; i < 8; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

describe("key timeline words", () => {
  beforeEach(() => {
    setLocale("en");
  });

  it("formats times and finds the segment at the playhead", () => {
    expect(clock(0)).toBe("0:00");
    expect(clock(125.4)).toBe("2:05");
    expect(segmentAt(MOD, 0)?.key).toBe("8B");
    expect(segmentAt(MOD, 59.9)?.key).toBe("8B");
    expect(segmentAt(MOD, 60)?.key).toBe("10B");
    expect(segmentAt(MOD, 500)?.key).toBe("10B");
    expect(segmentAt(MOD, Number.NaN)).toBeNull();
    expect(segmentAt([], 3)).toBeNull();
    expect(segmentLine(MOD[1]!)).toBe("1:00–2:05 · 10B · D major");
  });

  it("summarises a modulating track, a single key, and nothing heard", () => {
    expect(timelineSummary({ available: true, segments: MOD }, "8B")).toBe("The key changes once. Serato says 8B.");
    expect(timelineSummary({ available: true, segments: [MOD[0]!] }, "")).toBe("One key all the way through: 8B. Serato says —.");
    expect(timelineSummary({ available: true, segments: [] }, "8B")).toBe(t("keyTimeline.none"));
  });
});

describe("KeyTimeline", () => {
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
    vi.unstubAllGlobals();
  });

  it("fetches nothing on mount, reads the cache, then analyses only when missing", async () => {
    const calls: Array<[string, string]> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        calls.push([String(url), init?.method === "POST" ? String(init.body) : "GET"]);
        if (init?.method === "POST") return json({ available: true, cached: false, duration: 125.4, segments: MOD, changes: 1 });
        return json({ available: false });
      }),
    );
    flushSync(() => {
      root.render(<KeyTimeline trackId={4} space="Serato Library" seratoKey="8B" />);
    });
    expect(calls).toEqual([]);
    expect(host.textContent).toContain(t("keyTimeline.notYet"));
    const button = host.querySelector<HTMLButtonElement>("[data-key-analyze]")!;
    expect(button.textContent).toBe(t("keyTimeline.analyze"));
    expect(button.getAttribute("data-tooltip")).toBe(t("tooltip.keyAnalyze"));
    expect(button.getAttribute("data-tooltip")).not.toBe(button.textContent);
    button.click();
    await settle();
    expect(calls).toEqual([
      ["/api/key-timeline?id=4&space=Serato+Library", "GET"],
      ["/api/key-timeline", JSON.stringify({ action: "analyze", id: 4, space: "Serato Library" })],
    ]);
    expect([...host.querySelectorAll(".key-segments li")].map((li) => li.textContent)).toEqual([
      "0:00–1:00 · 8B · C major",
      "1:00–2:05 · 10B · D major",
    ]);
    expect(host.querySelector("[data-key-analyze]")).toBeNull();
    const redo = host.querySelector<HTMLButtonElement>("[data-key-redo]")!;
    expect(redo.getAttribute("data-tooltip")).toBe(t("tooltip.keyRedo"));
    redo.click();
    await settle();
    expect(calls.slice(2).map((call) => call[1])).toEqual([
      JSON.stringify({ action: "rebuild", id: 4, space: "Serato Library" }),
      JSON.stringify({ action: "analyze", id: 4, space: "Serato Library" }),
    ]);
  });

  it("uses a cached timeline without analysing and shows a failure", async () => {
    const fetchMock = vi.fn(async () => json({ available: true, cached: true, segments: [MOD[0]], changes: 0 }));
    vi.stubGlobal("fetch", fetchMock);
    flushSync(() => {
      root.render(<KeyTimeline trackId={5} space="Serato Library" seratoKey="8B" />);
    });
    host.querySelector<HTMLButtonElement>("[data-key-analyze]")!.click();
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("One key all the way through: 8B.");

    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) =>
        init?.method === "POST"
          ? json({ error: "This track could not be analysed.", code: "key_timeline_unavailable" }, 422)
          : json({ available: false }),
      ),
    );
    flushSync(() => {
      root.render(<KeyTimeline trackId={6} space="Serato Library" seratoKey="" />);
    });
    await settle();
    host.querySelector<HTMLButtonElement>("[data-key-analyze]")!.click();
    await settle();
    expect(host.textContent).toContain(t("error.key_timeline_unavailable"));
  });
});
