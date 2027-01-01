/**
 * Rebuild stick preview first. Apply stays off while Serato is open.
 * Missing local tracks are named on the preview.
 */

const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../lib/ui/shared-dialog", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/ui/shared-dialog")>();
  return { ...actual, openConfirm };
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { loadStickLayout, unmountStickLayout, wireStickLayout } from "../lib/gig/stick-layout";
import { t } from "../lib/i18n";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

const listing = {
  layouts: [{ id: "lay1", preset_name: "Black tie", track_count: 2, filesystem: "exfat", stick: "GIG" }],
  connected: [
    { key: "/Volumes/BLANK", name: "BLANK", root: "/Volumes/BLANK", role: "gig" },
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
  openConfirm.mockReset();
  openConfirm.mockResolvedValue(true);
  wireStickLayout();
});

afterEach(() => {
  unmountStickLayout();
  vi.unstubAllGlobals();
});

describe("rebuild stick", () => {
  it("stamps a tooltip on every new control, distinct from the name", () => {
    const ids = [
      "stick-layout-select",
      "stick-layout-stick",
      "stick-layout-preview",
      "stick-layout-apply",
      "stick-layout-undo",
    ] as const;
    for (const id of ids) {
      const node = el(id);
      expect(node.dataset.tooltip?.trim().length, id).toBeGreaterThan(10);
      const name = node.getAttribute("aria-label") || node.textContent || "";
      expect(node.dataset.tooltip, id).not.toBe(name);
    }
  });

  it("hides archive drives and lists the saved layout", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(listing)));
    await loadStickLayout();
    const stick = el("stick-layout-stick");
    expect([...stick.options].map((option) => option.value)).toEqual(["/Volumes/BLANK"]);
    expect(el("stick-layout-select").textContent).toContain("Black tie");
  });

  it("preview names missing local tracks and writes nothing", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/stick-layout") && init?.method === "POST") {
        bodies.push(JSON.parse(String(init.body)));
        return jsonResponse({
          preview: true,
          written: false,
          fingerprint: "f",
          writes: [{ kind: "music", rel: "Music/same-a.mp3" }],
          missing: [{ title: "Night bus", crate: "Openers" }],
          missing_count: 1,
          notes: [],
          filesystem: "exfat",
          saved_filesystem: "exfat",
        });
      }
      return jsonResponse(listing);
    }));
    await loadStickLayout();
    el("stick-layout-select").value = "lay1";
    el("stick-layout-stick").value = "/Volumes/BLANK";
    el("stick-layout-preview").click();
    await vi.waitFor(() => expect(bodies.length).toBe(1));
    expect(bodies[0]).toMatchObject({ action: "preview", id: "lay1", stick: "/Volumes/BLANK" });
    await vi.waitFor(() =>
      expect(el("stick-layout-report").textContent).toContain(
        t("stickLayout.missing", { title: "Night bus", crate: "Openers" }),
      ),
    );
  });

  it("disables rebuild while writes are locked", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(listing)));
    state.writable = false;
    await loadStickLayout();
    expect(el("stick-layout-apply").disabled).toBe(true);
    expect(el("stick-layout-preview").disabled).toBe(false);
  });

  it("uses translated strings", () => {
    expect(t("stickLayout.heading")).toBe("Rebuild stick");
    expect(t("tooltip.stickLayoutPreview").length).toBeGreaterThan(10);
    expect(t("tooltip.stickLayoutPreview")).not.toBe(t("stickLayout.preview"));
    expect(t("stickLayout.missing", { title: "A", crate: "B" })).toContain("A");
    expect(t("stickLayout.written", { count: 2 })).toContain("2");
    expect(t("stickLayout.written", { count: 2 })).not.toBe(t("stickLayout.writes", { count: 2 }));
  });

  it("uses past tense after a rebuild writes", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/stick-layout") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { action?: string };
        if (body.action === "apply") {
          return jsonResponse({
            preview: false,
            written: true,
            fingerprint: "f",
            writes: [{ kind: "music", rel: "Music/same-a.mp3" }],
            missing: [],
            notes: [],
            snapshot_id: "snap",
            filesystem: "exfat",
            saved_filesystem: "exfat",
          });
        }
        return jsonResponse({
          preview: true,
          written: false,
          fingerprint: "f",
          writes: [{ kind: "music", rel: "Music/same-a.mp3" }],
          missing: [],
          notes: [],
          filesystem: "exfat",
          saved_filesystem: "exfat",
        });
      }
      return jsonResponse(listing);
    }));
    await loadStickLayout();
    el("stick-layout-select").value = "lay1";
    el("stick-layout-stick").value = "/Volumes/BLANK";
    el("stick-layout-apply").click();
    await vi.waitFor(() =>
      expect(el("stick-layout-report").textContent).toContain(
        t("stickLayout.written", { count: 1 }),
      ),
    );
    expect(el("stick-layout-report").textContent).not.toContain(
      t("stickLayout.writes", { count: 1 }),
    );
  });
});
