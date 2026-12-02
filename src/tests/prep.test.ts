/**
 * Prep for gig posts the chosen folders and does not send a role.
 * Sync and Prep stay off while Serato is open. Remember stays on.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { loadPrep, unmountPrep, wirePrep } from "../lib/gig/prep";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

const listing = {
  roles: [{ key: "/Volumes/GIG", role: "gig", name: "GIG" }],
  connected: [
    { key: "/Volumes/MAIN", name: "MAIN", root: "/Volumes/MAIN", role: "main" },
    { key: "/Volumes/GIG", name: "GIG", root: "/Volumes/GIG", role: "gig" },
  ],
};

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  installPage();
  applyStaticTooltips(document);
  state.writable = true;
  wirePrep();
});

afterEach(() => {
  unmountPrep();
  vi.unstubAllGlobals();
});

describe("prep for gig", () => {
  it("stamps a tooltip on every new control", () => {
    for (const id of ["prep-drive", "prep-role", "prep-remember", "prep-source", "prep-dest", "prep-sync", "prep-go"]) {
      expect(el(id as "prep-drive").dataset.tooltip?.trim().length, id).toBeGreaterThan(10);
    }
    expect(document.querySelector<HTMLElement>("[data-view='prep']")?.dataset.tooltipKey).toBe("tooltip.viewPrep");
  });

  it("posts sync with the chosen folders and not a role", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn((_url: string, init?: RequestInit) => {
      if (init?.method === "POST") bodies.push(JSON.parse(String(init.body)));
      const payload = init?.method === "POST" ? { copied: 1, skipped: 2, written: true } : listing;
      return Promise.resolve(jsonResponse(payload));
    }));
    await loadPrep();
    el("prep-source").value = "/Volumes/MAIN";
    el("prep-dest").value = "/Volumes/GIG";
    el("prep-sync").click();
    await vi.waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      action: "sync",
      source: "/Volumes/MAIN",
      dest: "/Volumes/GIG",
    });
  });

  it("posts prep for gig without a role", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn((_url: string, init?: RequestInit) => {
      if (init?.method === "POST") bodies.push(JSON.parse(String(init.body)));
      const payload = init?.method === "POST"
        ? { ok: true, step: "eject", detail: "Ejected.", snapshot_id: "snap-1" }
        : listing;
      return Promise.resolve(jsonResponse(payload));
    }));
    await loadPrep();
    el("prep-source").value = "/Volumes/MAIN";
    el("prep-dest").value = "/Volumes/GIG";
    el("prep-go").click();
    await vi.waitFor(() => expect(el("prep-status").textContent).toBe("Ejected."));
    expect(bodies).toHaveLength(1);
    expect(bodies[0]).toEqual({
      action: "prep",
      source: "/Volumes/MAIN",
      dest: "/Volumes/GIG",
    });
  });

  it("disables sync and prep while Serato is open and leaves remember on", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(jsonResponse(listing))));
    state.writable = false;
    await loadPrep();
    expect(el("prep-sync").disabled).toBe(true);
    expect(el("prep-go").disabled).toBe(true);
    expect(el("prep-remember").disabled).toBe(false);
  });
});
