/**
 * USB playlist drift reads the stick and stays on while Serato is open.
 * An empty path does not ask the server. The report never offers a merge.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { setLocale } from "../lib/i18n";
import { loadUsbDrift, repaintUsbDrift, unmountUsbDrift, wireUsbDrift } from "../lib/gig/usb-drift";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  installPage();
  applyStaticTooltips(document);
  setLocale("en");
  state.writable = true;
  wireUsbDrift();
});

afterEach(() => {
  unmountUsbDrift();
  vi.unstubAllGlobals();
});

describe("usb playlist drift", () => {
  it("gives every new control a tooltip distinct from its label", () => {
    for (const id of ["usbdrift-drive", "usbdrift-run"] as const) {
      const node = el(id);
      expect(node.dataset.tooltip?.trim().length, id).toBeGreaterThan(10);
      const label = node.getAttribute("aria-label") || node.textContent || "";
      expect(node.dataset.tooltip, id).not.toBe(label);
    }
    expect(document.querySelector<HTMLElement>("[data-view='usbdrift']")?.dataset.tooltipKey).toBe("tooltip.viewUsbdrift");
  });

  it("does not fetch when the path is empty", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    el("usbdrift-drive").value = "  ";
    el("usbdrift-run").click();
    await vi.waitFor(() => expect(el("usbdrift-status").textContent).toBe("Choose a stick to compare."));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("lists drift and tells the DJ to use rekordbox 7.3", async () => {
    state.writable = false;
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      urls.push(String(url));
      return Promise.resolve(jsonResponse({
        writes: false,
        merge: false,
        in_sync: false,
        device_library: "checked",
        onelibrary: "checked",
        findings: [{ kind: "tracks_differ", name: "Friday" }],
        fix: "Plug this stick into rekordbox 7.3 before the gig.",
        export_hunch_verified: false,
        onelibrary_players: ["CDJ-3000X", "XDJ-AZ"],
        onelibrary_players_verified: false,
      }));
    }));
    el("usbdrift-panel").hidden = false;
    el("usbdrift-drive").value = "/Volumes/GIG";
    el("usbdrift-run").click();
    await vi.waitFor(() => expect(el("usbdrift-report").textContent).toContain("Friday"));
    expect(urls[0]).toContain("/api/usb-playlist-drift?drive=%2FVolumes%2FGIG");
    expect(el("usbdrift-status").textContent).toBe("1 playlist differs between the two libraries.");
    expect(el("usbdrift-report").textContent).toContain("Plug this stick into rekordbox 7.3 before the gig.");
    expect(el("usbdrift-report").textContent).toContain("unverified");
    expect(el("usbdrift-report").textContent).toContain("CDJ-3000X");
    expect(el("usbdrift-report").textContent).toContain("OneLibrary");
    expect(el("usbdrift-report").textContent?.toLowerCase()).not.toContain("merge");
    expect(document.activeElement).toBe(el("usbdrift-report"));
    setLocale("es");
    repaintUsbDrift();
    expect(el("usbdrift-report").textContent).toContain("rekordbox 7.3");
    expect(el("usbdrift-status").textContent).toContain("lista");
  });
});
