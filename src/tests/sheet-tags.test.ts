import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SheetPreview } from "../lib/health/sheet-tags";
import {
  applySheetTags,
  importSheetFile,
  sheetExportHref,
  unmountSheetTags,
  wireSheetTags,
} from "../lib/health/sheet-tags";
import { bridge } from "../lib/bridge";
import { setLocale } from "../lib/i18n";
import { state } from "../lib/state";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { drainReactScheduler, installPage } from "./test-page";

const postJSON = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, postJSON };
});

const diff: SheetPreview = {
  changes: [
    { track_id: 1, column: "genre", before: "House", after: "House; Techno", stale: false },
    { track_id: 2, column: "comment", before: "", after: "opener", stale: true },
  ],
  stale: [2],
  written: false,
};

describe("spreadsheet tags", () => {
  beforeEach(() => {
    installPage();
    setLocale("en");
    state.space = "Serato Library";
    state.activeCrate = "all";
    state.writable = true;
    state.crates = [];
    postJSON.mockReset();
    bridge.reloadLibrary = vi.fn(() => Promise.resolve());
    bridge.lockDown = vi.fn();
    wireSheetTags();
    document.getElementById("sheet-panel")!.hidden = false;
  });

  afterEach(async () => {
    unmountSheetTags();
    await drainReactScheduler();
    vi.unstubAllGlobals();
    setLocale("en");
  });

  it("exports the open space as CSV or XLSX", () => {
    expect(sheetExportHref("csv")).toBe("/api/sheet-tags.csv?space=Serato%20Library&crate=all");
    state.activeCrate = 12;
    expect(sheetExportHref("xlsx")).toBe("/api/sheet-tags.xlsx?space=Serato%20Library&crate=12");
  });

  it("previews a sheet and applies only the accepted cell", async () => {
    postJSON.mockResolvedValueOnce(diff);
    await importSheetFile(new File(["path,track_id\n"], "tags.csv", { type: "text/csv" }));
    const boxes = [...document.querySelectorAll<HTMLInputElement>("#sheet-report input")];
    expect(boxes).toHaveLength(2);
    expect(boxes[0]?.disabled).toBe(false);
    expect(boxes[1]?.disabled).toBe(true);
    boxes[0]?.click();
    await drainReactScheduler();
    postJSON.mockResolvedValueOnce({ ...diff, written: 1, snapshot_id: "snap" });
    postJSON.mockResolvedValueOnce({ changes: [], stale: [], written: false });
    document.getElementById("sheet-apply")!.click();
    await drainReactScheduler();
    expect(postJSON).toHaveBeenLastCalledWith("/api/sheet-tags", expect.objectContaining({
      action: "preview",
    }));
    expect(postJSON).toHaveBeenNthCalledWith(2, "/api/sheet-tags", expect.objectContaining({
      action: "apply",
      accept: [{ track_id: 1, column: "genre" }],
    }));
  });

  it("gives every spreadsheet control a tooltip", () => {
    applyStaticTooltips(document);
    expect(document.querySelector<HTMLElement>('[data-view="sheet"]')!.dataset.tooltipKey).toBe("tooltip.viewSheet");
    expect(document.getElementById("sheet-csv")!.dataset.tooltipKey).toBe("tooltip.sheetCsv");
    expect(document.getElementById("sheet-xlsx")!.dataset.tooltipKey).toBe("tooltip.sheetXlsx");
    expect(document.getElementById("sheet-file")!.dataset.tooltipKey).toBe("tooltip.sheetFile");
    expect(document.getElementById("sheet-apply")!.dataset.tooltipKey).toBe("tooltip.sheetApply");
    const unlabeled = [...document.querySelectorAll<HTMLButtonElement>("#sheet-panel button")].filter(
      (button) => !button.dataset.tooltipKey,
    );
    expect(unlabeled).toEqual([]);
  });
});
