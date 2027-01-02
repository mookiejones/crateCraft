/**
 * Stick cleanup stays off, lists files first, and does not delete until confirm.
 */

const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../lib/ui/shared-dialog", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/ui/shared-dialog")>();
  return { ...actual, openConfirm };
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { unmountStickCleanup, wireStickCleanup } from "../lib/gig/stick-cleanup";
import { t } from "../lib/i18n";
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
  openConfirm.mockReset();
  openConfirm.mockResolvedValue(true);
  wireStickCleanup();
});

afterEach(() => {
  unmountStickCleanup();
  vi.unstubAllGlobals();
});

describe("stick cleanup", () => {
  it("starts off and gives every new control a distinct tooltip", () => {
    expect(el("stick-cleanup-opt").checked).toBe(false);
    expect(el("stick-cleanup-delete").disabled).toBe(true);
    for (const id of [
      "stick-cleanup-opt",
      "stick-cleanup-list",
      "stick-cleanup-delete",
      "stick-cleanup-undo",
    ] as const) {
      const node = el(id);
      expect(node.dataset.tooltip?.trim().length, id).toBeGreaterThan(10);
      const label = node.getAttribute("aria-label")
        || node.closest("label")?.textContent
        || node.textContent
        || "";
      expect(node.dataset.tooltip, id).not.toBe(label.trim());
    }
    expect(t("tooltip.stickCleanupOpt")).not.toBe(t("stick.cleanupOpt"));
    expect(t("tooltip.stickCleanupList")).not.toBe(t("stick.cleanupList"));
    expect(t("tooltip.stickCleanupDelete")).not.toBe(t("stick.cleanupDelete"));
    expect(t("tooltip.stickCleanupUndo")).not.toBe(t("stick.cleanupUndo"));
  });

  it("lists clutter files and does not delete while cleanup is off", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      bodies.push(init?.body ? JSON.parse(String(init.body)) : null);
      return jsonResponse({
        preview: true,
        written: false,
        cleanup: false,
        count: 2,
        fingerprint: "abc",
        files: [{ rel: ".DS_Store" }, { rel: "Music/._song.mp3" }],
      });
    }));
    el("stick-drive").innerHTML = "<option value=\"/Volumes/GIG\">GIG</option>";
    el("stick-drive").value = "/Volumes/GIG";
    el("stick-cleanup-list").click();
    await vi.waitFor(() => expect(el("stick-cleanup-files").textContent).toContain(".DS_Store"));
    expect(el("stick-cleanup-files").textContent).toContain("Music/._song.mp3");
    expect(el("stick-cleanup-delete").disabled).toBe(true);
    expect(bodies).toEqual([{ action: "preview", drive: "/Volumes/GIG", cleanup: false }]);
    expect(bodies.some((body) => (body as { action?: string } | null)?.action === "apply")).toBe(false);
  });

  it("enables delete after listing, then clears the list after confirm", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const body = init?.body ? JSON.parse(String(init.body)) as { action?: string } : null;
      bodies.push(body);
      if (body?.action === "apply") {
        return jsonResponse({
          preview: false,
          written: true,
          cleanup: true,
          count: 1,
          fingerprint: "abc",
          snapshot_id: "snap-1",
          files: [{ rel: ".DS_Store" }],
        });
      }
      if (body?.action === "undo") {
        return jsonResponse({
          preview: false,
          written: true,
          cleanup: false,
          snapshot_id: "snap-1",
          files: [{ rel: ".DS_Store" }],
        });
      }
      return jsonResponse({
        preview: true,
        written: false,
        cleanup: false,
        count: 1,
        fingerprint: "abc",
        files: [{ rel: ".DS_Store" }],
      });
    }));
    el("stick-drive").innerHTML = "<option value=\"/Volumes/GIG\">GIG</option>";
    el("stick-drive").value = "/Volumes/GIG";
    el("stick-cleanup-list").click();
    await vi.waitFor(() => expect(el("stick-cleanup-files").textContent).toContain(".DS_Store"));
    expect(el("stick-cleanup-delete").disabled).toBe(true);
    el("stick-cleanup-opt").checked = true;
    el("stick-cleanup-opt").dispatchEvent(new Event("change"));
    expect(el("stick-cleanup-delete").disabled).toBe(false);
    el("stick-cleanup-delete").click();
    await vi.waitFor(() => expect(el("stick-cleanup-status").textContent).toBe(
      t("stick.cleanupDeleted", { count: 1 }),
    ));
    expect(el("stick-cleanup-files").textContent).not.toContain(".DS_Store");
    expect(el("stick-cleanup-delete").disabled).toBe(true);
    expect(el("stick-cleanup-undo").disabled).toBe(false);
    expect(bodies).toContainEqual({
      action: "apply",
      drive: "/Volumes/GIG",
      cleanup: true,
      confirm: true,
      fingerprint: "abc",
    });
    el("stick-cleanup-undo").click();
    await vi.waitFor(() => expect(el("stick-cleanup-status").textContent).toBe(t("stick.cleanupUndone")));
    el("stick-drive").dispatchEvent(new Event("change"));
    expect(el("stick-cleanup-status").textContent).toBe("");
    expect(el("stick-cleanup-files").textContent).toBe("");
  });
});
