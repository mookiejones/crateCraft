/**
 * Carried-tags report: blank BPM, key, and cues filled from rekordbox.
 *
 * Check again, Include weak matches, Apply, Restore, and Undo stay in
 * the HTML bar. Include sits on each row. Confirm sits above the grid
 * after Apply or Restore. The engine is carried-tags.ts.
 */

import { useMemo } from "react";
import type { GridColDef } from "@mui/x-data-grid";
import Button from "@mui/material/Button";
import type { CarriedTagsReport, CarriedTagsTrack } from "../lib/api-types";
import { HealthDataGrid, type HealthGridRow } from "../components/HealthDataGrid";
import { tooltipRef } from "../components/tooltip-ref";
import { t } from "../lib/i18n";
import { tips } from "../lib/ui/tooltip-strings";

type CarryRow = HealthGridRow & CarriedTagsTrack;

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

function trackLabel(row: CarriedTagsTrack): string {
  const title = row.title.trim();
  const who = row.artist.trim();
  if (title && who) return `${who} — ${title}`;
  return title || who || row.path;
}

function methodLabel(method: string): string {
  if (method === "path") return t("carried.method.path");
  if (method === "path_tail") return t("carried.method.tail");
  if (method === "artist_title_length") return t("carried.method.weak");
  return method;
}

function fillSummary(row: CarriedTagsTrack): string {
  return row.fills
    .map((item) => {
      if (item.field === "cues" && Array.isArray(item.value)) {
        return t("carried.fill.cues", { count: item.value.length });
      }
      return `${item.field} ${String(item.value ?? "")}`;
    })
    .join(", ");
}

/**
 * Counts, include boxes, confirm buttons, and the grid.
 */
export function CarriedTagsPanel({
  payload,
  accepted,
  confirmApply,
  confirmRestore,
  writable,
  stored,
  onToggle,
}: {
  payload: CarriedTagsReport;
  accepted: ReadonlySet<number>;
  confirmApply: boolean;
  confirmRestore: boolean;
  writable: boolean;
  stored: boolean;
  onToggle: (id: number) => void;
}) {
  const tracks = payload.tracks || [];
  const chosen = tracks.filter((row) => accepted.has(row.id));
  const picked = [...accepted].sort((left, right) => left - right).join(",");
  const rows = useMemo<CarryRow[]>(
    () => tracks.map((item) => ({ ...item, id: item.id })),
    [tracks],
  );
  const columns = useMemo<GridColDef<CarryRow>[]>(() => [
    {
      field: "include",
      headerName: t("carried.column.include"),
      width: 110,
      sortable: false,
      renderCell: (params) => (
        <input
          type="checkbox"
          data-carried-id={params.row.id}
          checked={accepted.has(Number(params.row.id))}
          aria-label={t("carried.includeLabel", { track: trackLabel(params.row) })}
          ref={tooltipRef(tips.carriedInclude)}
          onChange={() => onToggle(Number(params.row.id))}
        />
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
      field: "method",
      headerName: t("carried.column.method"),
      width: 220,
      valueGetter: (_value, row) => methodLabel(row.method),
    },
    {
      field: "source",
      headerName: t("carried.column.source"),
      width: 160,
    },
    {
      field: "fills",
      headerName: t("carried.column.fills"),
      flex: 1,
      minWidth: 180,
      valueGetter: (_value, row) => fillSummary(row),
    },
  ], [accepted, onToggle, picked]);

  return (
    <>
      <p className="gig-note">
        {tracks.length
          ? t("carried.summary", { checked: payload.checked, count: tracks.length })
          : t("carried.summaryClear", { checked: payload.checked })}
      </p>
      {(payload.lines || []).map((line) => (
        <p className="gig-note" key={line}>{line}</p>
      ))}
      {confirmApply && chosen.length
        ? (
          <>
            <p className="gig-note">{t("carried.previewApply", { count: chosen.length })}</p>
            <Button
              type="button"
              size="small"
              variant="outlined"
              sx={BUTTON_SX}
              data-carried-action="confirm-apply"
              disabled={!writable}
              ref={tooltipRef(tips.carriedConfirmApply)}
            >
              {t("carried.confirmApply")}
            </Button>
          </>
        )
        : null}
      {confirmRestore && chosen.length
        ? (
          <>
            <p className="gig-note">{t("carried.previewRestore", { count: chosen.length })}</p>
            <Button
              type="button"
              size="small"
              variant="outlined"
              sx={BUTTON_SX}
              data-carried-action="confirm-restore"
              disabled={!writable}
              ref={tooltipRef(tips.carriedConfirmRestore)}
            >
              {t("carried.confirmRestore")}
            </Button>
          </>
        )
        : null}
      {tracks.length
        ? <HealthDataGrid rows={rows} columns={columns} />
        : <p className="gig-note">{stored ? t("carried.emptyStored") : t("carried.empty")}</p>}
    </>
  );
}
