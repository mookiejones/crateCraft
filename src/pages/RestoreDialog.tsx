/**
 * Restore preview as a centered MUI Dialog bound to `useSnapshots`.
 *
 * Confirm stays off when the dry-run plan sets restore_blocked. Nothing
 * is written until confirm posts through the engine. Esc and Cancel
 * close without restoring.
 */

import Button from "@mui/material/Button";
import Checkbox from "@mui/material/Checkbox";
import CircularProgress from "@mui/material/CircularProgress";
import Dialog from "@mui/material/Dialog";
import FormControlLabel from "@mui/material/FormControlLabel";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import { failureOf } from "../lib/api";
import type { ChangedCrate, FrameDiff, Marker, PlanName } from "../lib/api-types";
import { cueDiffRows, cueSummary, slotColor, type CueDiff } from "../lib/ui/cue-view";
import { codedText, messageParams, t } from "../lib/i18n";
import { JobProgress } from "../components/JobProgress";
import { useJobs } from "../containers/JobContext";
import { useSnapshots } from "../containers/SnapshotsContext";
import { crateContentsText, fileName, planLineText } from "../lib/snapshots/restore-view";
import { tooltipRef } from "../components/tooltip-ref";
import { tips } from "../lib/ui/tooltip-strings";

function CueSide({ cue, slot }: { cue: Marker | null; slot: number }) {
  const color = slotColor(slot, cue?.color);
  return (
    <span className={cue ? "cue-diff-side" : "cue-diff-side marker-empty"}>
      <span className="swatch" style={color ? { background: color } : undefined} />
      <span>{cueSummary(cue, t("markers.cueEmpty"))}</span>
    </span>
  );
}

function CueDiffRow({ diff }: { diff: CueDiff }) {
  const empty = t("markers.cueEmpty");
  const beforeText = cueSummary(diff.before, empty);
  const afterText = cueSummary(diff.after, empty);
  return (
    <p
      className="cue-diff"
      aria-label={`${t("markers.cue", { number: diff.slot + 1 })}: ${t("plan.cueDiff", { before: beforeText, after: afterText })}`}
    >
      <span className="marker-slot">{String(diff.slot + 1)}</span>
      <CueSide cue={diff.before} slot={diff.slot} />
      <span className="cue-diff-arrow" aria-hidden="true">→</span>
      <CueSide cue={diff.after} slot={diff.slot} />
    </p>
  );
}

function PlanLine({ label, rows }: { label: string; rows: PlanName[] | undefined }) {
  return <p>{planLineText(label, rows)}</p>;
}

function ChangedCrates({ rows }: { rows: ChangedCrate[] | undefined }) {
  const items = rows || [];
  const label = t("plan.cratesChanged");
  if (!items.length) return <p>{t("plan.none", { label })}</p>;
  return (
    <>
      <p>{planLineText(label, items)}</p>
      {items.map((row, index) => (
        <p key={`${row.path ?? row.name ?? ""}:${index}`}>{crateContentsText(row)}</p>
      ))}
    </>
  );
}

function CueDiffs({ label, rows }: { label: string; rows: FrameDiff[] | undefined }) {
  const items = rows || [];
  if (!items.length) return <p>{t("plan.none", { label })}</p>;
  return (
    <>
      <p>{t("plan.files", { label, count: items.length })}</p>
      {items.slice(0, 12).map((item, index) => (
        <div key={`${item.path ?? ""}:${index}`}>
          <p>{fileName(item.path || "")}</p>
          {cueDiffRows(item.before, item.after).map((diff) => (
            <CueDiffRow key={`${diff.slot}:${diff.before?.start_ms ?? ""}:${diff.after?.start_ms ?? ""}`} diff={diff} />
          ))}
        </div>
      ))}
    </>
  );
}

function FrameDiffs({ label, rows }: { label: string; rows: FrameDiff[] | undefined }) {
  const items = rows || [];
  if (!items.length) return <p>{t("plan.none", { label })}</p>;
  return (
    <>
      <p>{t("plan.files", { label, count: items.length })}</p>
      {items.slice(0, 12).map((item, index) => (
        <p key={`${item.path ?? ""}:${index}`}>{fileName(item.path || "")}</p>
      ))}
    </>
  );
}

/**
 * Restore dialog. Open state is `planOpen` from the snapshots engine.
 */
