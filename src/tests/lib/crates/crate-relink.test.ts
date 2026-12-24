/**
 * Preview sentences for the streaming crate swap.
 */

import { describe, expect, it } from "vitest";
import {
  crateRelinkBody,
  crateRelinkCanApply,
  crateRelinkReason,
  crateRelinkSummary,
  type CrateRelinkReply,
  type CrateRelinkRow,
} from "../../../lib/crates/crate-relink";

function row(reason: CrateRelinkRow["reason"]): CrateRelinkRow {
  return {
    membership_id: 1,
    list_order: 2,
    stream_id: 10,
    title: "Night Drive",
    artist: "Ada",
    service: "Beatport",
    stream_ms: 180000,
    local_id: reason === "exact" || reason === "already_present" ? 11 : null,
    local_title: reason === "exact" || reason === "already_present" ? "Night Drive" : null,
    local_artist: reason === "exact" || reason === "already_present" ? "Ada" : null,
    local_ms: reason === "exact" || reason === "already_present" ? 180500 : null,
    reason,
    candidates: [],
  };
}

describe("crate relink preview", () => {
  it("enables apply only when a swap is proposed", () => {
    expect(crateRelinkCanApply(null)).toBe(false);
    expect(crateRelinkCanApply({ swap_count: 0 })).toBe(false);
    expect(crateRelinkCanApply({ swap_count: 1 })).toBe(true);
  });

  it("names an exact match and each skip reason", () => {
    expect(crateRelinkReason(row("exact"))).toContain("Night Drive");
    expect(crateRelinkReason(row("ambiguous")).length).toBeGreaterThan(0);
    expect(crateRelinkReason(row("already_present")).length).toBeGreaterThan(0);
    expect(crateRelinkReason(row("no_match")).length).toBeGreaterThan(0);
    expect(crateRelinkReason(row("drive_mismatch")).length).toBeGreaterThan(0);
    const reply: CrateRelinkReply = { swap_count: 2 };
    expect(crateRelinkSummary(reply)).toContain("2");
    expect(crateRelinkSummary({ swap_count: 0 }).length).toBeGreaterThan(0);
  });

  it("sends confirm only on apply", () => {
    expect(crateRelinkBody("preview", "Serato Library", 50)).toEqual({
      action: "preview",
      space: "Serato Library",
      crate: 50,
    });
    expect(crateRelinkBody("apply", "Serato Library", 50)).toEqual({
      action: "apply",
      confirm: true,
      space: "Serato Library",
      crate: 50,
    });
  });
});
