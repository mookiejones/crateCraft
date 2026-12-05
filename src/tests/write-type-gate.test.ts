/**
 * The equivalence gate's refusal reads in the active language (#525).
 *
 * The server names the write type in English and sends its id; the page
 * swaps in the catalog name. Fields that differ are shown as sent.
 */

import { afterEach, describe, expect, it } from "vitest";
import { serverMessage, setLocale } from "../lib/i18n";

describe("write-type gate message", () => {
  afterEach(() => {
    setLocale("en");
  });

  const noFixture = {
    error: "Reordering tracks in a crate is off. ...",
    code: "write_type_no_fixture",
    params: { action: "Reordering tracks in a crate", write_type: "crate_reorder" },
  };

  it("names the write type and the missing fixture in English", () => {
    setLocale("en");
    const text = serverMessage(noFixture, "fallback");
    expect(text.startsWith("Reordering tracks in a crate is off.")).toBe(true);
    expect(text).toContain("no Serato fixture");
  });

  it("translates the write-type name in Spanish", () => {
    setLocale("es");
    const text = serverMessage(noFixture, "fallback");
    expect(text).toContain("Reordenar las pistas de un crate");
    expect(text).not.toContain("Reordering");
  });

  it("names the fields that differ", () => {
    setLocale("es");
    const text = serverMessage(
      {
        error: "x",
        code: "write_type_mismatch",
        params: { action: "Adding a track to a crate", write_type: "crate_add", fields: "crates.House.members" },
      },
      "fallback",
    );
    expect(text).toContain("Agregar una pista a un crate");
    expect(text).toContain("crates.House.members");
  });

  it("keeps the English name for an unknown write type", () => {
    setLocale("es");
    const text = serverMessage(
      { error: "x", code: "write_type_no_fixture", params: { action: "Moving a crate", write_type: "crate_move" } },
      "fallback",
    );
    expect(text).toContain("Moving a crate");
  });
});
