/**
 * Check drive lists crates on the source stick for clone.
 */

import { createElement, act } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import { StickClonePanel } from "../../components/StickClonePanel";
import { setStickDrive } from "../../lib/gig/portable";
import { t } from "../../lib/i18n";
import { drainReactScheduler, installPage } from "../test-page";

describe("StickClonePanel", () => {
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

  it("shows the clone heading and dest field", () => {
    flushSync(() => {
      root.render(createElement(AppProviders, { children: createElement(StickClonePanel) }));
    });
    expect(host.querySelector("#stick-clone-heading")?.textContent).toBe(t("stickClone.heading"));
    expect(host.querySelector("#stick-clone-dest")).not.toBeNull();
    expect(host.querySelector("#stick-clone-preview")?.getAttribute("data-tooltip")).not.toBe(
      host.querySelector("#stick-clone-preview")?.textContent,
    );
  });

  it("loads crates when the stick is chosen", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      expect(url.startsWith("/api/stick-clone?")).toBe(true);
      return new Response(
        JSON.stringify({
          preview: true,
          crates: [{ name: "Gig", track_count: 1 }],
          playlists: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    flushSync(() => {
      root.render(createElement(AppProviders, { children: createElement(StickClonePanel) }));
    });
    await act(async () => {
      setStickDrive("/Volumes/STICK");
    });
    await act(async () => {
      await drainReactScheduler();
    });
    expect(fetchMock).toHaveBeenCalled();
  });
});
