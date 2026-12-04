/**
 * Sort by sound for the open crate list, and the way back (#541).
 *
 * POST /api/track-shapes ranks the ids in the list's current order by
 * waveform shape, from the local waveform cache beside settings. The
 * previous column sort is remembered so Undo sound sort puts it back.
 * Nothing is written to Serato or to an audio file.
 */

import { failureOf, postJSON } from "../api";
import { SOUND_SORT } from "../format";
import { t } from "../i18n";
import { state } from "../state";

export interface SoundSortReply {
  order: number[];
  shaped: number;
  unshaped: number[];
  analyzed: number;
}

type Hooks = {
  render: () => void;
  notice: (text: string, severity?: "info" | "error") => void;
};

let hooks: Hooks = { render: () => undefined, notice: () => undefined };

/** Bind the list repaint and the notice line. `views.ts` calls this once. */
export function bindSoundSort(next: Hooks): void {
  hooks = next;
}

/** True while the list is in sound order. */
export function soundSortActive(): boolean {
  return state.sort === SOUND_SORT && state.soundOrder !== null;
}

/**
 * Turn a server reply into list ranks.
 *
 * @param order Ids, best chain first.
 * @returns Rank by id. A repeated id keeps its first rank.
 */
export function ranksFrom(order: readonly number[]): Map<number, number> {
  const ranks = new Map<number, number>();
  for (const id of order) {
    if (!ranks.has(id)) ranks.set(id, ranks.size);
  }
  return ranks;
}

/**
 * Apply a reply to page state and remember the sort it replaces.
 *
 * @param reply Server order.
 */
export function applySoundOrder(reply: SoundSortReply): void {
  if (!soundSortActive()) state.soundPrevious = { sort: state.sort, sortDir: state.sortDir };
  state.soundOrder = ranksFrom(reply.order);
  state.sort = SOUND_SORT;
  state.sortDir = 1;
}

/**
 * Put the sort from before Sort by sound back.
 *
 * @param repaint Repaint the list. A crate change repaints on its own.
 */
export function restoreSort(repaint = true): void {
  if (state.soundPrevious) {
    state.sort = state.soundPrevious.sort;
    state.sortDir = state.soundPrevious.sortDir;
  } else if (state.sort === SOUND_SORT) {
    state.sort = "name";
    state.sortDir = 1;
  }
  state.soundOrder = null;
  state.soundPrevious = null;
  if (repaint) hooks.render();
}

/** Forget the sound order after a column header sort. */
export function dropSoundSort(): void {
  state.soundOrder = null;
  state.soundPrevious = null;
}

/**
 * Rank the visible list by sound shape, starting from the selected track.
 */
export async function sortBySound(): Promise<void> {
  const ids = state.view.filter((track) => !track.entry).map((track) => track.id);
  if (ids.length < 2) {
    hooks.notice(t("soundSort.tooFew"));
    return;
  }
  hooks.notice(t("soundSort.working"));
  try {
    const reply = await postJSON<SoundSortReply>("/api/track-shapes", {
      action: "sort",
      space: state.space,
      ids,
      anchor: state.selectedId,
    });
    applySoundOrder(reply);
    hooks.render();
    hooks.notice(
      reply.unshaped.length
        ? t("soundSort.doneSome", { shaped: reply.shaped, count: reply.unshaped.length })
        : t("soundSort.done", { count: reply.shaped }),
    );
  } catch (error: unknown) {
    hooks.notice(failureOf(error).message, "error");
  }
}
