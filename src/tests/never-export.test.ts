/**
 * Never export preview sentences and Settings controls (#651).
 */

import { createElement } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../app/providers";
import { NeverExportPanel } from "../components/NeverExportPanel";
import { neverExportLines, neverExportRuleLabel } from "../lib/never-export";
import { setLocale, t } from "../lib/i18n";
import { state } from "../lib/state";
import { el } from "../lib/dom";
import { rekordboxExportUrl } from "../lib/ui/dialogs";
import { exportPlaylistM3u, wireM3uDialog } from "../lib/ui/views";
import { installPage } from "./test-page";

describe("never export copy", () => {
  beforeEach(() => {
    setLocale("en");
  });

  afterEach(() => {
    setLocale("en");
  });

  it("names excluded tracks, the matching rule, and a deleted crate", () => {
    expect(neverExportLines({
      excluded: [{
        id: 1,
        name: "Same",
        artist: "Artist",
        rule: "crate Incoming",
        rule_kind: "crate",
        rule_name: "Incoming",
      }],
      stale: [{ kind: "crate", reason: "deleted", name: "Incoming" }],
    })).toEqual([
      "1 track was left out by the Never export list.",
      "Left out (crate Incoming): Artist - Same.",
      "Never export crate Incoming is missing. Tracks from that crate were not matched by id.",
    ]);
    setLocale("es");
    expect(neverExportLines({
      excluded: [{
        id: 1,
        name: "Same",
        artist: "Artist",
        rule: "crate Incoming",
        rule_kind: "crate",
        rule_name: "Incoming",
      }],
    })).toEqual([
      "1 pista quedó fuera por la lista Nunca exportar.",
      "Fuera (caja Incoming): Artist - Same.",
    ]);
    setLocale("en");
    expect(neverExportLines({ skipped: true })).toEqual([
      t("neverExport.skipped"),
    ]);
    expect(neverExportRuleLabel({ id: "a", kind: "tag", field: "genre", value: "Do-Not-Play" })).toBe(
      "Tag genre Do-Not-Play",
    );
  });
});

describe("never export Rekordbox override", () => {
  beforeEach(() => {
    installPage();
    state.mode = "crates";
    state.space = "Serato Library";
    state.activeCrate = "all";
  });

  it("sends never_export=0 only when the one-export box is checked", () => {
    const skip = document.getElementById("rekordbox-never-export-skip") as HTMLInputElement;
    expect(skip.checked).toBe(false);
    expect(rekordboxExportUrl(true)).toContain("never_export=1");
    skip.checked = true;
    expect(rekordboxExportUrl(true)).toContain("never_export=0");
    expect(skip.checked).toBe(true);
  });
});

describe("never export M3U preview", () => {
  beforeEach(() => {
    installPage();
    setLocale("en");
    state.mode = "crates";
    state.space = "Serato Library";
    state.activeCrate = "all";
    state.seratoRunning = false;
    wireM3uDialog();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    setLocale("en");
  });

  it("previews omitted tracks and downloads only after Download", async () => {
    const playlist = [
      "#EXTM3U",
      "#PLAYLIST:All",
      "# omitted, never export (crate Incoming): Artist - Same",
      "#EXTINF:180,Artist - Same",
      "Music/same-b.mp3",
      "",
    ].join("\n");
    const fetchMock = vi.fn(async (url: string) => {
      expect(String(url)).toContain("/api/export.m3u");
      const skip = String(url).includes("never_export=0");
      const body = skip
        ? "#EXTM3U\n# never export list turned off for this export\nMusic/same-a.mp3\n"
        : playlist;
      return new Response(body, { status: 200, headers: { "Content-Type": "audio/x-mpegurl" } });
    });
    vi.stubGlobal("fetch", fetchMock);
    const tags: string[] = [];
    const real = document.createElement.bind(document);
    vi.spyOn(document, "createElement").mockImplementation((tag: string) => {
      tags.push(tag);
      return real(tag);
    });
    exportPlaylistM3u();
    await vi.waitFor(() => expect(el("m3u-dialog").open).toBe(true));
    await vi.waitFor(() => {
      expect(el("m3u-report").textContent).toContain("never export (crate Incoming)");
    });
    expect(tags).not.toContain("a");
    el("m3u-never-export-skip").checked = true;
    el("m3u-never-export-skip").dispatchEvent(new Event("change", { bubbles: true }));
    await vi.waitFor(() => {
      expect(el("m3u-report").textContent).toContain("turned off for this export");
    });
    expect(fetchMock.mock.calls.some((call) => String(call[0]).includes("never_export=0"))).toBe(true);
    el("m3u-download").click();
    expect(tags).toContain("a");
    expect(el("m3u-dialog").open).toBe(false);
  });
});

describe("NeverExportPanel", () => {
  beforeEach(() => {
    installPage();
    setLocale("en");
    state.space = "Serato Library";
    state.crates = [{ id: 4, name: "Incoming", added: 9 }];
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    setLocale("en");
  });

  it("loads the list and gives every new control a tooltip distinct from its label", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
      space: "Serato Library",
      rules: [{ id: "r1", kind: "crate", crate_id: 4, added: 9, name: "Incoming" }],
      stale: [],
    }), { status: 200, headers: { "Content-Type": "application/json" } })));
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    flushSync(() => {
      root.render(createElement(AppProviders, { children: createElement(NeverExportPanel) }));
    });
    await vi.waitFor(() => {
      expect(host.textContent).toContain("Crate Incoming");
    });
    const kindSelect = host.querySelector("#never-export-kind") as HTMLSelectElement;
    kindSelect.value = "folder";
    kindSelect.dispatchEvent(new Event("change", { bubbles: true }));
    await vi.waitFor(() => {
      expect(host.textContent).toContain("Use the stored path from its start");
    });
    const add = host.querySelector("#never-export-add") as HTMLButtonElement;
    expect(add.getAttribute("data-tooltip-key")).toBe("tooltip.neverExportAdd");
    expect(add.getAttribute("data-tooltip")).not.toBe(add.textContent);
    const kind = host.querySelector("#never-export-kind") as HTMLSelectElement;
    expect(kind.getAttribute("data-tooltip-key")).toBe("tooltip.neverExportKind");
    root.unmount();
  });
});
