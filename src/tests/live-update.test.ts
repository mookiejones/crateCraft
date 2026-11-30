import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { LiveUpdatePlan } from "../lib/api-types";
import { bridge } from "../lib/bridge";
import {
  loadLiveUpdate,
  repaintLiveUpdate,
  unmountLiveUpdate,
  wireLiveUpdate,
} from "../lib/health/live-update";
import { setLocale } from "../lib/i18n";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { drainReactScheduler, installPage } from "./test-page";

const postJSON = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, postJSON };
});

const report: LiveUpdatePlan = {
  checked: 3,
  heavy: 1,
  heavy_rules: 8,
  heavy_matches: 1000,
  crates: [
    {
      id: 8,
      name: "Warmup",
      path: "Friday / Warmup",
      live_updates: true,
      rule_count: 8,
      match_count: 1200,
      heavy: true,
      toggleable: true,
    },
    {
      id: 9,
      name: "Quiet",
      path: "Quiet",
      live_updates: false,
      rule_count: 1,
      match_count: 4,
      heavy: false,
      toggleable: true,
    },
    {
      id: 10,
      name: "Late",
      path: "Late",
      live_updates: null,
      rule_count: null,
      match_count: 0,
      heavy: false,
      toggleable: false,
    },
  ],
  written: false,
  preview: false,
};

