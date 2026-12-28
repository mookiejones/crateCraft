/**
 * Native menu actions call the same controls as the page.
 *
 * Fetch is stubbed. No library file is opened.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { runDesktopAction } from "../lib/ui/desktop-actions";
import { el } from "../lib/dom";
import { state } from "../lib/state";
import { unmountHistoryRescue } from "../lib/ui/views";
import { drainReactScheduler, installPage } from "./test-page";

beforeEach(() => {
  installPage();
  state.mode = "crates";
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } }))));
});

afterEach(async () => {
  unmountHistoryRescue();
  await drainReactScheduler();
});

describe("desktop menu actions", () => {
  it("opens find, focuses search, and opens the shortcut list", () => {
    runDesktopAction("find");
    expect(el("quick-open").open).toBe(true);
    el("quick-open").close();
    runDesktopAction("focus-search");
    expect(document.activeElement).toBe(el("search"));
    runDesktopAction("shortcuts");
    expect(el("settings-dialog").open).toBe(true);
    expect(el("settings-dialog").contains(el("shortcuts-section"))).toBe(true);
  });

  it("clicks the page button for a crate and a playlist action", () => {
    const seen: string[] = [];
    el("crate-new").addEventListener("click", () => seen.push("new"));
    el("export-m3u").addEventListener("click", () => seen.push("export"));
    el("open-help").addEventListener("click", () => seen.push("help"));
    runDesktopAction("new-crate");
    runDesktopAction("export-playlist");
    runDesktopAction("help");
    runDesktopAction("not-a-command");
    expect(seen).toEqual(["new", "export", "help"]);
  });

  it("runs Help dialog actions and opens Settings About", () => {
    const seen: string[] = [];
    el("help-bug").addEventListener("click", () => seen.push("bug"));
    el("help-feature").addEventListener("click", () => seen.push("feature"));
    el("help-github").addEventListener("click", (event) => {
      event.preventDefault();
      seen.push("github");
    });
    el("help-releases").addEventListener("click", (event) => {
      event.preventDefault();
      seen.push("releases");
    });
    runDesktopAction("help-bug");
    runDesktopAction("help-feature");
    runDesktopAction("help-github");
    runDesktopAction("help-releases");
    expect(seen).toEqual(["bug", "feature", "github", "releases"]);
    runDesktopAction("about");
    expect(el("settings-dialog").open).toBe(true);
    expect(el("settings-dialog").contains(el("about-title"))).toBe(true);
    expect(document.activeElement).toBe(el("about-title"));
  });

  it("switches view and space without a second code path", () => {
    const spaces: string[] = [];
    el("space").addEventListener("change", () => spaces.push(el("space").value));
    runDesktopAction("view-history");
    expect(state.mode).toBe("history");
    runDesktopAction("view-health");
    expect(state.mode).toBe("health");
    runDesktopAction("view-portable");
    expect(state.mode).toBe("portable");
    runDesktopAction("view-tags");
    expect(state.mode).toBe("tags");
    runDesktopAction("view-lost");
    expect(state.mode).toBe("lost");
    runDesktopAction("view-sheet");
    expect(state.mode).toBe("sheet");
    runDesktopAction("view-energy");
    expect(state.mode).toBe("energy");
    runDesktopAction("view-reanalyze");
    expect(state.mode).toBe("reanalyze");
    runDesktopAction("view-audio");
    expect(state.mode).toBe("audio");
    runDesktopAction("view-gain");
    expect(state.mode).toBe("gain");
    runDesktopAction("view-keychange");
    expect(state.mode).toBe("keychange");
    runDesktopAction("view-broken");
    expect(state.mode).toBe("broken");
    runDesktopAction("view-streams");
    expect(state.mode).toBe("streams");
    runDesktopAction("view-prep");
    expect(state.mode).toBe("prep");
    runDesktopAction("view-djay");
    expect(state.mode).toBe("djay");
    runDesktopAction("view-stale");
    expect(state.mode).toBe("stale");
    runDesktopAction("view-importstick");
    expect(state.mode).toBe("importstick");
    runDesktopAction("view-usbdrift");
    expect(state.mode).toBe("usbdrift");
    runDesktopAction("view-checklist");
    expect(state.mode).toBe("checklist");
    runDesktopAction("view-rollback");
    expect(state.mode).toBe("rollback");
    runDesktopAction("view-compare");
    expect(state.mode).toBe("compare");
    runDesktopAction("view-all");
    expect(state.mode).toBe("crates");
    runDesktopAction("space:Prepare");
    expect(el("space").value).toBe("Prepare");
    expect(spaces).toEqual(["Prepare"]);
  });
});
