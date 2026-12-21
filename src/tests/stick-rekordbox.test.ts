import { afterEach, describe, expect, it } from "vitest";
import {
  stickRekordboxHasPremerge,
  stickRekordboxStatusText,
} from "../lib/gig/stick-rekordbox-view";
import { stickRekordboxSource } from "../lib/gig/stick-rekordbox";
import { setLocale, t } from "../lib/i18n";

describe("stick-rekordbox-view", () => {
  afterEach(() => {
    setLocale("en");
  });

  it("keeps snapshot as the default restore source", () => {
    expect(stickRekordboxSource("")).toBe("snapshot");
    expect(stickRekordboxSource("premerge")).toBe("premerge");
    expect(stickRekordboxHasPremerge({ premerge_available: true })).toBe(true);
    expect(stickRekordboxHasPremerge({ premerge_available: false })).toBe(false);
  });

  it("names empty, saved, restored, preview, and undone status", () => {
    expect(stickRekordboxStatusText(null)).toBe(t("stickRekordbox.never"));
    expect(stickRekordboxStatusText({ snapshot_id: "abc" })).toBe(t("stickRekordbox.ready"));
    expect(
      stickRekordboxStatusText({
        written: true,
        verified: true,
        snapshot_id: "abc",
        copied: [{ name: "export.pdb" }],
      }),
    ).toBe(t("stickRekordbox.saved"));
    expect(
      stickRekordboxStatusText({ written: true, verified: true, undo_id: "undo" }),
    ).toBe(t("stickRekordbox.restored"));
    expect(
      stickRekordboxStatusText({
        preview: true,
        restore_files: ["export.pdb", "exportExt.pdb"],
        order: ["delete_sync", "restore_exports"],
        snapshot_id: "abc",
      }),
    ).toBe(
      t("stickRekordbox.previewReady", {
        files: "export.pdb, exportExt.pdb",
        order: "delete_sync, restore_exports",
      }),
    );
    expect(
      stickRekordboxStatusText({
        written: true,
        verified: true,
        snapshot_id: "abc",
        undo_id: "",
      }),
    ).toBe(t("stickRekordbox.undone"));
  });
});
