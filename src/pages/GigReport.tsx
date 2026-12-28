/**
 * Gig check report painted by React.
 *
 * Six steps lead to a done screen. Back, the step verb, and Exit read
 * `useGig`. Color is not the only signal: the verdict is ✓ Ready or
 * ✕ Not ready.
 */

import type { GigReport as GigPayload } from "../lib/api-types";
import { formatDate, t } from "../lib/i18n";
import { useGig } from "../containers/GigContext";
import {
  GIG_CHANGE_GROUPS,
  GIG_STEP_COUNT,
  GIG_STEPS,
  gigLinesFor,
  tagEditLines,
} from "../lib/gig/gig-view";
import {
  LEXICON_UPDATES,
  MACOS_27_ARTICLE,
  SERATO_DOWNLOADS,
  updateSafetyView,
} from "../lib/gig/update-safety-view";
import { openSnapshotPlan } from "../lib/snapshots/restore";
import { state } from "../lib/state";
import { setTooltip } from "../lib/ui/tooltip";
import { tips, type TipSpec } from "../lib/ui/tooltip-strings";
import { CloudDownloadControls } from "../components/CloudDownloadControls";
import { GigDetailsGroup } from "./GigDetailsGroup";
import { GigLoudness } from "../components/GigLoudness";
import { GigSetSpacing } from "../components/GigSetSpacing";
import { LibraryReadablePanel } from "../components/LibraryReadablePanel";
import { orphanedStemsText } from "../lib/files/stems-view";

function tooltipRef(spec: TipSpec) {
  return (element: HTMLElement | null) => {
    if (element) setTooltip(element, spec);
  };
}

function GigActions({ primary, stepIndex }: { primary: string | null; stepIndex: number }) {
  const gig = useGig();
  return (
    <div className="gig-actions">
      <button
        type="button"
        ref={tooltipRef(tips.gigBack)}
        data-gig-action="back"
        disabled={stepIndex === 0}
        onClick={() => gig.backStep()}
      >
        {t("common.back")}
      </button>
      {primary
        ? (
          <button
            type="button"
            ref={tooltipRef(tips.gigNext)}
            className="gig-primary"
            data-gig-action="next"
            onClick={() => gig.nextStep()}
          >
            {primary}
          </button>
        )
        : null}
      <button
        type="button"
        ref={tooltipRef(tips.gigExit)}
        data-gig-action="exit"
        onClick={() => gig.exit()}
      >
        {t("gig.exit")}
      </button>
    </div>
  );
}

function GigUpdate({ payload }: { payload: GigPayload }) {
  const view = updateSafetyView(payload.update_safety);
  if (!view) return null;
  return (
    <section className="gig-update" aria-labelledby="gig-update-heading">
      <p id="gig-update-heading" className="gig-kicker">{t("gig.updateSafety")}</p>
      <p
        className={view.verdict === "not_cleared" ? "gig-update-line not-cleared" : "gig-update-line"}
        role="status"
      >
        {view.line}
      </p>
      <p className="gig-note">{view.combo}</p>
      {view.reasons.length
        ? (
          <ul>
            {view.reasons.map((reason, index) => <li key={`${index}:${reason}`}>{reason}</li>)}
          </ul>
        )
        : null}
      {view.warnings.map((warning, index) => (
        <p key={`${index}:${warning}`} className="gig-update-fresh" role="status">{warning}</p>
      ))}
      <p className="gig-update-links">
        <a
          href={SERATO_DOWNLOADS}
          target="_blank"
          rel="noreferrer noopener"
          ref={tooltipRef(tips.gigUpdateDownloads)}
        >
          {t("gig.updateDownloads")}
        </a>
        <a
          href={MACOS_27_ARTICLE}
          target="_blank"
          rel="noreferrer noopener"
          ref={tooltipRef(tips.gigUpdateSupport)}
        >
          {t("gig.updateSupport")}
        </a>
        <a
          href={LEXICON_UPDATES}
          target="_blank"
          rel="noreferrer noopener"
          ref={tooltipRef(tips.gigUpdateLexicon)}
        >
          {t("gig.updateLexicon")}
        </a>
      </p>
    </section>
  );
}

function GigSince({ payload }: { payload: GigPayload }) {
  const note = payload.snapshot_note?.trim() ?? "";
  const changes = payload.changes;
  const groups = GIG_CHANGE_GROUPS
    .map(([label, key]) => [
      label,
      key === "tags_edited" ? tagEditLines(changes) : (changes?.[key] || []),
    ] as const)
    .filter(([, lines]) => lines.length > 0);
  const snapshotId = payload.snapshot_id?.trim() ?? "";
  const canRevert = Boolean(snapshotId) && groups.length > 0;
  const revertBlocked = state.seratoRunning || Boolean(state.writeBlock);
  return (
    <>
      {note ? <p className="gig-note">{note}</p> : null}
      {!changes && !note ? <p className="gig-note">{t("gig.noSnapshot")}</p> : null}
      {groups.map(([label, lines]) => (
        <GigDetailsGroup key={label} label={t(label)} lines={lines} />
      ))}
      {changes && groups.length === 0
        ? <p className="gig-note">{t(GIG_STEPS[GIG_STEP_COUNT - 1]!.empty)}</p>
        : null}
      {canRevert
        ? (
          <button
            type="button"
            ref={tooltipRef(tips.gigRevert)}
            data-gig-action="revert"
            disabled={revertBlocked}
            onClick={() => { void openSnapshotPlan(snapshotId); }}
          >
            {t("gig.revert")}
          </button>
        )
        : null}
    </>
  );
}

