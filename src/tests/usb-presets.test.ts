/**
 * USB stick presets preview first. Clear stays off until confirm.
 * Apply stays off while Serato is open. Save stays on.
 */

const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../lib/ui/shared-dialog", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/ui/shared-dialog")>();
  return { ...actual, openConfirm };
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { bridge } from "../lib/bridge";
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
  openConfirm.mockReset();
  openConfirm.mockResolvedValue(true);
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
      "usb-preset-never-export-skip",
      "usb-preset-save",
      "usb-preset-delete",
      "usb-preset-preview",
      "usb-preset-apply",
      "usb-preset-undo",
      "usb-preset-resume",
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
    expect(t("usbPreset.note.settings_kept").length).toBeGreaterThan(10);
    expect(t("usbPreset.note.sync_removed")).toContain("exportSyncCore.db");
    expect(t("usbPreset.note.sync_unverified").toLowerCase()).toContain("unverified");
    expect(t("usbPreset.identity", { updated: 1, added: 2 })).toContain("1");
    expect(t("usbPreset.note.format_exfat").toLowerCase()).toContain("exfat");
    expect(t("usbPreset.note.format_fat32_guid")).toContain("GUID");
    expect(t("tooltip.usbPresetResume").length).toBeGreaterThan(10);
  });

  it("shows kept and skipped tracks and finishes a cut-off write", async () => {
    const bodies: Record<string, unknown>[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/usb-presets") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        bodies.push(body);
        if (body.action === "preview") {
          return jsonResponse({
            preview: true,
            written: false,
            fingerprint: "f",
            existing_playlists: [],
            writes: [],
            notes: ["format_exfat"],
            kept_tracks: [{ rel: "Music/same-a.mp3", title: "Alpha", reason: "hash" }],
            skipped_tracks: [{ title: "Gone", reason: "missing" }],
            updated_count: 0,
            added_count: 1,
          });
        }
        return jsonResponse({ preview: false, written: true, snapshot_id: "snap-2", notes: [] });
      }
      return jsonResponse({
        ...listing,
        unfinished: [{ stick: "/Volumes/GIG", snapshot_id: "snap-cut", preset_id: "abc" }],
      });
    }));
    await loadUsbPresets();
    el("usb-preset-select").value = "abc";
    el("usb-preset-stick").value = "/Volumes/GIG";
    el("usb-preset-preview").click();
    await vi.waitFor(() =>
      expect(el("usb-preset-report").textContent).toContain(t("usbPreset.keptTrack", { title: "Alpha" })),
    );
    expect(el("usb-preset-report").textContent).toContain(t("usbPreset.skippedTrack", { title: "Gone" }));
    expect(el("usb-preset-report").textContent).toContain(t("usbPreset.note.format_exfat"));
    el("usb-preset-resume").click();
    await vi.waitFor(() => expect(bodies.some((body) => body.action === "resume")).toBe(true));
    expect(openConfirm).toHaveBeenCalled();
    expect(bodies.find((body) => body.action === "resume")).toMatchObject({
      action: "resume",
      confirm: true,
      stick: "/Volumes/GIG",
      snapshot_id: "snap-cut",
    });
  });

  it("undoes an unfinished write after reload and refuses resume on another stick", async () => {
    const bodies: Record<string, unknown>[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/usb-presets") && init?.method === "POST") {
        bodies.push(JSON.parse(String(init.body)) as Record<string, unknown>);
        return jsonResponse({ preview: false, written: true, snapshot_id: "snap-cut" });
      }
      return jsonResponse({
        ...listing,
        connected: [
          { key: "/Volumes/GIG", name: "GIG", root: "/Volumes/GIG", role: "gig" },
          { key: "/Volumes/SPARE", name: "SPARE", root: "/Volumes/SPARE", role: "gig" },
        ],
        unfinished: [{ stick: "/Volumes/GIG", snapshot_id: "snap-cut", preset_id: "abc" }],
      });
    }));
    await loadUsbPresets();
    el("usb-preset-stick").value = "/Volumes/GIG";
    el("usb-preset-undo").click();
    await vi.waitFor(() => expect(bodies.some((body) => body.action === "undo")).toBe(true));
    expect(bodies.find((body) => body.action === "undo")).toMatchObject({
      action: "undo",
      confirm: true,
      stick: "/Volumes/GIG",
      snapshot_id: "snap-cut",
    });
    bodies.length = 0;
    el("usb-preset-stick").value = "/Volumes/SPARE";
    el("usb-preset-resume").click();
    await vi.waitFor(() => expect(el("usb-preset-status").textContent).toBe(t("usbPreset.resumeNone")));
    expect(bodies.some((body) => body.action === "resume")).toBe(false);
  });

  it("shows updated vs added counts on the preview", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/usb-presets") && init?.method === "POST") {
        return jsonResponse({
          preview: true,
          written: false,
          fingerprint: "f",
          existing_playlists: [],
          writes: [{ kind: "crate", rel: "_Serato_/Subcrates/Openers.crate" }],
          notes: [],
          updated_count: 1,
          added_count: 0,
        });
      }
      return jsonResponse(listing);
    }));
    await loadUsbPresets();
    el("usb-preset-select").value = "abc";
    el("usb-preset-stick").value = "/Volumes/GIG";
    el("usb-preset-preview").click();
    await vi.waitFor(() =>
      expect(el("usb-preset-report").textContent).toContain(
        t("usbPreset.identity", { updated: 1, added: 0 }),
      ),
    );
  });

  it("re-previews after a confirmed clear and does not lock on a plan 409", async () => {
    const bodies: Record<string, unknown>[] = [];
    const lock = vi.fn();
    bridge.lockDown = lock;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/usb-presets") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        bodies.push(body);
        if (body.action === "preview" && body.confirm_clear === true) {
          return jsonResponse({
            preview: true,
            written: false,
            fingerprint: "clear-plan",
            existing_playlists: [{ name: "Friday", rel: "_Serato_/Subcrates/Friday.crate" }],
            writes: [],
            notes: ["settings_kept"],
          });
        }
        if (body.action === "preview") {
          return jsonResponse({
            preview: true,
            written: false,
            fingerprint: "keep-plan",
            existing_playlists: [{ name: "Friday", rel: "_Serato_/Subcrates/Friday.crate" }],
            writes: [],
            notes: ["settings_kept"],
          });
        }
        return jsonResponse({ preview: false, written: true, snapshot_id: "snap", notes: ["settings_kept"] });
      }
      return jsonResponse(listing);
    }));
    await loadUsbPresets();
    el("usb-preset-select").value = "abc";
    el("usb-preset-stick").value = "/Volumes/GIG";
    el("usb-preset-clear").checked = true;
    el("usb-preset-apply").click();
    await vi.waitFor(() => expect(bodies.some((body) => body.action === "apply")).toBe(true));
    expect(bodies[0]).toMatchObject({ action: "preview", clear_playlists: false, confirm_clear: false });
    expect(bodies[1]).toMatchObject({ action: "preview", clear_playlists: true, confirm_clear: true });
    expect(bodies[2]).toMatchObject({
      action: "apply",
      confirm: true,
      fingerprint: "clear-plan",
      clear_playlists: true,
      confirm_clear: true,
    });
    expect(lock).not.toHaveBeenCalled();
    expect(el("usb-preset-report").textContent).toContain(t("usbPreset.note.settings_kept"));
  });
});
