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

  it("keeps clone disabled until a preview of the same target", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("dest=")) {
        return new Response(
          JSON.stringify({
            preview: true,
            dest: "/Volumes/USB2",
            mode: "clone",
            fingerprint: "plan-1",
            track_count: 1,
            bytes: 4,
            free_bytes: 9,
            different_library: true,
            crates: [],
            playlists: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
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
    const dest = host.querySelector("#stick-clone-dest") as HTMLInputElement;
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    await act(async () => {
      setValue?.call(dest, "/Volumes/USB2");
      dest.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const write = host.querySelector("#stick-clone-write") as HTMLButtonElement;
    expect(write.disabled).toBe(true);
    await act(async () => {
      (host.querySelector("#stick-clone-preview") as HTMLButtonElement).click();
    });
    await act(async () => {
      await drainReactScheduler();
    });
    expect(host.textContent).toContain(t("stickClone.different"));
    expect(write.disabled).toBe(true);
    const confirm = host.querySelector("#stick-clone-confirm-different") as HTMLInputElement;
    expect(confirm).not.toBeNull();
    await act(async () => {
      confirm.click();
    });
    expect(write.disabled).toBe(false);
  });
});
