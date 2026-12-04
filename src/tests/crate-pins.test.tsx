/**
 * Pinned crates (#545): stale pins drop out, pin and unpin post only
 * /api/crate-pins, and the strip opens a crate with one click.
 */

import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CrateProvider } from "../containers/CrateContext";
import type { Crate, CratePin } from "../lib/api-types";
import { loadCratePins, toggleCratePin } from "../lib/crates/crate-pins";
import { isPinned, pinMatches, pinnedRows } from "../lib/crates/crate-pins-view";
import { readCrateSnapshot } from "../lib/crates/crate-store";
import { setLocale, t } from "../lib/i18n";
import { crateValue } from "../lib/storybook/fixtures";
import { state } from "../lib/state";
import { PinnedCrates } from "../pages/PinnedCrates";
import { installPage } from "./test-page";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const crates: Crate[] = [
  { id: 1, name: "Tonight", added: 100, count: 12, color: 0xcc0000 },
  { id: 2, name: "Warmup", added: 200, count: 4 },
  { id: 3, name: "Do not play", added: 300, tracks: [1, 2, 3] },
];

describe("pinned crate rows", () => {
  it("keeps pinned order and marks the open crate", () => {
    const pins: CratePin[] = [
      { id: 3, added: 300, name: "Do not play" },
      { id: 1, added: 100, name: "Tonight" },
    ];
    expect(pinnedRows(pins, crates, 1)).toEqual([
      { id: 3, name: "Do not play", color: null, count: 3, selected: false },
      { id: 1, name: "Tonight", color: 0xcc0000, count: 12, selected: true },
    ]);
  });

  it("drops a pin whose crate was deleted in Serato", () => {
    const pins: CratePin[] = [
      { id: 9, added: 900, name: "Gone" },
      { id: 2, added: 200, name: "Warmup" },
    ];
    expect(pinnedRows(pins, crates, "all").map((row) => row.id)).toEqual([2]);
    expect(isPinned(pins, crates, 9)).toBe(false);
  });

  it("drops a pin when Serato reused the id for a different crate", () => {
    const reused: CratePin = { id: 2, added: 150, name: "Old warmup" };
    expect(pinMatches(reused, crates[1])).toBe(false);
    expect(pinnedRows([reused], crates, 2)).toEqual([]);
    expect(isPinned([reused], crates, 2)).toBe(false);
  });

  it("uses the current crate name, not the stored one, after a rename", () => {
    const pins: CratePin[] = [{ id: 1, added: 100, name: "Old name" }];
    expect(pinnedRows(pins, crates, "all")[0]?.name).toBe("Tonight");
  });

  it("matches on id alone when an added time is unknown", () => {
    expect(pinMatches({ id: 2, added: null, name: "" }, crates[1])).toBe(true);
    expect(pinMatches({ id: 5, added: 1, name: "" }, { id: 5, name: "No time" })).toBe(true);
    expect(isPinned([{ id: 1, added: 100, name: "" }], crates, "all")).toBe(false);
  });
});

