/**
 * Parse-problem panel on Gig Ready (#562).
 *
 * Lists each parse problem once, with Show. Restore opens the existing
 * snapshot plan. No dialog is opened per problem. The check does not write.
 */

import type { LibraryReadableReport } from "../lib/api-types";
import { t, type MessageKey } from "../lib/i18n";
import { openSnapshotPlan } from "../lib/snapshots/restore";
import { selectCrate, selectTrack, setMode } from "../lib/ui/views";
import { tooltipRef } from "../lib/ui/tooltip";
import { tips } from "../lib/ui/tooltip-strings";
import { state } from "../lib/state";

export type LibraryReadablePanelProps = {
  report: LibraryReadableReport;
};

const ISSUE_KEYS: Record<string, MessageKey> = {
  "truncated-header": "gig.readableIssue.truncatedHeader",
  "truncated-body": "gig.readableIssue.truncatedBody",
  unreadable: "gig.readableIssue.unreadable",
  beatgrid: "gig.readableIssue.beatgrid",
  markers: "gig.readableIssue.markers",
};

function issueText(issue: string): string {
  const key = ISSUE_KEYS[issue];
  return key ? t(key) : t("gig.readableIssue.unreadable");
}

function problemLine(kind: string, name: string, issue: string, drive?: string): string {
  const phrase = issueText(issue);
  const label = drive ? `${name} (${drive})` : name;
  if (kind === "database") {
    return drive
      ? t("gig.readableDatabase", { issue: phrase, drive })
      : t("gig.readableDatabaseBare", { issue: phrase });
  }
  if (kind === "crate") return t("gig.readableCrate", { name: label, issue: phrase });
  return t("gig.readableTag", { name: label, issue: phrase });
}

function showProblem(problem: { kind?: string; name?: string; crate_id?: number; asset_id?: number }): void {
  if (typeof problem.crate_id === "number") {
    setMode("crates");
    selectCrate(problem.crate_id);
    return;
  }
  if (problem.kind === "crate") {
    setMode("crates");
    const match = problem.name
      ? state.crates.find((crate) => crate.name === problem.name)
      : undefined;
    if (match) selectCrate(match.id);
    return;
  }
  if (typeof problem.asset_id === "number") {
    setMode("crates");
    void selectTrack(problem.asset_id);
    return;
  }
  if (problem.kind === "tag" && problem.name) {
    const match = state.tracks.find((track) => track.name === problem.name || track.title === problem.name);
    if (match) {
      setMode("crates");
      void selectTrack(match.id);
      return;
    }
  }
  setMode("snapshots");
}

/** One panel of parse problems, Show, and restore. */
export function LibraryReadablePanel({ report }: LibraryReadablePanelProps) {
  const problems = report.problems || [];
  if (!problems.length) return null;
  const good = report.good_snapshot;
  const restoreBlocked = state.seratoRunning || Boolean(state.writeBlock);
  return (
    <section id="gig-library-readable" className="gig-readable" aria-labelledby="gig-readable-heading">
      <h4 id="gig-readable-heading" className="detail-kicker">{t("gig.readableHeading")}</h4>
      <p className="gig-note" role="status">{t("gig.readableLead")}</p>
      <ul className="gig-readable-list">
        {problems.map((problem) => {
          const name = problem.name || t("gig.readableUnknown");
          const issue = problem.issue || "unreadable";
          const kind = problem.kind || "crate";
          const drive = problem.drive;
          return (
            <li key={`${kind}:${name}:${drive || ""}`}>
              <span>{problemLine(kind, name, issue, drive)}</span>
              {" "}
              <button
                type="button"
                ref={tooltipRef(tips.gigReadableShow)}
                aria-label={t("gig.readableShow", { name })}
                data-gig-action="readable-show"
                onClick={() => showProblem(problem)}
              >
                {t("gig.readableShow", { name })}
              </button>
            </li>
          );
        })}
      </ul>
      {good?.id
        ? (
          <>
            {good.label
              ? <p className="gig-note">{t("gig.readableSnapshot", { label: good.label })}</p>
              : null}
            <button
              type="button"
              ref={tooltipRef(tips.gigReadableRestore)}
              aria-label={t("gig.readableRestore")}
              data-gig-action="readable-restore"
              disabled={restoreBlocked}
              onClick={() => { void openSnapshotPlan(good.id as string); }}
            >
              {t("gig.readableRestore")}
            </button>
          </>
        )
        : (
          <>
            <p className="gig-note" role="status">{t("gig.readableNoSnapshot")}</p>
            <p className="gig-note">{t("gig.readableSalvage")}</p>
            <button
              type="button"
              ref={tooltipRef(tips.gigReadableSalvage)}
              aria-label={t("gig.readableOpenSalvage")}
              data-gig-action="readable-salvage"
              onClick={() => setMode("snapshots")}
            >
              {t("gig.readableOpenSalvage")}
            </button>
          </>
        )}
    </section>
  );
}
