import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { KeyChangesReport } from "../lib/api-types";
import { bridge } from "../lib/bridge";
import {
  loadKeyChanges,
  repaintKeyChanges,
  unmountKeyChanges,
  wireKeyChanges,
} from "../lib/health/key-changes";
import { setLocale } from "../lib/i18n";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { state } from "../lib/state";
import { drainReactScheduler, installPage } from "./test-page";

const postJSON = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, postJSON };
});

const report: KeyChangesReport = {
  checked: 4,
  changed: 1,
  disagree_only: false,
  note: "Re-scan File Info in Serato, or restore the key crateCraft wrote. This check does not launch Serato.",
  written: false,
  tracks: [
    {
      id: 7,
      title: "Night Drive",
      artist: "Ada",
      path: "Music/night.mp3",
      old: "8A",
      new: "1A",
      file_key: "1A",
      disagree: true,
    },
    {
      id: 8,
      title: "Same",
      artist: "Ada",
      path: "Music/same.mp3",
      old: "8A",
      new: "8A",
      file_key: null,
      disagree: false,
    },
  ],
};

const disagreeOnly: KeyChangesReport = {
  ...report,
  disagree_only: true,
  tracks: report.tracks.filter((row) => row.disagree),
};

function reply(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("key changes", () => {
  beforeEach(() => {
    installPage();
    setLocale("en");
    state.space = "Serato Library";
    state.writable = true;
    postJSON.mockReset();
    bridge.reloadLibrary = vi.fn(() => Promise.resolve());
    bridge.lockDown = vi.fn();
    wireKeyChanges();
    document.getElementById("keychange-panel")!.hidden = false;
    applyStaticTooltips(document);
  });

  afterEach(() => {
    unmountKeyChanges();
  });

  it("lists a changed key and does not write on check", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(reply(report))));
    await loadKeyChanges();
    await drainReactScheduler();
    expect(fetch).toHaveBeenCalledWith("/api/key-changes?space=Serato%20Library");
    expect(document.getElementById("keychange-report")!.textContent).toContain("8A");
    expect(document.getElementById("keychange-report")!.textContent).toContain("Night Drive");
    expect(postJSON).not.toHaveBeenCalled();
    expect((document.getElementById("keychange-restore") as HTMLButtonElement).disabled).toBe(false);
  });

  it("reloads with disagree only and hides a matching key", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(reply(report))
      .mockResolvedValueOnce(reply(disagreeOnly));
    vi.stubGlobal("fetch", fetchMock);
    await loadKeyChanges();
    await drainReactScheduler();
    const box = document.getElementById("keychange-disagree") as HTMLInputElement;
    box.checked = true;
    box.dispatchEvent(new Event("change", { bubbles: true }));
    await drainReactScheduler();
    expect(fetchMock).toHaveBeenLastCalledWith("/api/key-changes?space=Serato%20Library&disagree_only=1");
    expect(document.getElementById("keychange-report")!.textContent).not.toContain("Same");
    expect(postJSON).not.toHaveBeenCalled();
  });

  it("does not write when restore is cancelled or nothing is included", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(reply(report))));
    await loadKeyChanges();
    await drainReactScheduler();
    document.getElementById("keychange-restore")!.click();
    await drainReactScheduler();
    expect(postJSON).not.toHaveBeenCalled();
    expect(document.getElementById("keychange-status")!.textContent).toBe("No keys were selected.");

    const include = document.querySelector<HTMLInputElement>("[data-keychange-id='7']");
    expect(include).not.toBeNull();
    include!.click();
    await drainReactScheduler();
    document.getElementById("keychange-restore")!.click();
    await drainReactScheduler();
    expect(postJSON).not.toHaveBeenCalled();
    expect(document.getElementById("keychange-report")!.textContent).toContain("Nothing is written until you confirm");
  });

  it("restores only the included key and undo posts that snapshot", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(reply(report))));
    await loadKeyChanges();
    await drainReactScheduler();
    document.querySelector<HTMLInputElement>("[data-keychange-id='7']")!.click();
    await drainReactScheduler();
    document.getElementById("keychange-restore")!.click();
    await drainReactScheduler();
    postJSON.mockResolvedValueOnce({
      ...report,
      written: true,
      restored: 1,
      snapshot_id: "snap-9",
      tracks: [],
      changed: 0,
    });
    document.querySelector<HTMLButtonElement>("[data-keychange-action='confirm-restore']")!.click();
    await drainReactScheduler();
    expect(postJSON).toHaveBeenCalledWith("/api/key-changes", {
      action: "restore",
      confirm: true,
      space: "Serato Library",
      ids: [7],
      expected: { "7": "1A" },
      disagree_only: false,
    });
    expect(document.getElementById("keychange-status")!.textContent).toContain("Restored 1 key");
    expect((document.getElementById("keychange-undo") as HTMLButtonElement).disabled).toBe(false);

    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(reply({ ...report, changed: 0, tracks: [] }))));
    postJSON.mockResolvedValueOnce({ ok: true, written: true, undone: true, snapshot_id: "snap-9" });
    document.getElementById("keychange-undo")!.click();
    await drainReactScheduler();
    expect(postJSON).toHaveBeenLastCalledWith("/api/key-changes", {
      action: "undo",
      confirm: true,
      snapshot_id: "snap-9",
      space: "Serato Library",
    });
  });

  it("shows a failed read-back and gives every control a tooltip", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(reply(report))));
    await loadKeyChanges();
    await drainReactScheduler();
    document.querySelector<HTMLInputElement>("[data-keychange-id='7']")!.click();
    await drainReactScheduler();
    document.getElementById("keychange-restore")!.click();
    await drainReactScheduler();
    postJSON.mockRejectedValueOnce(Object.assign(
      new Error("The key did not read back, so the library was put back."),
      { status: 409 },
    ));
    document.querySelector<HTMLButtonElement>("[data-keychange-action='confirm-restore']")!.click();
    await drainReactScheduler();
    expect(document.getElementById("keychange-status")!.textContent).toContain("put back");
    expect(bridge.lockDown).toHaveBeenCalled();

    repaintKeyChanges();
    expect(document.getElementById("keychange-refresh")!.dataset.tooltipKey).toBe("tooltip.keychangeRefresh");
    expect(document.getElementById("keychange-disagree")!.dataset.tooltipKey).toBe("tooltip.keychangeDisagree");
    expect(document.getElementById("keychange-restore")!.dataset.tooltipKey).toBe("tooltip.keychangeRestore");
    expect(document.getElementById("keychange-undo")!.dataset.tooltipKey).toBe("tooltip.keychangeUndo");
    expect(document.querySelector<HTMLElement>('[data-view="keychange"]')!.dataset.tooltipKey).toBe("tooltip.viewKeychange");
    expect(document.querySelector<HTMLElement>("[data-keychange-action='confirm-restore']")!.dataset.tooltipKey).toBe("tooltip.keychangeConfirmRestore");

    state.writable = false;
    await loadKeyChanges();
    await drainReactScheduler();
    expect((document.getElementById("keychange-restore") as HTMLButtonElement).disabled).toBe(true);
  });
});
