/**
 * Stems lines for the Files dialog, the merge preview, and the gig report (#528).
 *
 * Pure helpers. They read the plan the server sent and return sentences
 * from the locale catalogs. Nothing is fetched or written here.
 */

import type { FileStems, GigReport, MergePreview } from "../api-types";
import { t } from "../i18n";


/**
 * Sentences for the stems that follow a file change (#528).
 *
 * @param stems The plan's stems block, or undefined for an older server.
 * @param trash True when the change sends files to the Trash.
 * @returns Zero, one, or two sentences.
 */
export function stemsLines(stems: FileStems | undefined, trash: boolean): string[] {
  if (!stems) return [];
  const lines: string[] = [];
  const count = Number(stems.file_count ?? stems.files?.length ?? 0);
  if (count > 0) lines.push(t(trash ? "files.stemsTrash" : "files.stemsMove", { count }));
  const entries = Number(stems.crate_entries ?? 0);
  if (entries > 0) lines.push(t("files.stemsCrate", { count: entries }));
  return lines;
}


/**
 * Sentences for the stems a duplicate merge carries along.
 *
 * @param preview Merge preview or result.
 * @returns The Trash line when stems sit beside removed copies, and the
 *   Stems crate line when entries are dropped.
 */
export function mergeStemsLines(preview: MergePreview): string[] {
  const stems = preview.stems;
  if (!stems) return [];
  const lines: string[] = [];
  const files = (stems.files ?? stems.trashed ?? []).length;
  if (files > 0) lines.push(t("merge.stemsTrash", { count: files }));
  const entries = Number(stems.crate_entries ?? 0);
  if (entries > 0) lines.push(t("merge.stemsCrate", { count: entries }));
  return lines;
}

/**
 * The gig report note for stems that lost their track.
 *
 * @param report Gig report.
 * @param shown Most file names to list before the count says the rest.
 * @returns The note, or an empty string when nothing is orphaned.
 */
export function orphanedStemsText(report: GigReport, shown = 3): string {
  const rows = report.orphaned_stems ?? [];
  if (!rows.length) return "";
  const names = rows.slice(0, shown).map((row) => row.path.split(/[\\/]/).pop() || row.path);
  const extra = rows.length > shown ? ` ${t("files.andMore", { count: rows.length - shown })}` : "";
  return t("gig.orphanedStems", { count: rows.length, names: names.join(", ") + extra });
}
