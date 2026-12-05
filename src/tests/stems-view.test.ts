/**
 * Stems lines for the Files dialog, the merge preview, and the gig report (#528).
 *
 * An older server sends no stems block, so every helper returns nothing.
 */

import { describe, expect, it } from "vitest";
import type { GigReport, MergePreview } from "../lib/api-types";
import { mergeStemsLines, orphanedStemsText, stemsLines } from "../lib/files/stems-view";
import { t } from "../lib/i18n";

describe("stemsLines", () => {
  it("says the stems move with a rename and the crate updates", () => {
    expect(stemsLines({ file_count: 2, crate_entries: 1 }, false)).toEqual([
      t("files.stemsMove", { count: 2 }),
      t("files.stemsCrate", { count: 1 }),
    ]);
  });

  it("says the stems go to the Trash with a delete", () => {
    const lines = stemsLines({ files: ["a.1.2.serato-stems"], crate_entries: 0 }, true);
    expect(lines).toEqual([t("files.stemsTrash", { count: 1 })]);
    expect(lines[0]).toContain("Trash");
  });

  it("is empty with no stems or an older server", () => {
    expect(stemsLines(undefined, false)).toEqual([]);
    expect(stemsLines({ file_count: 0, crate_entries: 0 }, true)).toEqual([]);
  });
});

describe("mergeStemsLines", () => {
  it("names the stems and the dropped crate entries", () => {
    const preview: MergePreview = { stems: { files: ["a.1.2.serato-stems", "a.2.0.serato-stems"], crate_entries: 1 } };
    expect(mergeStemsLines(preview)).toEqual([
      t("merge.stemsTrash", { count: 2 }),
      t("merge.stemsCrate", { count: 1 }),
    ]);
  });

  it("reads trashed names from a finished merge", () => {
    expect(mergeStemsLines({ stems: { trashed: ["a.1.2.serato-stems"] } })).toEqual([
      t("merge.stemsTrash", { count: 1 }),
    ]);
    expect(mergeStemsLines({})).toEqual([]);
  });
});

describe("orphanedStemsText", () => {
  it("lists file names, not folders, and counts the rest", () => {
    const report = {
      orphaned_stems: [
        { kind: "sidecar", path: "/m/a.1.2.serato-stems" },
        { kind: "crate", path: "C:\\Music\\b.mp3" },
        { kind: "sidecar", path: "/m/c.1.2.serato-stems" },
        { kind: "sidecar", path: "/m/d.1.2.serato-stems" },
      ],
    } as GigReport;
    const text = orphanedStemsText(report);
    expect(text).toContain("a.1.2.serato-stems, b.mp3, c.1.2.serato-stems");
    expect(text).not.toContain("/m/");
    expect(text).not.toContain("C:\\");
    expect(text).toContain(t("files.andMore", { count: 1 }));
    expect(text.startsWith("4 ")).toBe(true);
  });

  it("is empty when nothing is orphaned", () => {
    expect(orphanedStemsText({} as GigReport)).toBe("");
    expect(orphanedStemsText({ orphaned_stems: [] } as unknown as GigReport)).toBe("");
  });
});
