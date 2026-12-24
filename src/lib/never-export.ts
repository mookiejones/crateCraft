/**
 * Copy for the Never export list (#651).
 *
 * The list lives in never-export.json beside settings. These helpers
 * only pick the sentence. They do not write the library.
 */

import { t } from "./i18n";

/** One excluded track from an export or copy preview. */
export interface NeverExportTrack {
  id?: number;
  name?: string;
  artist?: string;
  rule?: string;
}

/** One stale crate, folder, or tag rule. */
export interface NeverExportStale {
  id?: string;
  kind?: string;
  reason?: string;
  name?: string;
  live_name?: string;
  path?: string;
  field?: string;
  value?: string;
  crate_id?: number;
}

/** Classify report attached to an export or copy preview. */
export interface NeverExportReport {
  kept?: number[];
  excluded?: NeverExportTrack[];
  stale?: NeverExportStale[];
  enabled?: boolean;
  skipped?: boolean;
}

/** One saved rule from GET or POST /api/never-export. */
export interface NeverExportRule {
  id: string;
  kind: "crate" | "folder" | "tag";
  crate_id?: number;
  added?: number | null;
  name?: string;
  path?: string;
  field?: string;
  value?: string;
}

/** GET or POST /api/never-export. */
export interface NeverExportReply {
  space: string;
  rules: NeverExportRule[];
  stale: NeverExportStale[];
}

/**
 * Return the display name of one excluded track.
 *
 * @param track Excluded row.
 */
export function neverExportTrackLabel(track: NeverExportTrack): string {
  const name = track.name || t("neverExport.untitled");
  return track.artist ? `${track.artist} - ${name}` : name;
}

/**
 * Return preview lines for excluded tracks and stale rules.
 *
 * @param report Classify report, or undefined when the server omitted it.
 */
export function neverExportLines(report: NeverExportReport | null | undefined): string[] {
  if (report == null) return [];
  const lines: string[] = [];
  if (report.skipped === true) {
    lines.push(t("neverExport.skipped"));
  }
  const excluded = report.excluded ?? [];
  if (excluded.length > 0) {
    lines.push(t("neverExport.leftOut", { count: excluded.length }));
    for (const track of excluded) {
      lines.push(t("neverExport.leftOutOne", {
        rule: track.rule ?? "",
        track: neverExportTrackLabel(track),
      }));
    }
  }
  for (const item of report.stale ?? []) {
    if (item.kind === "crate" && item.reason === "renamed") {
      lines.push(t("neverExport.renamed", {
        name: item.name ?? "",
        live: item.live_name ?? "",
      }));
    } else if (item.kind === "crate" && item.reason === "deleted") {
      lines.push(t("neverExport.deleted", { name: item.name ?? "" }));
    } else if (item.kind === "folder") {
      lines.push(t("neverExport.folderGone", { path: item.path ?? "" }));
    } else if (item.kind === "tag") {
      lines.push(t("neverExport.tagGone", {
        field: item.field ?? "",
        value: item.value ?? "",
      }));
    }
  }
  return lines;
}

/**
 * Return the Settings label for one saved rule.
 *
 * @param rule Saved rule.
 */
export function neverExportRuleLabel(rule: NeverExportRule): string {
  if (rule.kind === "crate") return t("neverExport.ruleCrate", { name: rule.name || String(rule.crate_id ?? "") });
  if (rule.kind === "folder") return t("neverExport.ruleFolder", { path: rule.path ?? "" });
  return t("neverExport.ruleTag", { field: rule.field ?? "", value: rule.value ?? "" });
}
