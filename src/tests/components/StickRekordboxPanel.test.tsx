/**
 * Check drive loads rekordbox stick status and keeps PreMerge off by default.
 */

import { createElement, act } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import { StickRekordboxPanel } from "../../components/StickRekordboxPanel";
import { setStickDrive } from "../../lib/gig/portable";
import { t } from "../../lib/i18n";
import { drainReactScheduler, installPage } from "../test-page";

const ready = {
  status: "ready",
  snapshot_id: "snap-1",
  audio_covered: false,
  premerge_available: true,
  default_source: "snapshot",
  premerge: {
    available: true,
    default: false,
    folders: [{ name: "2026-12-01 120000", complete: true, files: ["export.pdb"] }],
  },
};

describe("StickRekordboxPanel", () => {
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    installPage();
    setStickDrive("");
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    root.unmount();
    host.remove();
    setStickDrive("");
    vi.unstubAllGlobals();
  });

  it("says audio is not covered and keeps PreMerge unchecked", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      expect(String(input).startsWith("/api/stick-rekordbox?")).toBe(true);
      return new Response(JSON.stringify(ready), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    flushSync(() => {
      root.render(createElement(AppProviders, { children: createElement(StickRekordboxPanel) }));
    });
    await act(async () => {
      setStickDrive("/Volumes/STICK");
    });
    await act(async () => {
      await drainReactScheduler();
    });
    expect(host.textContent).toContain(t("stickRekordbox.audio"));
    const box = host.querySelector<HTMLInputElement>("#stick-rekordbox-premerge");
    expect(box?.checked).toBe(false);
    expect(host.querySelector("#stick-rekordbox-snapshot")?.getAttribute("data-tooltip-key")).toBe(
      "tooltip.stickRekordboxSnapshot",
    );
    expect(host.querySelector("#stick-rekordbox-restore")?.getAttribute("data-tooltip-key")).toBe(
      "tooltip.stickRekordboxRestore",
    );
    const restore = host.querySelector<HTMLElement>("#stick-rekordbox-restore");
    expect(restore?.dataset.tooltip).not.toBe(restore?.textContent?.trim());
  });
});
