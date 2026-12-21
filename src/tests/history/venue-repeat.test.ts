/**
 * Venue session labels stay untagged until a venue is saved.
 */

import { describe, expect, it } from "vitest";
import { venueSessionLabel } from "../../lib/history/venue-repeat";

describe("venue session labels", () => {
  it("names a missing venue untagged", () => {
    expect(venueSessionLabel({ id: 2, name: "Saturday", venue: null, tagged: false })).toBe(
      "Untagged",
    );
  });

  it("shows the saved venue", () => {
    expect(
      venueSessionLabel({ id: 1, name: "Friday", venue: "Thekla", tagged: true }),
    ).toBe("Thekla");
  });
});
