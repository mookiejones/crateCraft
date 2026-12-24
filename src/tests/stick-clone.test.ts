import { describe, expect, it } from "vitest";
import { hasStickCloneDest, stickCloneStatusText } from "../lib/gig/stick-clone-view";
import { t } from "../lib/i18n";

describe("stick-clone-view", () => {
  it("needs a dest folder", () => {
    expect(hasStickCloneDest("")).toBe(false);
    expect(hasStickCloneDest("  /Volumes/USB2  ")).toBe(true);
  });

  it("names a verified copy", () => {
    expect(stickCloneStatusText({ verified: true })).toBe(t("stickClone.verified"));
  });
});
