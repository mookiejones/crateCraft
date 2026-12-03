/**
 * Gig checklist paints saved results and only posts manual ticks.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { GigChecklistReport } from "../lib/api-types";
import { el } from "../lib/dom";
import { loadChecklist, unmountChecklist, wireChecklist } from "../lib/gig/checklist";
import { t } from "../lib/i18n";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

const open: GigChecklistReport = {
  writes: false,
  offline: true,
  ready: 0,
  total: 7,
  percent: 0,
  next: { id: "export", view: "stale" },
  phases: [
    {
      id: "week",
      items: [{ id: "backup", kind: "auto", status: "open", reason: "open", note: "", view: "portable" }],
    },
    {
      id: "day",
      items: [
        {
          id: "export",
          kind: "auto",
          status: "open",
          reason: "open",
          note: "",
          view: "stale",
          coverage: [
            { id: "export_pdb", state: "not_checked" },
            { id: "onelibrary", state: "not_checked" },
            { id: "serato", state: "not_checked" },
          ],
        },
        { id: "read_back", kind: "auto", status: "open", reason: "open", note: "", view: "stick" },
        { id: "second", kind: "auto", status: "open", reason: "open", note: "", view: "stale" },
        { id: "prep", kind: "auto", status: "open", reason: "open", note: "", view: "prep" },
      ],
    },
    {
      id: "tonight",
      items: [
        { id: "decks", kind: "manual", status: "open", reason: "open", note: "", view: "" },
        { id: "spare", kind: "manual", status: "done", reason: "done", note: "packed", view: "" },
      ],
    },
  ],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  installPage();
  applyStaticTooltips(document);
  wireChecklist(() => undefined);
});

afterEach(() => {
  unmountChecklist();
  vi.unstubAllGlobals();
});

describe("gig checklist", () => {
  it("leaves an unchecked export open and keeps automatic boxes from being ticked", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(open)));
    await loadChecklist();
    expect(el("checklist-export").checked).toBe(false);
    expect(el("checklist-export").getAttribute("aria-disabled")).toBe("true");
    expect(el("checklist-export-detail").textContent).toContain("was not checked");
    expect(el("checklist-export-detail").textContent).not.toContain("Pass");
    expect(el("checklist-spare").checked).toBe(true);
    expect(el("checklist-decks").getAttribute("aria-disabled")).toBe("false");
    el("checklist-export").click();
    expect(el("checklist-export").checked).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("posts a manual tick and does not post an automatic one", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { id?: string };
        expect(body.id).toBe("decks");
        const phases = open.phases ?? [];
        return jsonResponse({
          ...open,
          ready: 2,
          phases: [
            phases[0],
            phases[1],
            {
              id: "tonight",
              items: [
                { id: "decks", kind: "manual", status: "done", reason: "done", note: "", view: "" },
                { id: "spare", kind: "manual", status: "done", reason: "done", note: "packed", view: "" },
              ],
            },
          ],
        });
      }
      expect(String(url)).toContain("/api/gig-checklist");
      return jsonResponse(open);
    });
    vi.stubGlobal("fetch", fetchMock);
    await loadChecklist();
    el("checklist-decks").click();
    await vi.waitFor(() => expect(el("checklist-decks").checked).toBe(true));
    const posts = fetchMock.mock.calls.filter((call) => (call[1] as RequestInit | undefined)?.method === "POST");
    expect(posts).toHaveLength(1);
  });

  it("gives every new control a tooltip that is not its name", () => {
    const controls = [
      ["checklist-stick", "checklist.stickLabel", "tooltip.checklistStick"],
      ["checklist-second", "checklist.secondLabel", "tooltip.checklistSecond"],
      ["checklist-refresh", "checklist.refresh", "tooltip.checklistRefresh"],
      ["checklist-next", "checklist.nextIdle", "tooltip.checklistNext"],
      ["checklist-backup", "checklist.backupLabel", "tooltip.checklistBackup"],
      ["checklist-export", "checklist.exportLabel", "tooltip.checklistExport"],
      ["checklist-read-back", "checklist.readBackLabel", "tooltip.checklistReadBack"],
      ["checklist-match", "checklist.matchLabel", "tooltip.checklistSecondStep"],
      ["checklist-prep", "checklist.prepLabel", "tooltip.checklistPrep"],
      ["checklist-decks", "checklist.decksLabel", "tooltip.checklistDecks"],
      ["checklist-spare", "checklist.spareLabel", "tooltip.checklistSpare"],
      ["checklist-decks-note", "checklist.noteDecks", "tooltip.checklistNote"],
    ] as const;
    for (const [id, label, tip] of controls) {
      const node = document.getElementById(id);
      expect(node?.dataset.tooltipKey, id).toBe(tip);
      expect(node?.getAttribute("data-tooltip"), id).toBe(t(tip));
      expect(node?.getAttribute("data-tooltip"), id).not.toBe(t(label));
      expect(node?.getAttribute("aria-label") || node?.textContent, id).not.toBe(node?.getAttribute("data-tooltip"));
    }
    const tab = document.querySelector("[data-view='checklist']");
    expect(tab instanceof HTMLElement ? tab.dataset.tooltipKey : "").toBe("tooltip.viewChecklist");
  });
});
