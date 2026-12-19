import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { EngineCratesPlan } from "../lib/api-types";
import { bridge } from "../lib/bridge";
import {
  loadEngineCrates,
  unmountEngineCrates,
  wireEngineCrates,
} from "../lib/health/engine-crates";
import { setLocale } from "../lib/i18n";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { drainReactScheduler, installPage } from "./test-page";

const postJSON = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, postJSON };
});

const report: EngineCratesPlan = {
  checked: 2,
  in_sync: 1,
  missing: 1,
  stale: 0,
  unreadable: 0,
  crates: [
    {
      id: 8,
      name: "Warmup",
      path: "Warmup",
      filename: "Warmup.crate",
      folder: "Music",
      status: "missing",
      tracks: 2,
    },
  ],
  databases: [{ folder: "Music", status: "missing", missing_tracks: 2 }],
  database_stale: true,
  unverified: "Whether Serato 4 or 5 still writes these legacy files for a new crate is unverified.",
  written: false,
  preview: false,
};

function reply(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function reportText(): string {
  return document.getElementById("engine-report")!.textContent || "";
}

describe("engine crates", () => {
  beforeEach(() => {
    installPage();
    setLocale("en");
    state.space = "Serato Library";
    state.writable = true;
    postJSON.mockReset();
    bridge.reloadLibrary = vi.fn(() => Promise.resolve());
    bridge.lockDown = vi.fn();
    wireEngineCrates();
    document.getElementById("engine-panel")!.hidden = false;
    applyStaticTooltips(document);
  });

  afterEach(async () => {
    unmountEngineCrates();
    await drainReactScheduler();
    vi.unstubAllGlobals();
    setLocale("en");
  });

  it("lists a missing crate and keeps the unverified note", async () => {
    const fetchMock = vi.fn(async () => reply(report));
    vi.stubGlobal("fetch", fetchMock);
    await loadEngineCrates();
    expect(fetchMock).toHaveBeenCalledWith("/api/engine-crates?space=Serato%20Library");
    expect(reportText()).toContain("Warmup");
    expect(reportText()).toContain("Missing");
    expect(reportText()).toContain("unverified");
    expect((document.getElementById("engine-repair") as HTMLButtonElement).disabled).toBe(false);
    expect(document.getElementById("engine-refresh")!.dataset.tooltipKey).toBe("tooltip.engineRefresh");
    expect(document.getElementById("engine-repair")!.getAttribute("aria-label")).toBe("Repair");
    expect(document.getElementById("engine-repair")!.dataset.tooltip).not.toBe("Repair");
  });

  it("previews a repair and writes only after confirm", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(report)));
    await loadEngineCrates();
    postJSON.mockResolvedValueOnce({ ...report, preview: true, written: false });
    document.getElementById("engine-repair")!.click();
    await vi.waitFor(() => expect(postJSON).toHaveBeenCalled());
    await drainReactScheduler();
    expect(postJSON).toHaveBeenCalledWith("/api/engine-crates", {
      action: "preview",
      space: "Serato Library",
    });
    expect(reportText()).toContain("Nothing is written until you confirm");
    postJSON.mockResolvedValueOnce({ ...report, preview: false, written: true, changed: 2, snapshot_id: "snap-1", crates: [], missing: 0, database_stale: false });
    document.querySelector<HTMLButtonElement>("[data-engine-action='confirm']")!.click();
    await vi.waitFor(() => expect(postJSON).toHaveBeenCalledTimes(2));
    expect(postJSON).toHaveBeenLastCalledWith("/api/engine-crates", {
      action: "apply",
      space: "Serato Library",
      confirm: true,
    });
  });
});
