/**
 * Rekordbox export dialog: carry-over table, OneLibrary players, and
 * playlists that exist in only one library.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { t } from "../lib/i18n";
import { wireDialogs } from "../lib/ui/dialogs";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { state } from "../lib/state";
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
  state.space = "Serato Library";
  state.activeCrate = "all";
  state.seratoRunning = false;
  wireDialogs();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("rekordbox carry-over", () => {
  it("gives the new export controls tooltips that differ from their labels", () => {
    for (const id of ["rekordbox-drift-drive", "rekordbox-drift-run"] as const) {
      const node = el(id);
      expect(node.dataset.tooltip?.trim().length, id).toBeGreaterThan(10);
      const label = node.getAttribute("aria-label") || node.textContent || "";
      expect(node.dataset.tooltip, id).not.toBe(label);
    }
  });

  it("paints the carry-over table and the OneLibrary convert step", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("report=1")) {
        return jsonResponse({
          xml: "<?xml version=\"1.0\"?><DJ_PLAYLISTS/>",
          report: [],
          record_token: "tok",
          carry_over: [
            { id: "hot_cues", carries: "yes" },
            { id: "flips", carries: "no" },
            { id: "usb", carries: "no" },
          ],
          onelibrary: {
            players: ["CDJ-3000X", "XDJ-AZ", "OPUS-QUAD"],
            verified: false,
            convert: true,
            writes_onelibrary: false,
          },
        });
      }
      return jsonResponse({ ok: true });
    }));
    el("export-rekordbox").click();
    await vi.waitFor(() => expect(el("rekordbox-dialog").open).toBe(true));
    expect(el("rekordbox-carry").textContent).toContain(t("rekordbox.carry.hotCues"));
    expect(el("rekordbox-carry").textContent).toContain(t("rekordbox.carry.yes"));
    expect(el("rekordbox-carry").textContent).toContain(t("rekordbox.carry.flips"));
    expect(el("rekordbox-carry").textContent).toContain(t("rekordbox.carry.no"));
    expect(el("rekordbox-onelibrary").textContent).toContain("CDJ-3000X");
    expect(el("rekordbox-onelibrary").textContent).toContain(t("rekordbox.convertStep"));
    expect(el("rekordbox-onelibrary").textContent).toContain(t("rekordbox.playersUnverified"));
  });

  it("flags a playlist that exists in only one library", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/usb-playlist-drift")) {
        return jsonResponse({
          writes: false,
          in_sync: false,
          findings: [{ kind: "only_device", name: "Saturday" }],
        });
      }
      return jsonResponse({
        xml: "<?xml version=\"1.0\"?><DJ_PLAYLISTS/>",
        report: [],
        record_token: "tok",
      });
    }));
    el("export-rekordbox").click();
    await vi.waitFor(() => expect(el("rekordbox-dialog").open).toBe(true));
    el("rekordbox-drift-drive").value = "/Volumes/GIG";
    el("rekordbox-drift-run").click();
    await vi.waitFor(() => expect(el("rekordbox-drift-report").textContent).toContain("Saturday"));
    expect(el("rekordbox-drift-report").textContent).toContain(t("usbdrift.onlyDevice"));
  });
});
