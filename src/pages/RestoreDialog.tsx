/**
 * Restore preview as a centered MUI Dialog bound to `useSnapshots`.
 *
 * Confirm stays off when the dry-run plan sets restore_blocked. Nothing
 * is written until confirm posts through the engine. Esc and Cancel
 * close without restoring.
 */

import { useEffect, useState } from "react";
import Button from "@mui/material/Button";
import Checkbox from "@mui/material/Checkbox";
import CircularProgress from "@mui/material/CircularProgress";
import Dialog from "@mui/material/Dialog";
import FormControlLabel from "@mui/material/FormControlLabel";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import TextField from "@mui/material/TextField";
import { failureOf } from "../lib/api";
import type { ChangedCrate, FrameDiff, Marker, PlanName } from "../lib/api-types";
import { cueDiffRows, cueSummary, slotColor, type CueDiff } from "../lib/ui/cue-view";
import { codedText, messageParams, t, type MessageKey } from "../lib/i18n";
import { JobProgress } from "../components/JobProgress";
import { useJobs } from "../containers/JobContext";
import { useSnapshots } from "../containers/SnapshotsContext";
import { countPhrase, crateContentsText, fileName, keptLaterLine, overlapLine, planLineText } from "../lib/snapshots/restore-view";
import { tooltipRef } from "../components/tooltip-ref";
import { tips, type TipSpec } from "../lib/ui/tooltip-strings";
import type { RestorePart } from "../containers/SnapshotsContext";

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

function PartCheck({
  id,
  part,
  checked,
  labelKey,
  tip,
  onChange,
}: {
  id: string;
  part: RestorePart;
  checked: boolean;
  labelKey: MessageKey;
  tip: TipSpec;
  onChange: (part: RestorePart, on: boolean) => void;
}) {
  const label = t(labelKey);
  return (
    <FormControlLabel
      control={(
        <Checkbox
          checked={checked}
          onChange={(event) => onChange(part, event.target.checked)}
          slotProps={{
            input: {
              id,
              "aria-label": label,
              ref: tooltipRef(tip),
            },
          }}
        />
      )}
      label={label}
    />
  );
}