/**
 * Ready score, the current step, and the done screen.
 */
export function GigReport() {
  const { gig } = useGig();
  const payload = gig.report;
  if (!payload) return null;
  const done = gig.stepIndex >= GIG_STEP_COUNT;
  const step = done ? null : GIG_STEPS[gig.stepIndex];
  const verdictWord = t(payload.ready ? "gig.wordReady" : "gig.wordNotReady");
  const crate = payload.scope?.crate_name || t("gig.wholeSpaceInline");
  const time = gig.checkedAt
    ? formatDate(gig.checkedAt, { hour: "numeric", minute: "2-digit" })
    : "";
  const holding = (payload.holding_it_back || []).map((item) => item.summary);
  const lines = step && gig.stepIndex < GIG_STEP_COUNT - 1
    ? gigLinesFor(payload, gig.stepIndex)
    : [];
  const freeze = payload.deck_freeze;
  const freezeText = freeze
    ? t("gig.deckFreeze", {
      count: freeze.track_count,
      categories: freeze.categories.join(", "),
    })
    : "";
  return (
    <>
      <p
        className="gig-score"
        aria-label={t("gig.scoreLabel", { score: payload.score, verdict: verdictWord })}
      >
        <span className="gig-score-value">{t("gig.score", { score: payload.score })}</span>
        <span className={payload.ready ? "gig-verdict" : "gig-verdict not-ready"}>
          {t(payload.ready ? "gig.verdictReady" : "gig.verdictNotReady")}
        </span>
      </p>
      <GigUpdate payload={payload} />
      {payload.session_flush?.crates_pending_flush
        ? <p id="gig-session-flush" className="gig-note" role="status">{t("sessionFlush.mayMiss")}</p>
        : null}
      {freezeText
        ? <p id="gig-deck-freeze" className="gig-note" role="status">{freezeText}</p>
        : null}
      {orphanedStemsText(payload)
        ? <p id="gig-orphaned-stems" className="gig-note" role="status">{orphanedStemsText(payload)}</p>
        : null}
      {(payload.holding_it_back || []).some((item) => item.code === "hidden_subcrates")
        ? <p id="gig-hidden-subcrates" className="gig-note" role="status">{t("gig.hiddenSubcrates")}</p>
        : null}
      {payload.loudness ? <GigLoudness loudness={payload.loudness} /> : null}
      {payload.set_spacing ? <GigSetSpacing spacing={payload.set_spacing} /> : null}
      {payload.library_readable ? <LibraryReadablePanel report={payload.library_readable} /> : null}
      {done
        ? (
          <>
            <h3 id="gig-step-heading" tabIndex={-1}>{t("gig.done")}</h3>
            <div id="gig-ready-art" className="gig-art-slot" data-slot="gig-ready" aria-hidden="true" />
            <p className="gig-done">
              {t(payload.ready ? "gig.doneReady" : "gig.doneNotReady", {
                score: payload.score,
                crate,
                time,
              })}
            </p>
            {holding.length
              ? <GigDetailsGroup label={t("gig.holding")} lines={holding} />
              : null}
            <GigActions primary={null} stepIndex={gig.stepIndex} />
          </>
        )
        : (
          <>
            <p className="gig-kicker">{t("gig.stepOf", { index: gig.stepIndex + 1, total: GIG_STEP_COUNT })}</p>
            <h3 id="gig-step-heading" tabIndex={-1}>{t(step!.title)}</h3>
            {step?.title === "gig.cloud"
              ? (
                <>
                  <p className="gig-note">{t("gig.cloudGuidance")}</p>
                  <CloudDownloadControls
                    idPrefix="gig-cloud"
                    count={payload.counts?.cloud ?? 0}
                    paths={(payload.cloud_files || []).map((row) => row.path)}
                    optimizeWarning={payload.optimize_warning === true}
                  />
                </>
              )
              : null}
            {gig.stepIndex === GIG_STEP_COUNT - 1
              ? <GigSince payload={payload} />
              : lines.length
                ? <GigDetailsGroup label={t(step!.title)} lines={lines} />
                : <p className="gig-note">{t(step!.empty)}</p>}
            <GigActions primary={t(step!.action)} stepIndex={gig.stepIndex} />
          </>
        )}
    </>
  );
}
