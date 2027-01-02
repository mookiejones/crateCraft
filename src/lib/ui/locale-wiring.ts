/**
 * Start the page in the right language and repaint it on a change.
 *
 * app.ts calls wireLocale once, before the first paint. A later change,
 * from Settings or from the saved choice arriving with GET /api/settings,
 * repaints what is on screen from the data the page already holds. The
 * library is not read again.
 */

import { repaintDialogs } from "./dialogs";
import { repaintGig } from "../gig/gig";
import { repaintUsbPresets } from "../gig/usb-presets";
import { repaintStickLayout } from "../gig/stick-layout";
import { repaintLostAndFound } from "../gig/lost-and-found";
import { repaintCloud } from "../gig/cloud";
import { repaintDrift } from "../gig/drift";
import { repaintOctave } from "../gig/octave";
import { repaintFlacSeek } from "../gig/flac-seek";
import { repaintPlayers } from "../gig/players";
import { repaintPrep } from "../gig/prep";
import { repaintStale } from "../gig/stale";
import { repaintUsbDrift } from "../gig/usb-drift";
import { repaintDjay } from "../gig/djay";
import { repaintChecklist } from "../gig/checklist";
import { repaintRollback } from "../gig/rollback";
import { repaintHealth } from "../health/health";
import { repaintHistoryStats } from "../history/history-stats";
import { repaintScan } from "../health/scan";
import { repaintBitrate } from "../health/bitrate";
import { repaintTags } from "../health/tags";
import { repaintLostTags } from "../health/lost-tags";
import { repaintSheetTags } from "../health/sheet-tags";
import { repaintEnergy } from "../health/energy";
import { repaintReanalyze } from "../health/reanalyze";
import { repaintAudioChanged } from "../health/audio-changed";
import { repaintGainChanged } from "../health/gain-changed";
import { repaintKeyChanges } from "../health/key-changes";
import { repaintCarriedTags } from "../health/carried-tags";
import { repaintBrokenSmart } from "../health/broken-smart";
import { repaintLiveUpdate } from "../health/live-update";
import { repaintEngineCrates } from "../health/engine-crates";
import { repaintStreamingSwap } from "../health/streaming-swap";
import { repaintCrateCompare } from "../crates/crate-compare";
import { repaintPortable } from "../gig/portable";
import { repaintStick } from "../gig/stick-health";
import { repaintStickCleanup } from "../gig/stick-cleanup";
import { repaintStickImport } from "../gig/stick-import";
import { applyStatic, initialLocale, onLocaleChange, setLocale } from "../i18n";
import { repaintPlayer } from "../player/player";
import { repaintQuickOpen } from "./quick-open";
import { renderSnapshots, repaintSnapshotPlan } from "../snapshots/restore";
import { repaintCheatSheet } from "./shortcuts";
import { state } from "../state";
import { refreshTooltips } from "./tooltip";
import { repaintUpdate } from "./update";
import { repaintVersion } from "./version";
import { repaintViews } from "./views";

/**
 * Repaint everything on screen in the active language.
 *
 * Static markup is translated from its data-i18n attributes. The views,
 * dialogs, snapshot list, gig check, damaged-file report, tag spellings, and version
 * line repaint from what the page already holds.
 *
 * @returns {void}
 */
export function repaintAll(): void {
  applyStatic(document);
  repaintViews();
  if (state.mode === "snapshots") renderSnapshots();
  if (state.mode === "gig") {
    repaintGig();
    repaintUsbPresets();
    repaintStickLayout();
    repaintLostAndFound();
  }
  if (state.mode === "cloud") repaintCloud();
  if (state.mode === "drift") repaintDrift();
  if (state.mode === "octave") repaintOctave();
  if (state.mode === "flacseek") repaintFlacSeek();
  if (state.mode === "players") repaintPlayers();
  if (state.mode === "djay") repaintDjay();
  if (state.mode === "prep") repaintPrep();
  if (state.mode === "stale") repaintStale();
  if (state.mode === "usbdrift") repaintUsbDrift();
  if (state.mode === "checklist") repaintChecklist();
  if (state.mode === "rollback") repaintRollback();
  if (state.mode === "stick") {
    repaintStick();
    repaintStickCleanup();
  }
  if (state.mode === "importstick") repaintStickImport();
  if (state.mode === "health") repaintHealth();
  if (state.mode === "stats") repaintHistoryStats();
  if (state.mode === "scan") repaintScan();
  if (state.mode === "bitrate") repaintBitrate();
  if (state.mode === "tags") repaintTags();
  if (state.mode === "lost") repaintLostTags();
  if (state.mode === "sheet") repaintSheetTags();
  if (state.mode === "energy") repaintEnergy();
  if (state.mode === "reanalyze") repaintReanalyze();
  if (state.mode === "audio") repaintAudioChanged();
  if (state.mode === "gain") repaintGainChanged();
  if (state.mode === "keychange") repaintKeyChanges();
  if (state.mode === "carried") repaintCarriedTags();
  if (state.mode === "broken") repaintBrokenSmart();
  if (state.mode === "live") repaintLiveUpdate();
  if (state.mode === "engine") repaintEngineCrates();
  if (state.mode === "streams") repaintStreamingSwap();
  if (state.mode === "compare") repaintCrateCompare();
  repaintPortable();
  repaintSnapshotPlan();
  repaintDialogs();
  repaintCheatSheet();
  repaintQuickOpen();
  repaintPlayer();
  repaintVersion();
  repaintUpdate();
  refreshTooltips();
}

let stop: (() => void) | null = null;

/**
 * Pick the first locale, translate the markup, and listen for changes.
 *
 * Calling it again replaces the earlier listener, so the page repaints
 * once per change.
 *
 * @returns {void}
 */
export function wireLocale(): void {
  stop?.();
  setLocale(initialLocale());
  applyStatic(document);
  stop = onLocaleChange(repaintAll);
}
