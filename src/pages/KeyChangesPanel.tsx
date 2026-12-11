/**
 * Key-changes report: keys Serato changed after crateCraft wrote them.
 *
 * Check again, Disagree only, Restore, and Undo stay in the HTML bar.
 * Include sits on each row. Confirm sits above the grid after Restore.
 * The engine is key-changes.ts.
 */

import { useMemo } from "react";
import type { GridColDef } from "@mui/x-data-grid";
import Button from "@mui/material/Button";
import type { KeyChangesReport, KeyChangesTrack } from "../lib/api-types";
import { HealthDataGrid, type HealthGridRow } from "../components/HealthDataGrid";
import { tooltipRef } from "../components/tooltip-ref";
import { t } from "../lib/i18n";
import { tips } from "../lib/ui/tooltip-strings";

type KeyRow = HealthGridRow & KeyChangesTrack;

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

function trackLabel(row: KeyChangesTrack): string {
  const title = row.title.trim();
  const who = row.artist.trim();
  if (title && who) return `${who} — ${title}`;
  return title || who || row.path;
}

/**
 * Counts, include boxes, the confirm button, and the grid.
 */
export function KeyChangesPanel({
  payload,
  accepted,
  confirmRestore,
  writable,
  onToggle,
}: {
  payload: KeyChangesReport;
  accepted: ReadonlySet<number>;
  confirmRestore: boolean;
  writable: boolean;
  onToggle: (id: number) => void;
}) {
  const tracks = payload.tracks || [];
  const chosen = tracks.filter((row) => row.disagree && accepted.has(row.id));
  const picked = [...accepted].sort((left, right) => left - right).join(",");
  const rows = useMemo<KeyRow[]>(
    () => tracks.map((item) => ({ ...item, id: item.id })),
    [tracks],
  );
  const columns = useMemo<GridColDef<KeyRow>[]>(() => [
    {
      field: "include",
      headerName: t("keychange.column.include"),
      width: 110,
      sortable: false,
      renderCell: (params) => (
        params.row.disagree
          ? (
            <input
              type="checkbox"
              data-keychange-id={params.row.id}
              checked={accepted.has(Number(params.row.id))}
              aria-label={t("keychange.includeLabel", { track: trackLabel(params.row) })}
              ref={tooltipRef(tips.keychangeInclude)}
              onChange={() => onToggle(Number(params.row.id))}
            />
          )
          : null
      ),
    },
    {
      field: "track",
      headerName: t("health.column.track"),
      flex: 1.2,
      minWidth: 160,
      valueGetter: (_value, row) => trackLabel(row),
    },
    {
      field: "old",
      headerName: t("keychange.column.old"),
      width: 140,
    },
    {
      field: "new",
      headerName: t("keychange.column.new"),
      width: 120,
    },
    {
      field: "file_key",
      headerName: t("keychange.column.file"),
      width: 140,
      valueGetter: (_value, row) => row.file_key || t("keychange.noFileKey"),
    },
  ], [accepted, onToggle, picked]);

  return (
    <>
      <p className="gig-note">
        {payload.changed
          ? t("keychange.summary", { checked: payload.checked, count: payload.changed })
          : t("keychange.summaryClear", { checked: payload.checked })}
      </p>
      <p className="gig-note">{payload.note}</p>
      {confirmRestore && chosen.length
        ? (
          <>
            <p className="gig-note">{t("keychange.preview", { count: chosen.length })}</p>
            <Button
              type="button"
              size="small"
              variant="outlined"
              sx={BUTTON_SX}
              data-keychange-action="confirm-restore"
              disabled={!writable}
              ref={tooltipRef(tips.keychangeConfirmRestore)}
            >
              {t("keychange.confirmRestore")}
            </Button>
          </>
        )
        : null}
      {tracks.length
        ? <HealthDataGrid rows={rows} columns={columns} />
        : <p className="gig-note">{t("keychange.empty")}</p>}
    </>
  );
}
