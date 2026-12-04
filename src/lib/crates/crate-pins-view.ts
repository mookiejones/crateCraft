/**
 * Pinned-crate rows. Pure against its arguments.
 *
 * A pin whose crate id is gone, or whose added time no longer matches the
 * crate with that id, is dropped. Serato can reuse a crate id after a
 * delete, so the added time keeps a new crate from posing as the pinned one.
 * Does not fetch or write.
 */

import type { Crate, CratePin } from "../api-types";

export type PinnedRow = {
  id: number;
  name: string;
  color: number | string | null;
  count: number;
  selected: boolean;
};

/**
 * Return whether a stored pin still names this crate.
 *
 * @param pin Stored pin.
 * @param crate Crate with the same id, if any.
 * @returns False when the crate is gone or its added time changed.
 */
export function pinMatches(pin: CratePin, crate: Crate | undefined): crate is Crate {
  if (!crate || crate.id !== pin.id) return false;
  if (pin.added === null || crate.added === undefined) return true;
  return pin.added === crate.added;
}

/**
 * Pinned crates that still exist, in pinned order.
 *
 * @param pins Stored pins for this space.
 * @param crates Crates loaded for this space.
 * @param active Open crate id.
 * @returns Rows for the bookmarks strip. Stale pins are left out.
 */
export function pinnedRows(
  pins: readonly CratePin[],
  crates: readonly Crate[],
  active: number | "all",
): PinnedRow[] {
  const byId = new Map(crates.map((crate) => [crate.id, crate]));
  const rows: PinnedRow[] = [];
  for (const pin of pins) {
    const crate = byId.get(pin.id);
    if (!pinMatches(pin, crate)) continue;
    rows.push({
      id: crate.id,
      name: crate.name,
      color: crate.color ?? null,
      count: crate.count ?? crate.tracks?.length ?? 0,
      selected: active === crate.id,
    });
  }
  return rows;
}

/**
 * Whether a crate is pinned and still matches its pin.
 *
 * @param pins Stored pins.
 * @param crates Loaded crates.
 * @param id Crate id, or All tracks.
 */
export function isPinned(pins: readonly CratePin[], crates: readonly Crate[], id: number | "all"): boolean {
  if (id === "all") return false;
  const crate = crates.find((row) => row.id === id);
  return pins.some((pin) => pin.id === id && pinMatches(pin, crate));
}