/**
 * Restore dialog. Open state is `planOpen` from the snapshots engine.
 *
 * A second dialog asks what was missing after a restore that wrote a receipt.
 * Dismiss closes that question and does not post.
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
  const item = snapshots.snapshots.find((row) => row.id === snapshots.snapshotPlanId);
  const secretsAllowed = item?.contains_secrets === true;
  const selectedCount = Number(snapshots.restoreDatabase)
    + Number(snapshots.restoreDrives)
    + Number(snapshots.restoreFrames)
    + Number(secretsAllowed && snapshots.restoreSecrets);
  const overlapNone = plan?.overlap_level === "none";
  const overlapText = overlapLine(plan?.overlap_matched, plan?.overlap_total);
  const [overlapChecked, setOverlapChecked] = useState(false);
  useEffect(() => {
    setOverlapChecked(false);
  }, [snapshots.snapshotPlanId, snapshots.planOpen]);
  const confirmDisabled = snapshots.confirming
    || reading
    || Boolean(plan?.restore_blocked)
    || selectedCount === 0
    || (overlapNone && !overlapChecked);
  const blockText = reading
    ? t("snapshots.readingPlan")
    : blocked || (plan != null && plan.dry_run ? t("plan.nothingChanged") : "");
  const touched = (item?.touched ?? []).filter((name) => name.length > 0);
  const touchedLine = touched.length
    ? t("snapshots.whatChanged", { files: touched.join(", ") })
    : "";

  return (
    <>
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
        <div id="snapshot-parts">
          <PartCheck
            id="restore-part-database"
            part="database"
            checked={snapshots.restoreDatabase}
            labelKey="snapshots.partDatabase"
            tip={tips.restorePartDatabase}
            onChange={snapshots.setRestorePart}
          />
          <PartCheck
            id="restore-part-drives"
            part="drives"
            checked={snapshots.restoreDrives}
            labelKey="snapshots.partDrives"
            tip={tips.restorePartDrives}
            onChange={snapshots.setRestorePart}
          />
          <PartCheck
            id="restore-part-frames"
            part="frames"
            checked={snapshots.restoreFrames}
            labelKey="snapshots.partFrames"
            tip={tips.restorePartFrames}
            onChange={snapshots.setRestorePart}
          />
          {secretsAllowed ? (
            <PartCheck
              id="restore-part-secrets"
              part="secrets"
              checked={snapshots.restoreSecrets}
              labelKey="snapshots.partSecrets"
              tip={tips.restorePartSecrets}
              onChange={snapshots.setRestorePart}
            />
          ) : null}
        </div>
        <div id="snapshot-plan" aria-live="polite">
          {plan ? (
            <>
              <p id="snapshot-kept">{keptLaterLine(plan.kept_crates, plan.kept_tracks)}</p>
              {plan.kept_undatable === true ? (
                <p id="snapshot-kept-undatable">{t("snapshots.keptUndatable")}</p>
              ) : null}
              {typeof plan.kept_cues === "string" && plan.kept_cues.length > 0 ? (
                <p id="snapshot-kept-cues">{t("snapshots.cueNotKept")}</p>
              ) : null}
              {overlapText ? (
                <p id="snapshot-overlap-count" role="status">{overlapText}</p>
              ) : null}
              {overlapNone ? (
                <>
                  <p id="snapshot-overlap-foreign" role="alert">{t("error.snapshot_overlap_foreign")}</p>
                  <FormControlLabel
                    control={(
                      <Checkbox
                        checked={overlapChecked}
                        onChange={(event) => setOverlapChecked(event.target.checked)}
                        slotProps={{
                          input: {
                            id: "snapshot-overlap",
                            "aria-label": t("snapshots.overlapConfirm"),
                            ref: tooltipRef({ key: "tooltip.snapshotOverlap" }),
                          },
                        }}
                      />
                    )}
                    label={t("snapshots.overlapConfirm")}
                  />
                </>
              ) : null}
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
          id="snapshot-exact"
          type="button"
          ref={tooltipRef({
            key: "tooltip.snapshotExact",
            params: {
              crates: countPhrase("crate", plan?.kept_crates ?? 0),
              tracks: countPhrase("track", plan?.kept_tracks ?? 0),
            },
          })}
          disabled={confirmDisabled}
          onClick={() => {
            snapshots.confirmSnapshotRestore(true, overlapNone && overlapChecked).catch((error) => snapshots.setSnapshotDialogStatus(failureOf(error).message));
          }}
        >
          {t("snapshots.exactRewind")}
        </Button>
        <Button
          id="snapshot-confirm"
          type="button"
          variant="contained"
          ref={tooltipRef(tips.snapshotConfirm)}
          disabled={confirmDisabled}
          startIcon={snapshots.confirming ? <CircularProgress size={16} color="inherit" /> : undefined}
          onClick={() => {
            snapshots.confirmSnapshotRestore(false, overlapNone && overlapChecked).catch((error) => snapshots.setSnapshotDialogStatus(failureOf(error).message));
          }}
        >
          {snapshots.confirming ? t("snapshots.restoring") : t("snapshots.restore")}
        </Button>
      </DialogActions>
    </Dialog>
    <Dialog
      open={snapshots.feedbackOpen}
      onClose={() => {
        if (snapshots.feedbackBusy) return;
        snapshots.dismissRestoreFeedback();
      }}
      aria-labelledby="restore-feedback-title"
      scroll="paper"
      maxWidth="sm"
      fullWidth
      slotProps={{ paper: { id: "restore-feedback-dialog" } }}
    >
      <DialogTitle id="restore-feedback-title" component="h2">
        {t("snapshots.feedbackTitle")}
      </DialogTitle>
      <DialogContent>
        <FormControlLabel
          control={(
            <Checkbox
              checked={snapshots.feedbackMissing}
              onChange={(event) => snapshots.setFeedbackMissing(event.target.checked)}
              slotProps={{
                input: {
                  id: "restore-feedback-missing",
                  "aria-label": t("snapshots.feedbackMissing"),
                  ref: tooltipRef(tips.feedbackMissing),
                },
              }}
            />
          )}
          label={t("snapshots.feedbackMissing")}
        />
        <TextField
          id="restore-feedback-note"
          label={t("snapshots.feedbackNote")}
          fullWidth
          autoComplete="off"
          value={snapshots.feedbackNote}
          inputRef={tooltipRef(tips.feedbackNote)}
          onInput={(event) => snapshots.setFeedbackNote((event.target as HTMLInputElement).value)}
        />
        {snapshots.feedbackReceiptSummary ? (
          <p id="restore-receipt-text">{snapshots.feedbackReceiptSummary}</p>
        ) : null}
        {snapshots.feedbackStatus ? (
          <p id="restore-feedback-status" className="dialog-status" role="status">
            {snapshots.feedbackStatus}
          </p>
        ) : null}
      </DialogContent>
      <DialogActions className="dialog-actions">
        <Button
          id="restore-view-receipt"
          type="button"
          ref={tooltipRef(tips.viewReceipt)}
          disabled={snapshots.feedbackBusy}
          onClick={() => {
            snapshots.viewRestoreReceipt().catch((error) => snapshots.setSnapshotDialogStatus(failureOf(error).message));
          }}
        >
          {t("snapshots.viewReceipt")}
        </Button>
        <Button
          id="restore-feedback-dismiss"
          type="button"
          ref={tooltipRef(tips.feedbackDismiss)}
          disabled={snapshots.feedbackBusy}
          onClick={() => snapshots.dismissRestoreFeedback()}
        >
          {t("snapshots.feedbackDismiss")}
        </Button>
        <Button
          id="restore-feedback-submit"
          type="button"
          variant="contained"
          ref={tooltipRef(tips.feedbackSubmit)}
          disabled={snapshots.feedbackBusy}
          onClick={() => {
            snapshots.submitRestoreFeedback().catch((error) => snapshots.setSnapshotDialogStatus(failureOf(error).message));
          }}
        >
          {t("snapshots.feedbackSubmit")}
        </Button>
      </DialogActions>
    </Dialog>
    </>
  );
}
