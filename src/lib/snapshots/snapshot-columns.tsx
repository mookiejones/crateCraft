/**
 * Data Grid columns for the Backups snapshot list.
 *
 * When, size, and status are the visible fields. Restore is a row action.
 * Size is unknown until the API sends a byte count.
 */

import type { GridColDef, GridRenderCellParams } from "@mui/x-data-grid";
import Button from "@mui/material/Button";
import type { SnapshotInfo } from "../api-types";
import { t } from "../i18n";
import { tooltipRef } from "../../components/tooltip-ref";
import { tips } from "../ui/tooltip-strings";
import { snapshotSizeText, snapshotStatusText, snapshotWhenText } from "./restore-view";

export type SnapshotColumnHandlers = {
  onRestore: (snapshotId: string) => void;
  onPrune: (snapshotId: string) => void;
  onLabel: (snapshotId: string, label: string) => void;
  onHold: (snapshotId: string, held: boolean) => void;
  onCompare: (snapshotId: string) => void;
};

function restoreCell(
  params: GridRenderCellParams<SnapshotInfo>,
  handlers: SnapshotColumnHandlers,
) {
  return (
    <>
      <Button
        type="button"
        size="small"
        ref={tooltipRef(tips.reviewRestore)}
        onClick={(event) => {
          event.stopPropagation();
          handlers.onRestore(params.row.id);
        }}
      >
        {t("snapshots.reviewRestore")}
      </Button>
      <Button
        type="button"
        size="small"
        data-action="prune"
        ref={tooltipRef(tips.pruneSnapshot)}
        onClick={(event) => {
          event.stopPropagation();
          handlers.onPrune(params.row.id);
        }}
      >
        {t("snapshots.prune")}
      </Button>
      <Button
        type="button"
        size="small"
        data-action="label"
        ref={tooltipRef(tips.snapshotLabel)}
        onClick={(event) => {
          event.stopPropagation();
          handlers.onLabel(params.row.id, params.row.label || "");
        }}
      >
        {t("snapshots.label")}
      </Button>
      <Button
        type="button"
        size="small"
        data-action={params.row.held ? "release" : "hold"}
        aria-label={params.row.held ? t("snapshots.release") : t("snapshots.hold")}
        ref={tooltipRef(params.row.held ? tips.snapshotRelease : tips.snapshotHold)}
        onClick={(event) => {
          event.stopPropagation();
          handlers.onHold(params.row.id, params.row.held === true);
        }}
      >
        {params.row.held ? t("snapshots.release") : t("snapshots.hold")}
      </Button>
      <Button
        type="button"
        size="small"
        data-action="compare"
        ref={tooltipRef(tips.snapshotCompare)}
        onClick={(event) => {
          event.stopPropagation();
          handlers.onCompare(params.row.id);
        }}
      >
        {t("snapshots.compare")}
      </Button>
    </>
  );
}

/**
 * Column defs for the snapshot Data Grid.
 *
 * @param handlers Restore and prune clicks. Restore still dry-runs before confirm.
 * @returns Community Data Grid columns.
 */
export function snapshotColumns(handlers: SnapshotColumnHandlers): GridColDef<SnapshotInfo>[] {
  return [
    {
      field: "created",
      headerName: t("snapshots.columnWhen"),
      flex: 1,
      minWidth: 140,
      valueGetter: (_value, row) => snapshotWhenText(row),
    },
    {
      field: "size",
      headerName: t("snapshots.columnSize"),
      width: 120,
      sortable: false,
      valueGetter: (_value, row) => snapshotSizeText(row),
    },
    {
      field: "status",
      headerName: t("snapshots.columnStatus"),
      flex: 2,
      minWidth: 180,
      sortable: false,
      valueGetter: (_value, row) => snapshotStatusText(row),
    },
    {
      field: "label",
      headerName: t("snapshots.columnLabel"),
      flex: 1,
      minWidth: 120,
      sortable: false,
      valueGetter: (_value, row) => row.label || "",
    },
    {
      field: "restore",
      headerName: t("snapshots.columnRestore"),
      width: 520,
      sortable: false,
      filterable: false,
      disableColumnMenu: true,
      renderCell: (params) => restoreCell(params, handlers),
    },
  ];
}
