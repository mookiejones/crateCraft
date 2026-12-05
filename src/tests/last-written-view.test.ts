/**
 * Re-sync lines that keep the DJ's Serato edits (#529).
 *
 * Sync folder names tracks kept out and left alone. Tag spellings names the
 * rows a saved-mapping refresh leaves as the DJ changed them, and each
 * conflict. An older server sends neither, so nothing is added.
 */

import { describe, expect, it } from "vitest";
import type { TagClusterPlan } from "../lib/api-types";
import { folderSyncKeptLines, folderSyncPreviewText } from "../lib/crates/folder-sync-view";
import { mappingHeldLines } from "../lib/health/tags-view";
import { t } from "../lib/i18n";

describe("folder sync kept lines", () => {
  it("names tracks removed and added in Serato", () => {
    const reply = { added: 1, removed: 0, created: 0, skipped_count: 0, kept_out: 2, left_alone: 1 };
    expect(folderSyncKeptLines(reply)).toEqual([
      t("folderSync.keptOut", { count: 2 }),
      t("folderSync.leftAlone", { count: 1 }),
    ]);
    const text = folderSyncPreviewText(reply);
    expect(text).toContain(t("folderSync.summary", { added: 1, removed: 0, skipped: 0 }));
    expect(text).toContain(t("folderSync.keptOut", { count: 2 }));
  });

  it("says in sync and still names a kept-out track", () => {
    const text = folderSyncPreviewText({ added: 0, removed: 0, created: 0, skipped_count: 0, kept_out: 1 });
    expect(text.startsWith(t("folderSync.summaryNone", { skipped: 0 }))).toBe(true);
    expect(text).toContain(t("folderSync.keptOut", { count: 1 }));
  });

  it("adds nothing for an older server", () => {
    expect(folderSyncKeptLines({ added: 1 })).toEqual([]);
  });
});

describe("mappingHeldLines", () => {
  const plan = (held?: NonNullable<TagClusterPlan["held"]>): TagClusterPlan => ({
    field: "mappings",
    value: "mappings",
    key: "mappings",
    changes: [],
    written: false,
    ...(held ? { held } : {}),
  });

  it("counts Serato-only changes and names each conflict", () => {
    const lines = mappingHeldLines(plan([
      { id: 4, field: "genre", from: "Hip-Hop", to: "Hip Hop", last_written: "Hip Hop", reason: "theirs" },
      { id: 5, field: "genre", from: "hiphop", to: "HipHop", last_written: "Hip Hop", reason: "conflict" },
    ]));
    expect(lines[0]).toBe(t("tags.heldTheirs", { count: 1 }));
    expect(lines[1]).toContain("hiphop");
    expect(lines[1]).toContain("HipHop");
    expect(lines[1]).toContain("Hip Hop");
    expect(lines).toHaveLength(2);
  });

  it("is empty with nothing held or an older server", () => {
    expect(mappingHeldLines(plan([]))).toEqual([]);
    expect(mappingHeldLines(plan())).toEqual([]);
  });
});