describe("pin and unpin", () => {
  const calls: Array<{ url: string; body: unknown }> = [];
  let stored: CratePin[] = [];

  beforeEach(() => {
    installPage();
    setLocale("en");
    state.space = "Serato Library";
    state.crates = crates.map((crate) => ({ ...crate }));
    state.activeCrate = 1;
    state.cratePins = [];
    stored = [];
    calls.length = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
        calls.push({ url: String(url), body });
        if (body?.action === "pin") {
          stored = [...stored, { id: body.id as number, added: body.added as number | null, name: body.name as string }];
        } else if (body?.action === "unpin") {
          stored = stored.filter((pin) => pin.id !== body.id);
        }
        return json({ space: "Serato Library", pins: stored });
      }),
    );
  });

  afterEach(() => {
    state.cratePins = [];
    state.crates = [];
    state.activeCrate = "all";
    vi.unstubAllGlobals();
  });

  it("pins with the crate's added time, then unpins, posting only crate-pins", async () => {
    await toggleCratePin(1);
    expect(calls).toEqual([
      {
        url: "/api/crate-pins",
        body: { action: "pin", space: "Serato Library", id: 1, added: 100, name: "Tonight" },
      },
    ]);
    expect(readCrateSnapshot().activePinned).toBe(true);
    expect(readCrateSnapshot().pinned.map((row) => row.id)).toEqual([1]);

    await toggleCratePin(1);
    expect(calls[1]?.body).toEqual({ action: "unpin", space: "Serato Library", id: 1 });
    expect(readCrateSnapshot().activePinned).toBe(false);
    expect(readCrateSnapshot().pinned).toEqual([]);
    expect(state.crates.map((crate) => crate.id)).toEqual([1, 2, 3]);
    expect(calls.every((call) => call.url.startsWith("/api/crate-pins"))).toBe(true);
  });

  it("unpins a stale pin whose crate is gone", async () => {
    stored = [{ id: 9, added: 900, name: "Gone" }];
    state.cratePins = [...stored];
    await toggleCratePin(9);
    expect(calls[0]?.body).toEqual({ action: "unpin", space: "Serato Library", id: 9 });
    expect(state.cratePins).toEqual([]);
  });

  it("loads pins saved for this space and ignores another space's reply", async () => {
    stored = [{ id: 2, added: 200, name: "Warmup" }];
    await loadCratePins("Serato Library");
    expect(calls[0]?.url).toBe("/api/crate-pins?space=Serato%20Library");
    expect(state.cratePins).toEqual(stored);

    vi.stubGlobal("fetch", vi.fn(async () => json({ space: "Serato Video", pins: [{ id: 3, added: 300, name: "x" }] })));
    await loadCratePins("Serato Video");
    expect(state.cratePins).toEqual(stored);
  });

  it("keeps the strip as it was when the pin file cannot be read", async () => {
    state.cratePins = [{ id: 2, added: 200, name: "Warmup" }];
    vi.stubGlobal("fetch", vi.fn(async () => json({ error: "boom" }, 500)));
    await loadCratePins("Serato Library");
    expect(state.cratePins).toEqual([{ id: 2, added: 200, name: "Warmup" }]);
  });
});

describe("pinned strip", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    installPage();
    setLocale("en");
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
  });

  it("renders nothing when no crate is pinned", () => {
    flushSync(() => {
      root.render(<CrateProvider value={crateValue()}><PinnedCrates /></CrateProvider>);
    });
    expect(host.querySelector(".pinned-crates")).toBeNull();
  });

  it("opens a pinned crate in one click and unpins from the × button", () => {
    const select = vi.fn();
    const togglePin = vi.fn();
    const value = crateValue({
      select,
      togglePin,
      pinned: [
        { id: 3, name: "Do not play", color: null, count: 3, selected: false },
        { id: 1, name: "Tonight", color: 0xcc0000, count: 12, selected: true },
      ],
    });
    flushSync(() => {
      root.render(<CrateProvider value={value}><PinnedCrates /></CrateProvider>);
    });
    const nav = host.querySelector("nav.pinned-crates");
    expect(nav?.getAttribute("aria-labelledby")).toBe("pinned-crates-heading");
    const open = [...host.querySelectorAll<HTMLButtonElement>(".pinned-crate")];
    expect(open.map((button) => button.textContent)).toEqual(["Do not play3", "Tonight12"]);
    expect(open[1]?.getAttribute("aria-current")).toBe("true");
    expect(open[0]?.getAttribute("aria-current")).toBeNull();
    expect(open[0]?.getAttribute("data-tooltip")).toBe(t("tooltip.openPinnedCrate", { name: "Do not play" }));

    open[0]?.click();
    expect(select).toHaveBeenCalledWith(3, expect.anything());

    const unpin = host.querySelector<HTMLButtonElement>('.pinned-unpin[data-id="1"]');
    expect(unpin?.getAttribute("aria-label")).toBe(t("cratePins.unpinNamed", { name: "Tonight" }));
    expect(unpin?.getAttribute("data-tooltip")).toBe(t("tooltip.unpinCrate", { name: "Tonight" }));
    expect(unpin?.getAttribute("data-tooltip")).not.toBe(unpin?.getAttribute("aria-label"));
    unpin?.click();
    expect(togglePin).toHaveBeenCalledWith(1);
    expect(select).toHaveBeenCalledTimes(1);
  });
});
