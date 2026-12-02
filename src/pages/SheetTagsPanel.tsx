/**
 * Spreadsheet tag diff: one checkbox per changed cell.
 *
 * Export, import, and Apply stay in the HTML bar. Engine stays in sheet-tags.ts.
 */

import type { SheetChange, SheetPreview } from "../lib/health/sheet-tags";
import { t, type MessageKey } from "../lib/i18n";
import { tips } from "../lib/ui/tooltip-strings";
import { tooltipRef } from "../lib/ui/tooltip";

const COLUMN_KEY: Record<string, MessageKey> = {
  artist: "sheet.col.artist",
  title: "sheet.col.title",
  album: "sheet.col.album",
  mix: "sheet.col.mix",
  year: "sheet.col.year",
  genre: "sheet.col.genre",
  label: "sheet.col.label",
  key: "sheet.col.key",
  camelot: "sheet.col.camelot",
  bpm: "sheet.col.bpm",
  comment: "sheet.col.comment",
  grouping: "sheet.col.grouping",
};

function cellKey(change: SheetChange): string {
  return `${change.track_id}:${change.column}`;
}

function columnLabel(column: string): string {
  const key = COLUMN_KEY[column];
  return key ? t(key) : column;
}

/**
 * Changed cells, with a disabled checkbox on a row whose file changed.
 */
export function SheetTagsPanel({
  preview,
  acceptedKeys,
  onToggle,
}: {
  preview: SheetPreview;
  acceptedKeys: readonly string[];
  onToggle: (key: string, on: boolean) => void;
}) {
  const changes = preview.changes || [];
  const staleCount = preview.stale?.length ?? 0;
  return (
    <>
      {staleCount
        ? <p className="gig-note">{t("sheet.stale", { count: staleCount })}</p>
        : null}
      {changes.length
        ? (
          <ul className="gig-note">
            {changes.map((change) => {
              const key = cellKey(change);
              const label = t("sheet.cell", {
                column: columnLabel(change.column),
                before: change.before || "—",
                after: change.after || "—",
              });
              return (
                <li key={key}>
                  <label>
                    <input
                      type="checkbox"
                      disabled={change.stale}
                      checked={acceptedKeys.includes(key)}
                      aria-label={label}
                      ref={tooltipRef(tips.sheetAccept)}
                      onChange={(event) => onToggle(key, event.target.checked)}
                    />
                    <span>{label}</span>
                  </label>
                </li>
              );
            })}
          </ul>
        )
        : <p className="gig-note">{t("sheet.empty")}</p>}
    </>
  );
}