function reply(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function reportText(): string {
  return document.getElementById("live-report")!.textContent || "";
}

describe("live update", () => {
  beforeEach(() => {
    installPage();
    setLocale("en");
    state.space = "Serato Library";
    state.writable = true;
    postJSON.mockReset();
    bridge.reloadLibrary = vi.fn(() => Promise.resolve());
    bridge.lockDown = vi.fn();
    wireLiveUpdate();
    document.getElementById("live-panel")!.hidden = false;
    applyStaticTooltips(document);
  });

  afterEach(async () => {
    unmountLiveUpdate();
    await drainReactScheduler();
    vi.unstubAllGlobals();
    setLocale("en");
  });

  it("checks the heavy crate and leaves an unknown flag alone", async () => {
    const fetchMock = vi.fn(async () => reply(report));
    vi.stubGlobal("fetch", fetchMock);
    await loadLiveUpdate();
    expect(fetchMock).toHaveBeenCalledWith("/api/live-update?space=Serato%20Library");
    expect(reportText()).toContain("3 smart crates. 1 is heavy.");
    expect(reportText()).toContain("8 or more rules");
    expect(reportText()).toContain("1,000 or more matches");
    expect(reportText()).toContain("Friday / Warmup");
    expect(reportText()).toContain("Live Update unknown");
    expect(reportText()).toContain("left alone");
    const boxes = [...document.querySelectorAll<HTMLInputElement>("[data-live-id]")];
    expect(boxes.map((box) => box.dataset.liveId)).toEqual(["8", "9"]);
    expect(boxes.find((box) => box.dataset.liveId === "8")?.checked).toBe(true);
    expect(boxes.find((box) => box.dataset.liveId === "9")?.checked).toBe(false);
    expect((document.getElementById("live-off") as HTMLButtonElement).disabled).toBe(false);
    expect((document.getElementById("live-on") as HTMLButtonElement).disabled).toBe(true);
  });

  it("confirms only the checked crates whose flag would change", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(report)));
    await loadLiveUpdate();
    postJSON.mockResolvedValueOnce({ ...report, preview: true, written: false });
    document.getElementById("live-off")!.click();
    await vi.waitFor(() => expect(postJSON).toHaveBeenCalled());
    await drainReactScheduler();
    expect(postJSON).toHaveBeenCalledWith("/api/live-update", {
      action: "preview",
      space: "Serato Library",
      ids: [8],
    });
    expect(reportText()).toContain("Nothing is written until you confirm");
    const confirm = document.querySelector<HTMLButtonElement>("[data-live-action='confirm']");
    expect(confirm?.textContent).toContain("Confirm off");
    postJSON.mockResolvedValueOnce({
      ...report,
      preview: false,
      written: true,
      changed: 1,
      snapshot_id: "snap-1",
    });
    vi.stubGlobal("fetch", vi.fn(async () => reply({
      ...report,
      crates: [{ ...report.crates[0], live_updates: false, heavy: false }],
      heavy: 0,
    })));
    confirm!.click();
    await vi.waitFor(() => expect(postJSON).toHaveBeenCalledTimes(2));
    await drainReactScheduler();
    expect(postJSON).toHaveBeenLastCalledWith("/api/live-update", {
      action: "apply",
      space: "Serato Library",
      ids: [8],
      live_updates: false,
      confirm: true,
    });
    expect(document.getElementById("live-status")!.textContent).toContain("Turned Live Update off for 1 smart crate.");
    expect((document.getElementById("live-undo") as HTMLButtonElement).disabled).toBe(false);
  });

  it("does not turn off a crate the DJ unchecked", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply({
      ...report,
      heavy: 2,
      crates: [
        report.crates[0],
        { ...report.crates[0], id: 11, name: "Other", path: "Other" },
        report.crates[2],
      ],
    })));
    await loadLiveUpdate();
    document.querySelector<HTMLInputElement>("[data-live-id='11']")!.click();
    await drainReactScheduler();
    postJSON.mockResolvedValueOnce({ ...report, preview: true });
    document.getElementById("live-off")!.click();
    await vi.waitFor(() => expect(postJSON).toHaveBeenCalled());
    await drainReactScheduler();
    expect(postJSON).toHaveBeenCalledWith("/api/live-update", {
      action: "preview",
      space: "Serato Library",
      ids: [8],
    });
  });

  it("gives every live-update control a tooltip distinct from its name", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(report)));
    await loadLiveUpdate();
    postJSON.mockResolvedValueOnce({ ...report, preview: true, written: false });
    document.getElementById("live-off")!.click();
    await vi.waitFor(() => expect(postJSON).toHaveBeenCalled());
    await drainReactScheduler();
    expect(document.getElementById("live-refresh")!.dataset.tooltipKey).toBe("tooltip.liveRefresh");
    expect(document.getElementById("live-off")!.dataset.tooltipKey).toBe("tooltip.liveOff");
    expect(document.getElementById("live-on")!.dataset.tooltipKey).toBe("tooltip.liveOn");
    expect(document.getElementById("live-undo")!.dataset.tooltipKey).toBe("tooltip.liveUndo");
    expect(document.querySelector<HTMLElement>('[data-view="live"]')!.dataset.tooltipKey).toBe("tooltip.viewLive");
    const box = document.querySelector<HTMLInputElement>("[data-live-id='8']");
    expect(box!.dataset.tooltipKey).toBe("tooltip.livePick");
    expect(box!.getAttribute("aria-label")).toBe("Warmup");
    expect(box!.dataset.tooltip).not.toBe(box!.getAttribute("aria-label"));
    const confirm = document.querySelector<HTMLButtonElement>("[data-live-action='confirm']");
    expect(confirm!.dataset.tooltipKey).toBe("tooltip.liveConfirmOff");
    expect(confirm!.dataset.tooltip).not.toBe(confirm!.textContent?.trim());
    expect(document.getElementById("live-off")!.dataset.tooltip).not.toBe(
      document.getElementById("live-off")!.textContent?.trim(),
    );
    expect(document.querySelector<HTMLElement>('[data-view="live"]')!.dataset.tooltip).not.toBe(
      document.querySelector<HTMLElement>('[data-view="live"]')!.textContent?.trim(),
    );
  });

  it("repaints in Spanish without fetching again", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(report)));
    await loadLiveUpdate();
    setLocale("es");
    repaintLiveUpdate();
    await drainReactScheduler();
    expect(reportText()).toContain("es pesada");
    expect(reportText()).toContain("Actualización en vivo desconocida");
    expect(reportText()).toContain("se queda como está");
  });
});
