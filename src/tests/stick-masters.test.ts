/**
 * Labels for lossless stick copies.
 */

import { describe, expect, it } from "vitest";
import { t } from "../lib/i18n";
import { stickMastersRow, stickMastersSkip, stickMastersStatus } from "../lib/gig/stick-masters-view";
import type { StickMastersReport } from "../lib/api-types";

describe("stick masters labels", () => {
  it("names a copy and a quiet empty plan", () => {
    expect(stickMastersRow("One Grid", "Music/lossless/one.wav")).toBe("One Grid to Music/lossless/one.wav");
    expect(stickMastersStatus(null)).toBe("");
    const empty: StickMastersReport = { count: 0, skip_count: 0, written: false };
    expect(stickMastersStatus(empty)).toBe(t("stickMasters.empty"));
    expect(t("tooltip.stickMastersWrite")).not.toBe(t("stickMasters.write"));
    expect(t("tooltip.stickMastersWav")).not.toBe(t("stickMasters.wav"));
    expect(t("tooltip.stickMastersReview")).not.toBe(t("stickMasters.review"));
    expect(t("tooltip.stickMastersUndo")).not.toBe(t("stickMasters.undo"));
    expect(t("tooltip.stickMastersAiff")).not.toBe(t("stickMasters.aiff"));
  });

  it("counts a plan and a finished write", () => {
    expect(stickMastersStatus({ count: 2, skip_count: 1, written: false })).toBe(
      t("stickMasters.status", { count: 2, skip: 1 }),
    );
    expect(stickMastersStatus({ count: 2, written: true })).toBe(t("stickMasters.wrote", { count: 2 }));
  });

  it("names a file the chosen format cannot copy", () => {
    expect(stickMastersSkip("wide.aiff", "unsupported", "wav")).toBe(
      t("stickMasters.skipUnsupported", { file: "wide.aiff", format: t("stickMasters.wav") }),
    );
    expect(stickMastersSkip("song.mp3", "not_lossless", "aiff")).toBe(
      t("stickMasters.skipLossy", { file: "song.mp3", format: t("stickMasters.aiff") }),
    );
  });
});
