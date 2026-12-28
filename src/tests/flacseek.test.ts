import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FlacSeekReport } from "../lib/api-types";
import { loadFlacSeek, unmountFlacSeek, wireFlacSeek } from "../lib/gig/flac-seek";
import { setLocale } from "../lib/i18n";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { mountSharedDialogs, unmountSharedDialogs } from "../lib/ui/shared-dialog-mount";
import { drainReactScheduler, installPage } from "./test-page";

const report: FlacSeekReport = {
  scope: "crate",
  crate: 5,
  drive: "",
  checked: 2,
  skipped: 0,
  missing: 1,
  too_little_padding: 0,
  files: [
    {
      id: 4,
      name: "No Table",
      artist: "A",
      file: "plain.flac",
      can_fix: true,
      reason: "",
      padding: 4096,
    },
  ],
  read_only: true,
};

function reply(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("flacseek", () => {
  beforeEach(() => {
    installPage();
    setLocale("en");
    state.space = "Serato Library";
    state.activeCrate = 5;
    state.crates = [{ id: 5, name: "Friday" }];
    wireFlacSeek();
    mountSharedDialogs();
    document.getElementById("flacseek-panel")!.hidden = false;
  });

  afterEach(async () => {
    unmountFlacSeek();
    unmountSharedDialogs();
    await drainReactScheduler();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    setLocale("en");
  });

  it("lists a FLAC file with no seek table", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(report)));
    await loadFlacSeek();
    await drainReactScheduler();
    expect(document.getElementById("flacseek-report")!.textContent).toContain("plain.flac");
    expect(document.getElementById("flacseek-report")!.textContent).toContain("Can add a table in padding");
  });

  it("gives Check again a tooltip that differs from its label", () => {
    applyStaticTooltips();
    expect(document.getElementById("flacseek-refresh")!.dataset.tooltipKey).toBe("tooltip.flacseekRefresh");
    expect(document.getElementById("flacseek-refresh")!.textContent).not.toBe(
      document.getElementById("flacseek-refresh")!.dataset.tooltipKey,
    );
  });
});
