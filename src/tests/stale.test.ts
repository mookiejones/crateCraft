/**
 * Stale stick reads the stick and stays on while Serato is open.
 * An empty path does not ask the server.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { setLocale } from "../lib/i18n";
import { loadStale, repaintStale, unmountStale, wireStale } from "../lib/gig/stale";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  installPage();
  applyStaticTooltips(document);
  setLocale("en");
  state.writable = true;
  state.space = "Serato Library";
  wireStale();
});

afterEach(() => {
  unmountStale();
  vi.unstubAllGlobals();
});

describe("stale stick", () => {
  it("stamps a tooltip on every new control", () => {
    for (const id of ["stale-drive", "stale-run"] as const) {
      expect(el(id).dataset.tooltip?.trim().length, id).toBeGreaterThan(10);
    }
    expect(document.querySelector<HTMLElement>("[data-view='stale']")?.dataset.tooltipKey).toBe("tooltip.viewStale");
  });

  it("does not fetch when the path is empty", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    el("stale-drive").value = "  ";
    el("stale-run").click();
    await vi.waitFor(() => expect(el("stale-status").textContent).toBe("Choose a stick to compare."));
    expect(fetchMock).not.toHaveBeenCalled();
    expect(el("stale-run").disabled).toBe(false);
  });

  it("compares the stick and stays on while Serato is open", async () => {
    state.writable = false;
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      urls.push(String(url));
      return Promise.resolve(jsonResponse({
        missing_count: 1,
        coverage: { export_pdb: "not_checked", onelibrary: "not_checked", serato: "checked" },
        passed: { export_pdb: false, onelibrary: false, serato: true },
        crates: [{ name: "Friday", missing: [{ track: "Song", path: "Z:\\Song.mp3", code: "not_on_stick" }] }],
      }));
    }));
    el("stale-panel").hidden = false;
    el("stale-drive").value = "/Volumes/GIG";
    el("stale-run").click();
    await vi.waitFor(() => expect(el("stale-report").textContent).toContain("Not on this stick."));
    expect(urls[0]).toContain("drive=%2FVolumes%2FGIG");
    expect(urls[0]).toContain("space=Serato%20Library");
    expect(el("stale-status").textContent).toBe("1 tracks are not on the stick.");
    expect(el("stale-report").textContent).toContain("export.pdb: Not checked");
    expect(el("stale-report").textContent).toContain("_Serato_: Checked");
    expect(el("stale-run").disabled).toBe(false);
    expect(document.activeElement).toBe(el("stale-report"));
    setLocale("es");
    repaintStale();
    expect(el("stale-report").textContent).toContain("No está en este pendrive.");
    expect(el("stale-report").textContent).toContain("No comprobado");
  });

  it("loads again when the field already has a path", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(jsonResponse({
      missing_count: 0,
      coverage: { export_pdb: "checked", onelibrary: "not_checked", serato: "not_checked" },
      crates: [],
    }))));
    el("stale-drive").value = "/Volumes/GIG";
    await loadStale();
    expect(el("stale-status").textContent).toBe("Every crate track is on the stick.");
  });
});
