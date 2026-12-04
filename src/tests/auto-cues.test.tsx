/**
 * Auto cues (#111): preview words, request bodies, and the dialog flow.
 */

import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AutoCuesDialog } from "../components/AutoCuesDialog";
import {
  autoCuesBody,
  autoCuesCanApply,
  autoCuesLine,
  autoCuesSkipped,
  autoCuesSummary,
  type AutoCuesReply,
} from "../lib/crates/auto-cues";
import { setLocale, t } from "../lib/i18n";
import { installPage } from "./test-page";

function reply(partial: Partial<AutoCuesReply> = {}): AutoCuesReply {
  return {
    crate: 5,
    ready: 1,
    limit: 200,
    template: ["Start", "+16 bars", "+32 bars", "Last 32 bars"],
    counts: {
      ready: 1,
      has_cues: 2,
      no_beatgrid: 1,
      too_short: 1,
      missing: 1,
      unsupported: 0,
      corrupt: 0,
      protected: 0,
    },
    tracks: [
      {
        id: 7,
        name: "Ready one",
        artist: "DJ",
        status: "ready",
        cues: [
          { index: 0, start_ms: 500, name: "Start", color: "#C02626" },
          { index: 1, start_ms: 32_500, name: "+16 bars", color: "#F8821A" },
        ],
      },
      { id: 8, name: "Cued", artist: "DJ", status: "has_cues", cues: [] },
    ],
    ...partial,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("auto cue sentences", () => {
  beforeEach(() => {
    setLocale("en");
  });

  it("words the ready count, the skipped reasons, and each track's pads", () => {
    const body = reply();
    expect(autoCuesSummary(body)).toBe(t("autoCues.summary", { ready: 1, total: 2 }));
    expect(autoCuesSkipped(body)).toBe(t("autoCues.skipped", { cued: 2, gridless: 1, other: 2 }));
    expect(autoCuesLine(body.tracks[0]!, (ms) => `${ms}ms`)).toBe("Start 500ms · +16 bars 32500ms");
  });

  it("blocks apply when nothing is ready or the batch is too large", () => {
    expect(autoCuesCanApply(null)).toBe(false);
    expect(autoCuesCanApply(reply({ ready: 0 }))).toBe(false);
    expect(autoCuesSummary(reply({ ready: 0 }))).toBe(t("autoCues.none"));
    expect(autoCuesCanApply(reply({ ready: 201 }))).toBe(false);
    expect(autoCuesSummary(reply({ ready: 201 }))).toBe(t("autoCues.tooMany", { ready: 201, limit: 200 }));
    expect(autoCuesCanApply(reply({ ready: 200 }))).toBe(true);
  });

  it("says nothing about skips when every track is ready", () => {
    const counts = { ...reply().counts, has_cues: 0, no_beatgrid: 0, too_short: 0, missing: 0 };
    expect(autoCuesSkipped(reply({ counts }))).toBe("");
  });

  it("only a confirmed apply carries confirm", () => {
    expect(autoCuesBody("preview", "Serato Library", 5)).toEqual({ action: "preview", space: "Serato Library", crate: 5 });
    expect(autoCuesBody("apply", "Serato Library", 5)).toEqual({
      action: "apply",
      space: "Serato Library",
      crate: 5,
      confirm: true,
    });
  });
});

describe("auto cues dialog", () => {
  let host: HTMLDivElement;
  let root: Root;
  const calls: Array<Record<string, unknown>> = [];

  beforeEach(() => {
    installPage();
    setLocale("en");
    calls.length = 0;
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
    for (let i = 0; i < 5; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
  }

  it("previews on open, applies with confirm, then offers undo", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        calls.push(body);
        if (body.action === "apply") {
          return json({ ...reply(), written: true, snapshot_id: "snap-1", written_ids: [7] });
        }
        if (body.action === "undo") return json({ written: true, undone: "snap-1" });
        return json(reply());
      }),
    );
    flushSync(() => {
      root.render(<AutoCuesDialog open space="Serato Library" crate={5} onClose={() => undefined} />);
    });
    await settle();
    expect(calls).toEqual([{ action: "preview", space: "Serato Library", crate: 5 }]);
    const summary = document.getElementById("auto-cues-summary");
    expect(summary?.textContent).toBe(t("autoCues.summary", { ready: 1, total: 2 }));
    expect(document.getElementById("auto-cues-list")?.textContent).toContain("Ready one");
    expect(document.getElementById("auto-cues-list")?.textContent).not.toContain("Cued");
    const applyButton = document.getElementById("auto-cues-apply") as HTMLButtonElement;
    expect(applyButton.disabled).toBe(false);
    expect(applyButton.getAttribute("data-tooltip")).toBe(t("tooltip.autoCuesApply"));

    applyButton.click();
    await settle();
    expect(calls[1]).toEqual({ action: "apply", space: "Serato Library", crate: 5, confirm: true });
    expect(document.getElementById("auto-cues-summary")?.textContent).toBe(t("autoCues.done", { count: 1 }));
    expect(document.getElementById("auto-cues-apply")).toBeNull();

    (document.getElementById("auto-cues-undo") as HTMLButtonElement).click();
    await settle();
    expect(calls[2]).toEqual({ action: "undo", confirm: true, snapshot_id: "snap-1" });
    expect(document.getElementById("auto-cues-summary")?.textContent).toBe(t("autoCues.undone"));
    expect(document.getElementById("auto-cues-undo")).toBeNull();
  });

  it("keeps Add cues off when nothing is ready and locks on 409", async () => {
    const locked = vi.fn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        calls.push(body);
        if (body.action === "apply") return json({ error: "Serato DJ is open." }, 409);
        return json(reply());
      }),
    );
    flushSync(() => {
      root.render(
        <AutoCuesDialog open space="Serato Library" crate={5} onClose={() => undefined} onLocked={locked} />,
      );
    });
    await settle();
    (document.getElementById("auto-cues-apply") as HTMLButtonElement).click();
    await settle();
    expect(locked).toHaveBeenCalledTimes(1);
    expect(document.getElementById("auto-cues-summary")?.textContent).toBe("Serato DJ is open.");
    expect((document.getElementById("auto-cues-apply") as HTMLButtonElement).disabled).toBe(true);
  });

  it("does not post when no crate is open", async () => {
    const fetchMock = vi.fn(async () => json(reply()));
    vi.stubGlobal("fetch", fetchMock);
    flushSync(() => {
      root.render(<AutoCuesDialog open space="Serato Library" crate={null} onClose={() => undefined} />);
    });
    await settle();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
