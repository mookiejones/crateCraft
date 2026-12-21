/**
 * USB stick presets preview first. Clear stays off until confirm.
 * Apply stays off while Serato is open. Save stays on.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { loadUsbPresets, unmountUsbPresets, wireUsbPresets } from "../lib/gig/usb-presets";
import { t } from "../lib/i18n";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

const listing = {
  presets: [{ id: "abc", name: "Black tie", crates: [{ id: 10, name: "Openers" }], layout: { music_folder: "Music", serato: true, rekordbox: false } }],
  crates: [{ id: 10, name: "Openers", tracks: 1 }],
  connected: [
    { key: "/Volumes/GIG", name: "GIG", root: "/Volumes/GIG", role: "gig" },
    { key: "/Volumes/SHELF", name: "SHELF", root: "/Volumes/SHELF", role: "archive" },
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
  state.space = "Serato Library";
  wireUsbPresets();
});

afterEach(() => {
  unmountUsbPresets();
  vi.unstubAllGlobals();
});

describe("usb stick presets", () => {
  it("stamps a tooltip on every new control, distinct from the name", () => {
    const ids = [
      "usb-preset-name",
      "usb-preset-select",
      "usb-preset-stick",
      "usb-preset-music",
      "usb-preset-crates",
      "usb-preset-serato",
      "usb-preset-rekordbox",
      "usb-preset-quantize",
      "usb-preset-tempo",
      "usb-preset-hotcues",
      "usb-preset-clear",
      "usb-preset-save",
      "usb-preset-delete",
      "usb-preset-preview",
      "usb-preset-apply",
      "usb-preset-undo",
    ] as const;
    for (const id of ids) {
      const node = el(id);
      expect(node.dataset.tooltip?.trim().length, id).toBeGreaterThan(10);
      const name = node.getAttribute("aria-label") || node.textContent || "";
      expect(node.dataset.tooltip, id).not.toBe(name);
    }
  });

  it("hides archive drives and leaves clear unchecked", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(listing)));
    await loadUsbPresets();
    const stick = el("usb-preset-stick");
    expect([...stick.options].map((option) => option.value)).toEqual(["/Volumes/GIG"]);
    expect(el("usb-preset-clear").checked).toBe(false);
    expect(el("usb-preset-select").textContent).toContain("Black tie");
  });

  it("preview posts clear_playlists false by default", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/usb-presets") && init?.method === "POST") {
        bodies.push(JSON.parse(String(init.body)));
        return jsonResponse({ preview: true, written: false, fingerprint: "f", existing_playlists: [], writes: [], notes: [] });
      }
      return jsonResponse(listing);
    }));
    await loadUsbPresets();
    el("usb-preset-select").value = "abc";
    el("usb-preset-stick").value = "/Volumes/GIG";
    el("usb-preset-preview").click();
    await vi.waitFor(() => expect(bodies.length).toBe(1));
    expect(bodies[0]).toMatchObject({ action: "preview", clear_playlists: false, confirm_clear: false });
  });

  it("disables apply while writes are locked", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(listing)));
    state.writable = false;
    await loadUsbPresets();
    expect(el("usb-preset-apply").disabled).toBe(true);
    expect(el("usb-preset-save").disabled).toBe(false);
  });

  it("uses translated strings", () => {
    expect(t("usbPreset.heading")).toBe("USB stick presets");
    expect(t("tooltip.usbPresetClear").length).toBeGreaterThan(10);
  });
});
