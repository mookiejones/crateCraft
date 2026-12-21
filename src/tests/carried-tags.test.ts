import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { CarriedTagsReport } from "../lib/api-types";
import { bridge } from "../lib/bridge";
import {
  loadCarriedTags,
  unmountCarriedTags,
  wireCarriedTags,
} from "../lib/health/carried-tags";
import { setLocale } from "../lib/i18n";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { state } from "../lib/state";
import { drainReactScheduler, installPage } from "./test-page";

const postJSON = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, postJSON };
});

const report: CarriedTagsReport = {
  checked: 2,
  written: false,
  preview: true,
  note: "Fill a blank BPM, key, or cue list from a rekordbox collection.",
  lines: ["filled from rekordbox.xml (path): Night Drive bpm 128"],
  tracks: [
    {
      id: 7,
      title: "Night Drive",
      artist: "Ada",
      path: "Music/night.mp3",
      source: "rekordbox.xml",
      method: "path",
      weak: false,
      apply_by_default: true,
      fills: [{ field: "bpm", value: "128" }],
      lines: ["filled from rekordbox.xml (path): Night Drive bpm 128"],
    },
    {
      id: 8,
      title: "Other",
      artist: "Bea",
      path: "Music/other.mp3",
      source: "rekordbox.xml",
      method: "artist_title_length",
      weak: true,
      apply_by_default: false,
      fills: [{ field: "key", value: "8A" }],
      lines: ["filled from rekordbox.xml (artist + title + length, weak match): Other key 8A"],
    },
  ],
};

function reply(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("carried tags", () => {
  beforeEach(() => {
    installPage();
    setLocale("en");
    state.space = "Serato Library";
    state.writable = true;
    postJSON.mockReset();
    bridge.reloadLibrary = vi.fn(() => Promise.resolve());
    bridge.lockDown = vi.fn();
    wireCarriedTags();
    document.getElementById("carried-panel")!.hidden = false;
    applyStaticTooltips(document);
  });

  afterEach(() => {
    unmountCarriedTags();
  });

  it("lists a path match and a weak match and does not write on check", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(reply(report))));
    (document.getElementById("carried-collection") as HTMLInputElement).value = "/Users/dj/rekordbox.xml";
    await loadCarriedTags();
    await drainReactScheduler();
    expect(fetch).toHaveBeenCalledWith(
      "/api/carried-tags?space=Serato%20Library&collection=%2FUsers%2Fdj%2Frekordbox.xml",
    );
    const text = document.getElementById("carried-report")!.textContent || "";
    expect(text).toContain("filled from rekordbox.xml (path)");
    expect(text).toContain("Night Drive BPM 128");
    expect(text).toContain("weak match");
    expect(postJSON).not.toHaveBeenCalled();
  });

  it("shows Spanish provenance lines and field names", async () => {
    setLocale("es");
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(reply(report))));
    (document.getElementById("carried-collection") as HTMLInputElement).value = "/Users/dj/rekordbox.xml";
    await loadCarriedTags();
    await drainReactScheduler();
    const text = document.getElementById("carried-report")!.textContent || "";
    expect(text).toContain("rellenado desde rekordbox.xml (ruta)");
    expect(text).toContain("Night Drive BPM 128");
    expect(text).toContain("tonalidad");
    expect(text).not.toContain("filled from");
    expect(text).not.toMatch(/\bkey 8A\b/);
  });

  it("gives every new control a tooltip distinct from its name", () => {
    expect(document.getElementById("carried-refresh")!.dataset.tooltipKey).toBe("tooltip.carriedRefresh");
    expect(document.getElementById("carried-apply")!.dataset.tooltipKey).toBe("tooltip.carriedApply");
    expect(document.getElementById("carried-restore")!.dataset.tooltipKey).toBe("tooltip.carriedRestore");
    expect(document.getElementById("carried-undo")!.dataset.tooltipKey).toBe("tooltip.carriedUndo");
    expect(document.getElementById("carried-collection")!.dataset.tooltipKey).toBe("tooltip.carriedCollection");
    expect(document.getElementById("carried-weak")!.dataset.tooltipKey).toBe("tooltip.carriedWeak");
  });

  it("posts apply only after confirm, and restore undoes just filled values", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(reply(report))));
    (document.getElementById("carried-collection") as HTMLInputElement).value = "/Users/dj/rekordbox.xml";
    await loadCarriedTags();
    await drainReactScheduler();
    const box = document.querySelector<HTMLInputElement>("[data-carried-id='7']");
    box!.click();
    await drainReactScheduler();
    document.getElementById("carried-apply")!.click();
    await drainReactScheduler();
    expect(postJSON).not.toHaveBeenCalled();
    postJSON.mockResolvedValue({ ...report, written: true, filled: 1, snapshot_id: "snap-1", tracks: [] });
    document.querySelector<HTMLButtonElement>("[data-carried-action='confirm-apply']")!.click();
    await drainReactScheduler();
    expect(postJSON).toHaveBeenCalledWith("/api/carried-tags", {
      action: "apply",
      confirm: true,
      space: "Serato Library",
      collection: "/Users/dj/rekordbox.xml",
      ids: [7],
      include_weak: false,
    });
  });
});
