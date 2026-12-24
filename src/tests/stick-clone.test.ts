import { describe, expect, it } from "vitest";
import {
  hasStickCloneDest,
  stickClonePreviewMatches,
  stickCloneStatusText,
} from "../lib/gig/stick-clone-view";
import { t } from "../lib/i18n";

describe("stick-clone-view", () => {
  it("needs a dest folder", () => {
    expect(hasStickCloneDest("")).toBe(false);
    expect(hasStickCloneDest("  /Volumes/USB2  ")).toBe(true);
  });

  it("names a verified copy", () => {
    expect(stickCloneStatusText({ verified: true })).toBe(t("stickClone.verified"));
  });

  it("shows a different-library warning on preview", () => {
    const text = stickCloneStatusText({
      preview: true,
      track_count: 1,
      bytes: 4,
      free_bytes: 9,
      different_library: true,
      skip_count: 2,
    });
    expect(text).toContain(t("stickClone.different"));
    expect(text).toContain(t("stickClone.skipped", { count: 2 }));
  });

  it("requires a preview fingerprint before a write", () => {
    expect(stickClonePreviewMatches(null, "/Volumes/USB2", "clone")).toBe(false);
    expect(
      stickClonePreviewMatches(
        { preview: true, fingerprint: "abc", dest: "/Volumes/USB2", mode: "clone" },
        "/Volumes/USB2",
        "clone",
      ),
    ).toBe(true);
  });
});
