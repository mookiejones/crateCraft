/**
 * Load and change pinned crates (#545).
 *
 * Pins live in crate-pins.json beside settings. Pin and unpin post
 * /api/crate-pins. Neither one writes a Serato crate or the database.
 */

import type { CratePinsReply } from "../api-types";
import { failureOf, postJSON } from "../api";
import { t } from "../i18n";
import { state } from "../state";
import { setNotice } from "../ui/notice-store";
import { bindCrateActions, emitCrates } from "./crate-store";
import { isPinned } from "./crate-pins-view";

function apply(body: CratePinsReply): void {
  if (body.space !== state.space) return;
  state.cratePins = Array.isArray(body.pins) ? body.pins : [];
  emitCrates();
}

/**
 * Read pins for one space. A failure leaves the strip empty.
 *
 * @param space Library space.
 */
export async function loadCratePins(space: string): Promise<void> {
  try {
    const response = await fetch(`/api/crate-pins?space=${encodeURIComponent(space)}`);
    if (!response.ok) return;
    apply((await response.json()) as CratePinsReply);
  } catch {
    // Pins are a convenience. The crate tree still paints.
  }
}

/**
 * Pin a crate that is not pinned, or unpin one that is.
 *
 * Unpin never deletes or renames the crate.
 *
 * @param id Crate id.
 */
export async function toggleCratePin(id: number): Promise<void> {
  const crate = state.crates.find((row) => row.id === id);
  const pinned = isPinned(state.cratePins, state.crates, id) || (!crate && state.cratePins.some((pin) => pin.id === id));
  const body = pinned
    ? { action: "unpin", space: state.space, id }
    : { action: "pin", space: state.space, id, added: crate?.added ?? null, name: crate?.name ?? "" };
  try {
    apply(await postJSON<CratePinsReply>("/api/crate-pins", body));
    setNotice(t(pinned ? "cratePins.unpinned" : "cratePins.pinned", { name: crate?.name ?? "" }));
  } catch (error: unknown) {
    setNotice(failureOf(error).message, "error");
  }
}

/**
 * Bind pin actions into the crate rail.
 */
export function wireCratePins(): void {
  bindCrateActions({
    togglePin: (id) => {
      void toggleCratePin(id);
    },
  });
}
