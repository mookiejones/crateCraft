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
import { rekordboxExportUrl } from "../lib/ui/dialogs";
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
      excluded: [{ id: 1, name: "Same", artist: "Artist", rule: "crate Incoming" }],
      stale: [{ kind: "crate", reason: "deleted", name: "Incoming" }],
    })).toEqual([
      "1 track was left out by the Never export list.",
      "Left out (crate Incoming): Artist - Same.",
      "Never export crate Incoming is missing. Tracks from that crate were not matched by id.",
    ]);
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
    const add = host.querySelector("#never-export-add") as HTMLButtonElement;
    expect(add.getAttribute("data-tooltip-key")).toBe("tooltip.neverExportAdd");
    expect(add.getAttribute("data-tooltip")).not.toBe(add.textContent);
    const kind = host.querySelector("#never-export-kind") as HTMLSelectElement;
    expect(kind.getAttribute("data-tooltip-key")).toBe("tooltip.neverExportKind");
    root.unmount();
  });
});
