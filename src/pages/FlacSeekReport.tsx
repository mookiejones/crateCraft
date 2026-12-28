/**
 * FLAC seek-table report painted by React.
 *
 * The list is read-only until Add seek tables is confirmed. Undo puts
 * the saved copies back.
 */

import Button from "@mui/material/Button";
import type { GridColDef } from "@mui/x-data-grid";
import { useGig } from "../containers/GigContext";
import { ReportGrid } from "../components/ReportGrid";
import { applyFlacSeek, flacSeekSnapshot, undoFlacSeek } from "../lib/gig/flac-seek-apply";
import { flacSeekViewRows, type FlacSeekViewRow } from "../lib/gig/flac-seek-view";
import { t } from "../lib/i18n";
import { tooltipRef } from "../components/tooltip-ref";
import { tips } from "../lib/ui/tooltip-strings";

function flacSeekColumns(): GridColDef<FlacSeekViewRow>[] {
  return [
    {
      field: "title",
      headerName: t("flacseek.column.track"),
      flex: 1.2,
      minWidth: 160,
    },
    {
      field: "file",
      headerName: t("flacseek.column.file"),
      flex: 0.8,
      minWidth: 120,
    },
    {
      field: "status",
      headerName: t("flacseek.column.status"),
      flex: 1,
      minWidth: 160,
    },
  ];
}

/**
 * Counts, the padding note, and the files that have no seek table.
 */
export function FlacSeekReport() {
  const { flacseek } = useGig();
  const payload = flacseek.report;
  if (!payload) return null;
  const files = payload.files || [];
  const rows = flacSeekViewRows(files);
  const canWrite = files.some((file) => file.can_fix);
  return (
    <>
      <p className="gig-note">{t("flacseek.paddingNote")}</p>
      {payload.too_little_padding > 0 ? (
        <p className="gig-note">{t("flacseek.tooLittle", { count: payload.too_little_padding })}</p>
      ) : null}
      {files.length ? (
        <>
          <p className="gig-note">{t("flacseek.summary", { count: files.length })}</p>
          <ReportGrid rows={rows} columns={flacSeekColumns()} getRowId={(row) => row.id} />
        </>
      ) : (
        <p className="gig-note">{t("flacseek.empty")}</p>
      )}
      <p>
        <Button
          size="small"
          type="button"
          disabled={flacseek.busy || !canWrite}
          aria-label={t("flacseek.applyLabel")}
          ref={tooltipRef(tips.flacseekApply)}
          onClick={() => {
            void applyFlacSeek();
          }}
        >
          {t("flacseek.apply")}
        </Button>
        {" "}
        <Button
          size="small"
          type="button"
          disabled={flacseek.busy || !flacSeekSnapshot()}
          aria-label={t("flacseek.undoLabel")}
          ref={tooltipRef(tips.flacseekUndo)}
          onClick={() => {
            void undoFlacSeek();
          }}
        >
          {t("flacseek.undo")}
        </Button>
      </p>
    </>
  );
}
