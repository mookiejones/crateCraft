/**
 * Roll back Serato paints the Flexible-only warning and snapshots only
 * after confirm. The archive link stays hidden until that snapshot.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SeratoRollbackReport } from "../lib/api-types";
import { el } from "../lib/dom";
import { loadRollback, unmountRollback, wireRollback } from "../lib/gig/rollback";
import { openConfirm } from "../lib/ui/shared-dialog";
import { t } from "../lib/i18n";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { installPage } from "./test-page";

vi.mock("../lib/ui/shared-dialog", async () => {
  const actual = await vi.importActual<typeof import("../lib/ui/shared-dialog")>(
    "../lib/ui/shared-dialog",
  );
  return { ...actual, openConfirm: vi.fn() };
});

const preview: SeratoRollbackReport = {
  preview: true,
  written: false,
  uninstalls: false,
  downgrade_safe: false,
  flexible_only_safe: false,
  lucid_parsed: false,
  serato_running: false,
  snapshot_allowed: true,
  archive_url: "https://serato.com/dj/pro/downloads/archive",
  flexible_only: [{ id: 41, title: "Bare", artist: "DJ" }],
  flexible_only_count: 1,
  snapshot_id: null,
  complete: false,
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
  wireRollback();
  vi.mocked(openConfirm).mockReset();
});

afterEach(() => {
  unmountRollback();
  vi.unstubAllGlobals();
});

describe("roll back Serato", () => {
  it("warns about Flexible-only grids and hides the archive until a snapshot", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(preview)));
    await loadRollback();
    expect(el("rollback-report").textContent).toContain(t("rollback.flexibleWarn"));
    expect(el("rollback-report").textContent).toContain("Bare");
    expect(el("rollback-report").textContent).toContain(t("rollback.neverUninstall"));
    expect(el("rollback-archive").hidden).toBe(true);
    expect(el("rollback-snapshot").disabled).toBe(false);
  });

  it("keeps Snapshot off while Serato is running", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ ...preview, serato_running: true, snapshot_allowed: false })));
    await loadRollback();
    expect(el("rollback-snapshot").disabled).toBe(true);
    expect(el("rollback-status").textContent).toBe(t("rollback.quitFirst"));
    expect(el("rollback-archive").hidden).toBe(true);
  });

  it("gives every new control a tooltip distinct from its label", () => {
    const controls = [
      ["rollback-refresh", "rollback.refresh", "tooltip.rollbackRefresh"],
      ["rollback-snapshot", "rollback.snapshot", "tooltip.rollbackSnapshot"],
      ["rollback-archive", "rollback.archive", "tooltip.rollbackArchive"],
    ] as const;
    for (const [id, label, tip] of controls) {
      const node = document.getElementById(id);
      expect(node?.dataset.tooltipKey, id).toBe(tip);
      expect(node?.getAttribute("data-tooltip"), id).toBe(t(tip));
      expect(node?.getAttribute("data-tooltip"), id).not.toBe(t(label));
      expect(node?.getAttribute("aria-label") || node?.textContent, id).not.toBe(node?.getAttribute("data-tooltip"));
    }
    const tab = document.querySelector("[data-view='rollback']");
    expect(tab instanceof HTMLElement ? tab.dataset.tooltipKey : "").toBe("tooltip.viewRollback");
    expect(t("tooltip.viewRollback")).not.toBe(t("view.rollback"));
  });

  it("names one Flexible-only track in the singular", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(preview)));
    await loadRollback();
    expect(el("rollback-report").textContent).toContain(t("rollback.flexibleCount", { count: 1 }));
    expect(t("rollback.flexibleCount", { count: 1 })).toContain("1 track has");
    expect(t("rollback.flexibleCount", { count: 1 })).not.toContain("1 tracks");
  });

  it("confirms the snapshot, shows the archive link, and keeps it after Refresh", async () => {
    const saved: SeratoRollbackReport = {
      ...preview,
      preview: false,
      written: true,
      complete: true,
      snapshot_id: "snap-1",
    };
    vi.mocked(openConfirm).mockResolvedValue(true);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST" && url.includes("/api/serato-rollback")) {
        return jsonResponse(saved);
      }
      return jsonResponse(preview);
    }));
    await loadRollback();
    expect(el("rollback-archive").hidden).toBe(true);
    el("rollback-snapshot").click();
    await vi.waitFor(() => {
      expect(openConfirm).toHaveBeenCalledWith({
        title: t("rollback.snapshot"),
        message: t("rollback.confirm"),
        confirmLabel: t("rollback.snapshot"),
      });
      expect(el("rollback-archive").hidden).toBe(false);
    });
    expect(el("rollback-status").textContent).toBe(t("rollback.saved"));
    el("rollback-refresh").click();
    await vi.waitFor(() => {
      expect(el("rollback-archive").hidden).toBe(false);
    });
    expect(el("rollback-status").textContent).toBe(t("rollback.saved"));
  });
});
