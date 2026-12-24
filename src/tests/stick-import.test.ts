/**
 * Import stick lists crates, previews first, and stays off the stick.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { setLocale } from "../lib/i18n";
import {
  applyStickImport,
  loadStickImport,
  previewStickImport,
  repaintStickImport,
  unmountStickImport,
  wireStickImport,
} from "../lib/gig/stick-import";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../lib/ui/shared-dialog", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/ui/shared-dialog")>();
  return { ...actual, openConfirm };
});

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
  state.space = "Serato Library";
  openConfirm.mockReset();
  openConfirm.mockResolvedValue(true);
  wireStickImport();
});

afterEach(() => {
  unmountStickImport();
  vi.unstubAllGlobals();
});

describe("stick import", () => {
  it("gives every new control a tooltip distinct from its label", () => {
    for (const id of [
      "importstick-drive",
      "importstick-drives",
      "importstick-dest",
      "importstick-cues",
      "importstick-list",
      "importstick-preview",
      "importstick-apply",
      "importstick-undo",
    ] as const) {
      const node = el(id);
      expect(node.dataset.tooltip?.trim().length, id).toBeGreaterThan(10);
      const label = node.getAttribute("aria-label") || node.textContent || "";
      expect(node.dataset.tooltip, id).not.toBe(label);
    }
    expect(document.querySelector<HTMLElement>("[data-view='importstick']")?.dataset.tooltipKey).toBe(
      "tooltip.viewImportstick",
    );
  });

  it("offers connected sticks when the path is empty", async () => {
    const fetchMock = vi.fn((url: string) => {
      expect(String(url)).toBe("/api/stick-import");
      return Promise.resolve(jsonResponse({
        writes: false,
        drives: [{ path: "/Volumes/GIG", label: "GIG" }],
        dest_default: "/Music/From stick",
      }));
    });
    vi.stubGlobal("fetch", fetchMock);
    el("importstick-drive").value = "  ";
    el("importstick-list").click();
    await vi.waitFor(() => expect(el("importstick-status").textContent).toBe("Choose a stick to import."));
    await vi.waitFor(() => expect(el("importstick-drives").textContent).toContain("GIG"));
    expect(fetchMock).toHaveBeenCalled();
  });

  it("lists crates and previews without writing", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
      if (String(url).startsWith("/api/stick-import") && init?.method === "POST") {
        bodies.push(JSON.parse(String(init.body)));
        return Promise.resolve(jsonResponse({
          preview: true,
          written: false,
          kind: "serato",
          dest: "/Music/From stick",
          copy_count: 1,
          matched_count: 0,
          crates: [{ name: "Friday", tracks: [{ file: "fresh.mp3" }] }],
          fingerprint: "abc",
        }));
      }
      return Promise.resolve(jsonResponse({
        writes: false,
        status: "ready",
        kind: "serato",
        crate_count: 1,
        track_count: 1,
        dest_default: "/Music/From stick",
        crates: [{ name: "Friday", tracks: [{ file: "fresh.mp3" }] }],
      }));
    }));
    el("importstick-panel").hidden = false;
    el("importstick-drive").value = "/Volumes/GIG";
    await loadStickImport();
    expect(el("importstick-report").textContent).toContain("Friday");
    el("importstick-dest").value = "/Music/From stick";
    await previewStickImport();
    expect(bodies[0]).toMatchObject({ action: "preview", confirm: false });
    expect(el("importstick-status").textContent).toContain("1");
    setLocale("es");
    repaintStickImport();
    expect(el("importstick-report").textContent).toContain("Friday");
  });

  it("does not import until preview and confirm", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    el("importstick-drive").value = "/Volumes/GIG";
    el("importstick-dest").value = "/Music/From stick";
    await applyStickImport();
    expect(el("importstick-status").textContent).toBe("Preview the import before copying. Nothing was written.");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(openConfirm).not.toHaveBeenCalled();
  });

  it("shows recreated crate counts after apply", async () => {
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
      if (String(url).startsWith("/api/stick-import") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { action?: string };
        if (body.action === "preview") {
          return Promise.resolve(jsonResponse({
            preview: true,
            written: false,
            kind: "serato",
            dest: "/Music/From stick",
            copy_count: 1,
            matched_count: 1,
            import_cues: true,
            crates: [{ name: "Friday", tracks: [{ file: "fresh.mp3" }] }],
            copy: [{ dest_path: "/Music/From stick/Music/fresh.mp3" }],
            matched: [{ file: "same-a.mp3", match: "fingerprint" }],
            cue_fills: [{ library_path: "/Music/same-a.mp3" }],
            fingerprint: "abc",
          }));
        }
        return Promise.resolve(jsonResponse({
          preview: false,
          written: true,
          kind: "serato",
          dest: "/Music/From stick",
          copy_count: 1,
          matched_count: 1,
          crates: [{ id: 9, name: "Friday", added: 2 }],
          snapshot_id: "snap-1",
        }));
      }
      return Promise.resolve(jsonResponse({ writes: false, drives: [] }));
    }));
    el("importstick-drive").value = "/Volumes/GIG";
    el("importstick-dest").value = "/Music/From stick";
    el("importstick-cues").checked = true;
    await previewStickImport();
    expect(el("importstick-report").textContent).toContain("fingerprint");
    expect(el("importstick-report").textContent).toContain("/Music/same-a.mp3");
    await applyStickImport();
    expect(openConfirm).toHaveBeenCalled();
    const confirm = openConfirm.mock.calls[0]?.[0] as { message?: string };
    expect(confirm.message).toContain("1");
    expect(el("importstick-report").textContent).toContain("Friday: 2 tracks");
  });
});
