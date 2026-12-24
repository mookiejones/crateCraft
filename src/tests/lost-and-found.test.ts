/**
 * Lost-and-found preview first. Opt-in starts off. An existing file
 * stays until confirm. Tooltips differ from the control names.
 */

const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../lib/ui/shared-dialog", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/ui/shared-dialog")>();
  return { ...actual, openConfirm };
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { loadLostAndFound, unmountLostAndFound, wireLostAndFound } from "../lib/gig/lost-and-found";
import { t } from "../lib/i18n";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

const listing = {
  connected: [
    { key: "/Volumes/GIG", name: "GIG", root: "/Volumes/GIG", role: "gig" },
    { key: "/Volumes/SHELF", name: "SHELF", root: "/Volumes/SHELF", role: "archive" },
  ],
  file_name: "LOST AND FOUND.txt",
  written: false,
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
  openConfirm.mockReset();
  openConfirm.mockResolvedValue(true);
  wireLostAndFound();
});

afterEach(() => {
  unmountLostAndFound();
  vi.unstubAllGlobals();
});

describe("lost and found", () => {
  it("stamps a tooltip on every new control, distinct from the name", () => {
    const ids = [
      "lost-found-opt-in",
      "lost-found-name",
      "lost-found-phone",
      "lost-found-other",
      "lost-found-stick",
      "lost-found-preview",
      "lost-found-apply",
      "lost-found-undo",
    ] as const;
    for (const id of ids) {
      const node = el(id);
      expect(node.dataset.tooltip?.trim().length, id).toBeGreaterThan(10);
      const name = node.getAttribute("aria-label") || node.textContent || "";
      expect(node.dataset.tooltip, id).not.toBe(name);
    }
  });

  it("hides archive drives and leaves opt-in unchecked", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(listing)));
    await loadLostAndFound();
    const stick = el("lost-found-stick");
    expect([...stick.options].map((option) => option.value)).toEqual(["/Volumes/GIG"]);
    expect(el("lost-found-opt-in").checked).toBe(false);
  });

  it("preview posts opt_in false by default", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/lost-and-found") && init?.method === "POST") {
        bodies.push(JSON.parse(String(init.body)));
        return jsonResponse({ preview: true, written: false, fingerprint: "f", exists: false, would_write: false, text: "" });
      }
      return jsonResponse(listing);
    }));
    await loadLostAndFound();
    el("lost-found-stick").value = "/Volumes/GIG";
    el("lost-found-preview").click();
    await vi.waitFor(() => expect(bodies.length).toBe(1));
    expect(bodies[0]).toMatchObject({ action: "preview", opt_in: false });
  });

  it("opt-out apply writes nothing", async () => {
    const posts: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/lost-and-found") && init?.method === "POST") {
        posts.push(JSON.parse(String(init.body)));
        return jsonResponse({ preview: true, written: false });
      }
      return jsonResponse(listing);
    }));
    await loadLostAndFound();
    el("lost-found-stick").value = "/Volumes/GIG";
    el("lost-found-apply").click();
    await vi.waitFor(() => expect(el("lost-found-status").textContent).toBe(t("lostFound.optOut")));
    expect(posts).toEqual([]);
    expect(openConfirm).not.toHaveBeenCalled();
  });

  it("preview with opt-in and blank contact asks for contact", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/lost-and-found") && init?.method === "POST") {
        return jsonResponse({
          preview: true,
          written: false,
          opt_in: true,
          fingerprint: "blank",
          exists: false,
          would_write: false,
          text: "",
        });
      }
      return jsonResponse(listing);
    }));
    await loadLostAndFound();
    el("lost-found-stick").value = "/Volumes/GIG";
    el("lost-found-opt-in").checked = true;
    el("lost-found-preview").click();
    await vi.waitFor(() => expect(el("lost-found-report").textContent).toContain(t("lostFound.needContact")));
    expect(el("lost-found-report").textContent).not.toContain("If found, please contact:");
    expect(el("lost-found-report").textContent).not.toContain(t("lostFound.optOut"));
  });

  it("keeps the confirmed fingerprint after overwrite", async () => {
    const bodies: Record<string, unknown>[] = [];
    openConfirm.mockResolvedValue(true);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/lost-and-found") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        bodies.push(body);
        if (body.action === "apply") {
          return jsonResponse({
            preview: false,
            written: true,
            fingerprint: "confirmed",
            exists: true,
            would_write: true,
            snapshot_id: "snap",
          });
        }
        return jsonResponse({
          preview: true,
          written: false,
          fingerprint: "confirmed",
          exists: true,
          would_write: true,
          text: "If found, please contact:\nName: Alex\n",
          file_name: "LOST AND FOUND.txt",
        });
      }
      return jsonResponse(listing);
    }));
    await loadLostAndFound();
    el("lost-found-stick").value = "/Volumes/GIG";
    el("lost-found-opt-in").checked = true;
    el("lost-found-name").value = "Alex";
    el("lost-found-apply").click();
    await vi.waitFor(() => expect(bodies.some((body) => body.action === "apply")).toBe(true));
    const apply = bodies.find((body) => body.action === "apply");
    expect(apply?.fingerprint).toBe("confirmed");
    expect(bodies.filter((body) => body.action === "preview")).toHaveLength(1);
  });

  it("asks before replacing an existing file", async () => {
    const bodies: Record<string, unknown>[] = [];
    openConfirm.mockResolvedValueOnce(true).mockResolvedValueOnce(false);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (String(input).startsWith("/api/lost-and-found") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        bodies.push(body);
        return jsonResponse({
          preview: body.action === "preview",
          written: false,
          fingerprint: "plan",
          exists: true,
          would_write: true,
          text: "If found, please contact:\nName: Alex\n",
          file_name: "LOST AND FOUND.txt",
        });
      }
      return jsonResponse(listing);
    }));
    await loadLostAndFound();
    el("lost-found-stick").value = "/Volumes/GIG";
    el("lost-found-opt-in").checked = true;
    el("lost-found-name").value = "Alex";
    el("lost-found-apply").click();
    await vi.waitFor(() => expect(el("lost-found-status").textContent).toBe(t("lostFound.kept")));
    expect(bodies.every((body) => body.action === "preview")).toBe(true);
    expect(openConfirm).toHaveBeenCalledTimes(2);
  });

  it("uses translated strings", () => {
    expect(t("lostFound.heading")).toBe("Lost and found");
    expect(t("tooltip.lostFoundOptIn").length).toBeGreaterThan(10);
    expect(t("tooltip.lostFoundApply")).not.toBe(t("lostFound.apply"));
  });
});