export function RestoreDialog() {
  const snapshots = useSnapshots();
  const jobs = useJobs();
  const restoreJob = jobs.running?.kind === "snapshot_restore" ? jobs.running : null;
  const plan = snapshots.plan;
  const blocked = plan?.restore_blocked
    ? codedText(
        plan.restore_blocked,
        plan.restore_blocked_code,
        messageParams(plan.restore_blocked_params),
      )
    : "";
  const reading = snapshots.planOpen && !plan;
  const confirmDisabled = snapshots.confirming || reading || Boolean(plan?.restore_blocked);
  const blockText = reading
    ? t("snapshots.readingPlan")
    : blocked || (plan != null && plan.dry_run ? t("plan.nothingChanged") : "");
  const item = snapshots.snapshots.find((row) => row.id === snapshots.snapshotPlanId);
  const touched = (item?.touched ?? []).filter((name) => name.length > 0);
  const touchedLine = touched.length
    ? t("snapshots.whatChanged", { files: touched.join(", ") })
    : "";

  return (
    <Dialog
      open={snapshots.planOpen}
      onClose={() => {
        if (snapshots.confirming) return;
        snapshots.closePlan();
      }}
      aria-labelledby="snapshot-title"
      aria-describedby="snapshot-intro"
      scroll="paper"
      maxWidth="md"
      fullWidth
      slotProps={{ paper: { id: "snapshot-dialog" } }}
    >
      <DialogTitle id="snapshot-title" component="h2">
        {t("snapshots.restoreTitle")}
      </DialogTitle>
      <DialogContent>
        <DialogContentText id="snapshot-intro">
          {t("snapshots.restoreIntro")}
        </DialogContentText>
        {touchedLine ? <p id="snapshot-touched">{touchedLine}</p> : null}
        <div id="snapshot-plan" aria-live="polite">
          {plan ? (
            <>
              <PlanLine label={t("plan.cratesAdded")} rows={plan.crates?.added} />
              <PlanLine label={t("plan.cratesRemoved")} rows={plan.crates?.removed} />
              <ChangedCrates rows={plan.crates?.changed} />
              <PlanLine label={t("plan.cratesUnavailable")} rows={plan.crates?.unavailable} />
              <PlanLine label={t("plan.cratesRegistered")} rows={plan.crates_registered} />
              <PlanLine label={t("plan.cratesSkipped")} rows={plan.crates_skipped} />
              {plan.registration_warning ? (
                <p>{codedText(plan.registration_warning, plan.registration_warning_code)}</p>
              ) : null}
              <PlanLine label={t("plan.tracksAdded")} rows={plan.tracks?.added} />
              <PlanLine label={t("plan.tracksRemoved")} rows={plan.tracks?.removed} />
              <PlanLine label={t("plan.tracksUnavailable")} rows={plan.tracks?.unavailable} />
              <CueDiffs label={t("plan.cueChanges")} rows={plan.cues} />
              <FrameDiffs label={t("plan.gridChanges")} rows={plan.grids} />
              <PlanLine label={t("plan.deletedCrates")} rows={plan.deleted?.crates} />
              <PlanLine label={t("plan.deletedTracks")} rows={plan.deleted?.tracks} />
              <PlanLine label={t("plan.deletedCues")} rows={plan.deleted?.cues} />
              <PlanLine label={t("plan.deletedGrids")} rows={plan.deleted?.grids} />
              {(plan.analysis ?? []).map((row) => (
                <p key={`${row.id ?? ""}-${row.path ?? ""}`}>{row.path}</p>
              ))}
              {(plan.spotify_analysis_count ?? 0) > 0 ? (
                <FormControlLabel
                  control={(
                    <Checkbox
                      checked={snapshots.includeSpotifyAnalysis}
                      onChange={(event) => {
                        snapshots.setIncludeSpotifyAnalysis(event.target.checked).catch((error) => {
                          snapshots.setSnapshotDialogStatus(failureOf(error).message);
                        });
                      }}
                      slotProps={{
                        input: {
                          id: "include-spotify-analysis",
                          "aria-label": t("snapshots.includeSpotifyAnalysis"),
                          ref: tooltipRef(tips.includeSpotifyAnalysis),
                        },
                      }}
                    />
                  )}
                  label={t("snapshots.includeSpotifyAnalysis")}
                />
              ) : null}
            </>
          ) : null}
        </div>
        <p id="snapshot-block" className="dialog-note" role="status">{blockText}</p>
        <p id="snapshot-status" className="dialog-status" role="status" aria-live="polite">
          {snapshots.planStatus}
        </p>
        <JobProgress
          job={restoreJob}
          onCancel={restoreJob ? () => {
            void jobs.cancelJob(restoreJob.id);
          } : undefined}
        />
      </DialogContent>
      <DialogActions className="dialog-actions">
        <Button
          id="snapshot-cancel"
          type="button"
          ref={tooltipRef(tips.snapshotCancel)}
          onClick={() => snapshots.closePlan()}
        >
          {t("common.cancel")}
        </Button>
        <Button
          id="snapshot-confirm"
          type="button"
          variant="contained"
          ref={tooltipRef(tips.snapshotConfirm)}
          disabled={confirmDisabled}
          startIcon={snapshots.confirming ? <CircularProgress size={16} color="inherit" /> : undefined}
          onClick={() => {
            snapshots.confirmSnapshotRestore().catch((error) => snapshots.setSnapshotDialogStatus(failureOf(error).message));
          }}
        >
          {snapshots.confirming ? t("snapshots.restoring") : t("snapshots.restore")}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
