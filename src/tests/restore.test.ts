import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const postJSON = vi.hoisted(() => vi.fn());
const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async () => {
  const actual = await vi.importActual<typeof import("../lib/api")>("../lib/api");
  return { ...actual, postJSON };
});

vi.mock("../lib/ui/shared-dialog", async () => {
  const actual = await vi.importActual<typeof import("../lib/ui/shared-dialog")>(
    "../lib/ui/shared-dialog",
  );
  return { ...actual, openConfirm };
});

import { applyStatic, setLocale, t } from "../lib/i18n";
import { el } from "../lib/dom";
import { crateContentsText, exactRewindLine, keptLaterLine, overlapLine } from "../lib/snapshots/restore-view";
import { backupDriveCrates, cancelTrash, closePlan, confirmSnapshotRestore, dismissRestoreFeedback, getSnapshotsState, openSnapshotPlan, pruneSnapshot, purgeTrash, renderOperations, renderSnapshots, repaintSnapshotPlan, restoreTrash, setFeedbackMissing, setFeedbackNote, setIncludeSecrets, setRestorePart, submitRestoreFeedback, unmountSnapshots, viewRestoreReceipt } from "../lib/snapshots/restore";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import type { Job, RestorePlan } from "../lib/api-types";
import { state } from "../lib/state";
import { drainReactScheduler, installPage } from "./test-page";

const plan: RestorePlan = {
  crates: {
    added: [{ name: "House" }],
    removed: [],
    changed: [{
      name: "House",
      tracks_added: ["track.mp3"],
      tracks_removed: ["other.mp3"],
    }],
    unavailable: [],
  },
  tracks: {
    added: [{ path: "Music/a.mp3" }],
    removed: [],
    unavailable: [],
  },
  cues: [{
    path: "Music/a.mp3",
    before: { cues: [{ index: 0, start_ms: 1500, color: "#CC0000", name: "Drop" }] },
    after: { cues: [{ index: 0, start_ms: 8000, color: "#CC0000", name: "Break" }] },
  }],
  grids: [{ path: "Music/b.mp3" }],
  deleted: {
    crates: [{ name: "Old" }],
    tracks: [],
    cues: [],
    grids: [],
  },
  dry_run: true,
  restore_blocked: null,
};

const restoreJob: Job = {
  id: "job-restore",
  kind: "snapshot_restore",
  label: "Restoring snapshot",
  state: "success",
  done: 1,
  total: 1,
  current: "",
  errors: [],
  snapshot_id: "snap-undo",
  cancelable: false,
  created_at: 0,
  finished_at: 1,
};

function snapshotResponse(): Response {
  return new Response(JSON.stringify({
    snapshots: [],
    pending_undo: null,
    write_block: "",
    serato_running: false,
  }), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("restore", () => {
  beforeEach(() => {
    installPage();
    setIncludeSecrets(false);
    setRestorePart("database", true);
    setRestorePart("drives", true);
    setRestorePart("frames", true);
    setRestorePart("secrets", false);
    dismissRestoreFeedback();
    state.snapshotPlanId = "snap-9";
    state.trash = [];
    state.snapshotUndo = null;
    state.snapshotMessage = "";
    state.driveBackup = null;
    state.operations = [];
    state.operationsLoading = false;
    state.operationsError = "";
    postJSON.mockReset();
    postJSON.mockResolvedValue(restoreJob);
    openConfirm.mockReset();
    openConfirm.mockResolvedValue(true);
    vi.stubGlobal("fetch", vi.fn(async () => snapshotResponse()));
  });

  afterEach(async () => {
    unmountSnapshots();
    await drainReactScheduler();
  });

  it("previews prune then deletes after confirm", async () => {
    renderSnapshots();
    postJSON.mockResolvedValueOnce({ ok: true, preview: true }).mockResolvedValueOnce({ ok: true });
    await pruneSnapshot("snap-9");
    expect(postJSON).toHaveBeenNthCalledWith(1, "/api/snapshots", { action: "prune", id: "snap-9" });
    expect(openConfirm).toHaveBeenCalledWith({
      title: t("snapshots.pruneTitle"),
      message: t("snapshots.pruneMessage"),
      confirmLabel: t("snapshots.prune"),
    });
    expect(postJSON).toHaveBeenNthCalledWith(2, "/api/snapshots", {
      action: "prune",
      id: "snap-9",
      confirm: true,
    });
  });

  it("refuses prune without confirm when copies are short", async () => {
    renderSnapshots();
    postJSON.mockResolvedValue({
      ok: false,
      preview: true,
      error: "Need 2 verified copies before deleting.",
      code: "copies_need_more",
      params: { n: 2 },
    });
    await pruneSnapshot("snap-9");
    expect(openConfirm).not.toHaveBeenCalled();
    expect(postJSON).toHaveBeenCalledTimes(1);
    expect(document.getElementById("snapshots-status")?.textContent).toBe(
      t("error.copies_need_more", { n: 2 }),
    );
  });

  it("previews a trash restore then writes after confirm", async () => {
    postJSON.mockResolvedValueOnce({ ok: true, preview: true }).mockResolvedValueOnce({ ok: true });
    await restoreTrash("item-1");
    expect(postJSON).toHaveBeenNthCalledWith(1, "/api/snapshots", { action: "trash-restore", id: "item-1" });
    expect(openConfirm).toHaveBeenCalledWith({
      title: t("snapshots.trashRestore"),
      message: t("snapshots.trashRestoreConfirm"),
      confirmLabel: t("snapshots.trashRestore"),
    });
    expect(postJSON).toHaveBeenNthCalledWith(2, "/api/snapshots", {
      action: "trash-restore",
      id: "item-1",
      confirm: true,
    });
    expect(state.snapshotMessage).toBe("snapshots.trashRestored");
  });

  it("leaves a refused trash restore on the status line", async () => {
    postJSON.mockResolvedValue({
      ok: false,
      preview: true,
      error: "That trash item could not be read.",
      code: "trash_missing",
    });
    await restoreTrash("item-1");
    expect(openConfirm).not.toHaveBeenCalled();
    expect(document.getElementById("snapshots-status")?.textContent).toBe(t("error.trash_missing"));
  });

  it("cancels timed removal without a confirm dialog", async () => {
    postJSON.mockResolvedValue({ ok: true });
    await cancelTrash("item-1");
    expect(openConfirm).not.toHaveBeenCalled();
    expect(postJSON).toHaveBeenCalledWith("/api/snapshots", { action: "trash-cancel", id: "item-1" });
    expect(state.snapshotMessage).toBe("snapshots.trashPurgeCancelled");
  });

  it("previews a permanent remove then deletes after confirm", async () => {
    postJSON.mockResolvedValueOnce({ ok: true, preview: true }).mockResolvedValueOnce({ ok: true });
    await purgeTrash("item-1");
    expect(openConfirm).toHaveBeenCalledWith({
      title: t("snapshots.trashPurge"),
      message: t("snapshots.trashDue"),
      confirmLabel: t("snapshots.trashPurge"),
    });
    expect(postJSON).toHaveBeenNthCalledWith(2, "/api/snapshots", {
      action: "trash-purge",
      id: "item-1",
      confirm: true,
    });
    expect(state.snapshotMessage).toBe("snapshots.trashPurged");
  });

  it("leaves a refused permanent remove on the status line", async () => {
    postJSON.mockResolvedValue({
      ok: false,
      preview: true,
      error: "Another DJ app still uses this file. It was not removed.",
      code: "trash_other_dj",
    });
    await purgeTrash("item-1");
    expect(openConfirm).not.toHaveBeenCalled();
    expect(document.getElementById("snapshots-status")?.textContent).toBe(t("error.trash_other_dj"));
  });

  it("unmounts snapshot islands so the Data Grid scheduler does not outlive the document", () => {
    renderSnapshots();
    expect(document.querySelector("#snapshots-panel .MuiDataGrid-root")).not.toBeNull();
    unmountSnapshots();
    expect(document.querySelector("#snapshots-panel .MuiDataGrid-root")).toBeNull();
  });

  it("reports skipped crates after restore in the active language", async () => {
    postJSON.mockResolvedValue({
      ...restoreJob,
      state: "partial",
      errors: ["House"],
    });
    await confirmSnapshotRestore();
    expect(document.getElementById("snapshots-status")?.textContent).toBe(
      "Restore finished. 1 crate file was skipped because its snapshot copy could not be read: House.",
    );
    setLocale("es");
    el("snapshots-status").textContent = t("snapshots.skippedCrates", { count: 1, names: "House" });
    expect(document.getElementById("snapshots-status")?.textContent).toContain("Se omitió");
    expect(document.getElementById("snapshots-status")?.textContent).toContain("House");
    setLocale("en");
  });

  it("posts undo or restore with confirm true", async () => {
    await confirmSnapshotRestore();
    expect(postJSON).toHaveBeenCalledWith("/api/jobs", {
      kind: "snapshot_restore",
      id: "snap-9",
      confirm: true,
      parts: ["database", "drives", "frames"],
    });

    state.snapshotUndo = { restore_id: "snap-9" };
    state.snapshotPlanId = "snap-9";
    await confirmSnapshotRestore();
    expect(postJSON).toHaveBeenLastCalledWith("/api/snapshots", {
      action: "undo",
      confirm: true,
    });
  });

  it("keeps the saved-key choice after the plan closes and refuses an empty part list", async () => {
    setIncludeSecrets(true);
    setRestorePart("secrets", true);
    closePlan();
    expect(getSnapshotsState().includeSecrets).toBe(true);
    expect(getSnapshotsState().restoreDatabase).toBe(true);
    expect(getSnapshotsState().restoreSecrets).toBe(false);

    setRestorePart("database", false);
    setRestorePart("drives", false);
    setRestorePart("frames", false);
    postJSON.mockClear();
    await confirmSnapshotRestore();
    expect(postJSON).not.toHaveBeenCalled();
    expect(getSnapshotsState().planStatus).toBe(t("snapshots.choosePart"));
  });

  it("opens a receipt question after restore and dismiss does not post", async () => {
    postJSON.mockResolvedValue({ ...restoreJob, receipt_id: "rcpt-1" });
    await confirmSnapshotRestore();
    expect(getSnapshotsState().feedbackOpen).toBe(true);
    expect(getSnapshotsState().feedbackReceiptId).toBe("rcpt-1");
    expect(getSnapshotsState().planOpen).toBe(false);
    postJSON.mockClear();
    dismissRestoreFeedback();
    expect(postJSON).not.toHaveBeenCalled();
    expect(getSnapshotsState().feedbackOpen).toBe(false);
  });

  it("saves a restore note and shows a receipt without the key", async () => {
    postJSON.mockResolvedValueOnce({ ...restoreJob, receipt_id: "rcpt-2" });
    await confirmSnapshotRestore();
    setFeedbackMissing(true);
    setFeedbackNote("cues gone");
    postJSON.mockResolvedValueOnce({ ok: true, wrote: true });
    await submitRestoreFeedback();
    expect(postJSON).toHaveBeenLastCalledWith("/api/snapshots", {
      action: "restore-feedback",
      id: "rcpt-2",
      missing: true,
      note: "cues gone",
    });
    expect(getSnapshotsState().feedbackOpen).toBe(false);

    postJSON.mockResolvedValueOnce({ ...restoreJob, receipt_id: "rcpt-3" });
    await confirmSnapshotRestore();
    postJSON.mockResolvedValueOnce({
      parts: ["database", "frames"],
      read_back: true,
      restored: "snap-9",
    });
    await viewRestoreReceipt();
    expect(postJSON).toHaveBeenLastCalledWith("/api/snapshots", {
      action: "restore-receipt",
      id: "rcpt-3",
    });
    const summary = getSnapshotsState().feedbackReceiptSummary;
    expect(summary).toContain("database, frames");
    expect(summary).toContain("snap-9");
    expect(summary).toContain(t("snapshots.feedbackReadOk"));
    expect(summary).not.toMatch(/key|token|secret/i);
  });

  it("shows the files this snapshot's write changed", async () => {
    state.snapshots = [{
      id: "snap-9",
      created: "2026-01-01",
      trigger: "before-write",
      touched: ["master.sqlite"],
    }];
    postJSON.mockResolvedValue(plan);
    await openSnapshotPlan("snap-9");
    expect(document.getElementById("snapshot-touched")?.textContent).toBe(
      t("snapshots.whatChanged", { files: "master.sqlite" }),
    );
  });

  it("paints the dry-run plan fields and blocks confirm when restore is refused", async () => {
    postJSON.mockResolvedValue(plan);
    await openSnapshotPlan("snap-9");
    const text = document.getElementById("snapshot-plan")?.textContent ?? "";
    expect(text).toContain("Kept 0 crates and 0 tracks you added after this backup");
    expect(document.getElementById("snapshot-kept-undatable")).toBeNull();
    expect(document.getElementById("snapshot-kept-cues")).toBeNull();
    expect(text).toContain("Crates added: 1. House");
    expect(text).toContain("Crates changed: 1. House");
    expect(text).toContain("House: tracks added track.mp3. tracks removed other.mp3");
    expect(text).toContain("Crates registered so Serato keeps them: none");
    expect(text).toContain("Crates skipped: none");
    expect(text).toContain("Tracks added: 1. Music/a.mp3");
    expect(text).toContain("Cue changes: 1 file");
    expect(text).toContain("a.mp3");
    expect(text).toContain("0:01.500 Drop");
    expect(text).toContain("0:08.000 Break");
    expect(document.querySelector(".cue-diff")?.getAttribute("aria-label")).toBe(
      "Cue point 1: 0:01.500 Drop → 0:08.000 Break",
    );

    postJSON.mockResolvedValue({
      ...plan,
      crates_registered: [{ name: "Café", path: "Subcrates/House%%Café.crate" }],
    });
    await openSnapshotPlan("snap-9");
    expect(document.getElementById("snapshot-plan")?.textContent).toContain(
      "Crates registered so Serato keeps them: 1. Café",
    );

    const skipped = "Crates were not registered. This library has no Serato Library space, so Serato may remove those crate files the next time it opens.";
    postJSON.mockResolvedValue({
      ...plan,
      registration_warning: skipped,
      registration_warning_code: "registration_no_space",
    });
    await openSnapshotPlan("snap-9");
    expect(document.getElementById("snapshot-plan")?.textContent).toContain(skipped);
    setLocale("es");
    repaintSnapshotPlan();
    expect(document.getElementById("snapshot-plan")?.textContent).toContain(
      "Las cajas no se registraron. Esta biblioteca no tiene el espacio Serato Library",
    );
    setLocale("en");
    repaintSnapshotPlan();
    expect(text).toContain("Cue changes: 1 file");
    expect(text).toContain("Grid changes: 1 file");
    expect(text).toContain("Deleted crates: 1. Old");
    expect(text).toContain("Deleted tracks: none");
    expect(document.getElementById("snapshot-block")?.textContent).toBe("Nothing has been changed.");
    expect((document.getElementById("snapshot-confirm") as HTMLButtonElement).disabled).toBe(false);

    postJSON.mockResolvedValue({ ...plan, restore_blocked: "Quit Serato before restoring." });
    await openSnapshotPlan("snap-9");
    expect(document.getElementById("snapshot-block")?.textContent).toBe("Quit Serato before restoring.");
    expect((document.getElementById("snapshot-confirm") as HTMLButtonElement).disabled).toBe(true);
    expect((document.getElementById("snapshot-exact") as HTMLButtonElement).disabled).toBe(true);
  });

  it("names later crates from counts and posts exact rewind only from that button", async () => {
    const serverCue = "Cue edits were not kept. No preimage for that edit.";
    postJSON.mockResolvedValue({
      ...plan,
      kept_crates: 1,
      kept_tracks: 0,
      kept_undatable: true,
      kept_cues: serverCue,
      kept_note: "server kept note",
    });
    await openSnapshotPlan("snap-9");
    const kept = document.getElementById("snapshot-kept")?.textContent ?? "";
    expect(kept).toBe("Kept 1 crate and 0 tracks you added after this backup");
    expect(document.getElementById("snapshot-kept-undatable")?.textContent).toBe("kept, could not tell");
    expect(document.getElementById("snapshot-kept-cues")?.textContent).toBe(t("snapshots.cueNotKept"));
    expect(document.getElementById("snapshot-plan")?.textContent).not.toContain("server kept note");
    expect(document.getElementById("snapshot-exact")?.dataset.tooltip).toBe(
      "Exact rewind removes 1 crate and 0 tracks added after this backup",
    );
    expect(document.getElementById("snapshot-confirm")?.dataset.tooltip).toContain("keep crates and tracks");

    setLocale("es");
    repaintSnapshotPlan();
    expect(document.getElementById("snapshot-kept")?.textContent).toBe(
      "Se conservan 1 caja y 0 pistas que añadiste después de esta copia",
    );
    expect(document.getElementById("snapshot-kept-undatable")?.textContent).toBe("conservado, no se pudo saber");
    expect(document.getElementById("snapshot-kept-cues")?.textContent).toBe(
      "Los cambios de cues no se conservaron. No hay una imagen previa de ese cambio.",
    );
    setLocale("en");
    repaintSnapshotPlan();

    postJSON.mockClear();
    postJSON.mockResolvedValue(restoreJob);
    document.getElementById("snapshot-exact")?.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/jobs", {
        kind: "snapshot_restore",
        id: "snap-9",
        confirm: true,
        parts: ["database", "drives", "frames"],
        restore_mode: "exact",
        exact_confirm: true,
      });
    });
  });

  it("builds keep sentences from counts in both languages", () => {
    expect(keptLaterLine(undefined, undefined)).toBe(
      "Kept 0 crates and 0 tracks you added after this backup",
    );
    expect(keptLaterLine(1, 0)).toBe("Kept 1 crate and 0 tracks you added after this backup");
    expect(exactRewindLine(1, 0)).toBe(
      "Exact rewind removes 1 crate and 0 tracks added after this backup",
    );
    expect(keptLaterLine(Number.NaN, 2)).toBe(
      "Kept 0 crates and 2 tracks you added after this backup",
    );
    setLocale("es");
    expect(keptLaterLine(1, 0)).toBe(
      "Se conservan 1 caja y 0 pistas que añadiste después de esta copia",
    );
    expect(exactRewindLine(3, 41)).toBe(
      "El retroceso exacto quita 3 cajas y 41 pistas añadidos después de esta copia",
    );
    expect(overlapLine(undefined, 2)).toBe("");
    expect(overlapLine(1, Number.NaN)).toBe("");
    expect(overlapLine(1, 1)).toBe("1 de 1 pista de la copia está en esta biblioteca");
    setLocale("en");
    expect(overlapLine(1, 1)).toBe("1 of 1 snapshot track is in this library");
    expect(overlapLine(0, 0)).toBe("0 of 0 snapshot tracks are in this library");
    expect(overlapLine(2, 4810)).toBe("2 of 4,810 snapshot tracks are in this library");
  });

  it("stops a backup with no shared tracks until the box is checked", async () => {
    postJSON.mockResolvedValue({
      ...plan,
      overlap_matched: 0,
      overlap_total: 4,
      overlap_level: "none",
      overlap_note: "SERVER NOTE",
    });
    await openSnapshotPlan("snap-9");
    expect(document.getElementById("snapshot-overlap-foreign")?.textContent).toBe(
      "This backup looks like it's from a different library or drive",
    );
    expect(document.getElementById("snapshot-overlap-count")?.textContent).toBe(
      "0 of 4 snapshot tracks are in this library",
    );
    expect(document.getElementById("snapshot-plan")?.textContent).not.toContain("SERVER NOTE");
    const exact = document.getElementById("snapshot-exact") as HTMLButtonElement;
    const confirm = document.getElementById("snapshot-confirm") as HTMLButtonElement;
    expect(exact.disabled).toBe(true);
    expect(confirm.disabled).toBe(true);

    (document.getElementById("snapshot-overlap") as HTMLInputElement).click();
    await drainReactScheduler();
    expect(exact.disabled).toBe(false);
    expect(confirm.disabled).toBe(false);

    postJSON.mockClear();
    postJSON.mockResolvedValue(restoreJob);
    confirm.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/jobs", {
        kind: "snapshot_restore",
        id: "snap-9",
        confirm: true,
        parts: ["database", "drives", "frames"],
        overlap_confirm: true,
      });
    });
    await vi.waitFor(() => {
      const snap = getSnapshotsState();
      expect(snap.confirming).toBe(false);
      expect(snap.planOpen).toBe(false);
    });

    postJSON.mockClear();
    postJSON.mockResolvedValue({
      ...plan,
      overlap_matched: 0,
      overlap_total: 4,
      overlap_level: "none",
      overlap_note: "SERVER NOTE",
    });
    await openSnapshotPlan("snap-9");
    expect((document.getElementById("snapshot-exact") as HTMLButtonElement).disabled).toBe(true);
    (document.getElementById("snapshot-overlap") as HTMLInputElement).click();
    await vi.waitFor(() => {
      expect((document.getElementById("snapshot-exact") as HTMLButtonElement).disabled).toBe(false);
    });
    document.getElementById("snapshot-exact")?.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/jobs", {
        kind: "snapshot_restore",
        id: "snap-9",
        confirm: true,
        parts: ["database", "drives", "frames"],
        restore_mode: "exact",
        exact_confirm: true,
        overlap_confirm: true,
      });
    });
  });

  it("names a small overlap and does not ask for a second confirm", async () => {
    postJSON.mockResolvedValue({
      ...plan,
      overlap_matched: 2,
      overlap_total: 4810,
      overlap_level: "low",
      overlap_note: "2 of 4810 snapshot tracks are in this library",
    });
    await openSnapshotPlan("snap-9");
    const count = document.getElementById("snapshot-overlap-count");
    expect(count?.getAttribute("role")).toBe("status");
    expect(count?.textContent).toBe("2 of 4,810 snapshot tracks are in this library");
    expect(document.getElementById("snapshot-overlap")).toBeNull();
    expect(document.getElementById("snapshot-plan")?.textContent).not.toContain(
      "2 of 4810 snapshot tracks are in this library",
    );
    expect((document.getElementById("snapshot-confirm") as HTMLButtonElement).disabled).toBe(false);

    postJSON.mockClear();
    postJSON.mockResolvedValue(restoreJob);
    document.getElementById("snapshot-confirm")?.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/jobs", {
        kind: "snapshot_restore",
        id: "snap-9",
        confirm: true,
        parts: ["database", "drives", "frames"],
      });
    });
  });

  it("translates an unknown Serato version on the snapshot note and the plan", async () => {
    state.snapshotLoading = false;
    state.snapshotError = "";
    state.snapshots = [];
    state.writeBlock = "Serato version is unknown (build 9.9).";
    state.writeBlockCode = "serato_version_unknown";
    state.writeBlockParams = { build: "9.9" };
    renderSnapshots();
    expect(document.getElementById("snapshots-block")?.textContent).toContain("build 9.9");
    setLocale("es");
    renderSnapshots();
    expect(document.getElementById("snapshots-block")?.textContent).toContain("compilación 9.9");

    postJSON.mockResolvedValue({
      ...plan,
      restore_blocked: "Serato version is unknown (build 9.9).",
      restore_blocked_code: "serato_version_unknown",
      restore_blocked_params: { build: "9.9" },
    });
    await openSnapshotPlan("snap-9");
    expect(document.getElementById("snapshot-block")?.textContent).toContain("compilación 9.9");
    expect((document.getElementById("snapshot-confirm") as HTMLButtonElement).disabled).toBe(true);
    setLocale("en");
    repaintSnapshotPlan();
    expect(document.getElementById("snapshot-block")?.textContent).toContain("build 9.9");
  });

  it("repaints the open plan and the list message in Spanish", async () => {
    const many = { ...plan, crates: { ...plan.crates, added: Array.from({ length: 10 }, (_, index) => ({ name: `C${index}` })) } };
    postJSON.mockResolvedValue(many);
    await openSnapshotPlan("snap-9");
    let text = document.getElementById("snapshot-plan")?.textContent ?? "";
    expect(text).toContain("Crates added: 10. C0, C1, C2, C3, C4, C5, C6, C7, and 2 more");
    setLocale("es");
    try {
      repaintSnapshotPlan();
      text = document.getElementById("snapshot-plan")?.textContent ?? "";
      expect(text).toContain("Cajas añadidas: 10. C0, C1, C2, C3, C4, C5, C6, C7 y 2 más");
    expect(text).toContain("Cajas registradas para que Serato las conserve: ninguno");
      expect(text).toContain("Cambios de cues: 1 archivo");
      expect(text).toContain("a.mp3");
      expect(text).toContain("Pistas eliminadas: ninguno");
      expect(document.getElementById("snapshot-block")?.textContent).toBe("No se ha cambiado nada.");
      state.snapshotMessage = "snapshots.saved";
      state.snapshotLoading = false;
      state.snapshotError = "";
      state.snapshots = [];
      renderSnapshots();
      expect(document.getElementById("snapshots-status")?.textContent).toBe("Copia guardada.");
    } finally {
      setLocale("en");
    }
  });

  it("lists tracks added and removed inside a changed crate", async () => {
    expect(crateContentsText({
      name: "House",
      tracks_added: ["track.mp3"],
      tracks_removed: ["other.mp3"],
    })).toBe("House: tracks added track.mp3. tracks removed other.mp3");
    expect(crateContentsText({
      name: "House",
      tracks_added: Array.from({ length: 10 }, (_, index) => `t${index}.mp3`),
    })).toBe("House: tracks added t0.mp3, t1.mp3, t2.mp3, t3.mp3, t4.mp3, t5.mp3, t6.mp3, t7.mp3, and 2 more");
    expect(crateContentsText({ name: "House" })).toBe("House");

    postJSON.mockResolvedValue(plan);
    await openSnapshotPlan("snap-9");
    expect(document.getElementById("snapshot-plan")?.textContent).toContain(
      "House: tracks added track.mp3. tracks removed other.mp3",
    );
    setLocale("es");
    try {
      repaintSnapshotPlan();
      expect(document.getElementById("snapshot-plan")?.textContent).toContain(
        "House: pistas añadidas track.mp3. pistas quitadas other.mp3",
      );
    } finally {
      setLocale("en");
    }
  });

  it("lists the file only when cue slots did not change", async () => {
    postJSON.mockResolvedValue({
      ...plan,
      cues: [{
        path: "Music/same.mp3",
        before: { cues: [{ index: 0, start_ms: 1500, name: "Drop" }] },
        after: { cues: [{ index: 0, start_ms: 1500, name: "Drop" }] },
      }],
    });
    await openSnapshotPlan("snap-9");
    const text = document.getElementById("snapshot-plan")?.textContent ?? "";
    expect(text).toContain("Cue changes: 1 file");
    expect(text).toContain("same.mp3");
    expect(document.querySelector(".cue-diff")).toBeNull();
  });

  it("copies drive crates and keeps the tooltip different from the button name", async () => {
    applyStatic(document);
    applyStaticTooltips();
    const button = document.getElementById("snapshots-drives");
    expect(button?.getAttribute("aria-label")).toBe("Back up drive crates");
    expect(button?.getAttribute("data-tooltip")).toBe(t("tooltip.backupDrives"));
    expect(button?.getAttribute("data-tooltip")).not.toBe(button?.getAttribute("aria-label"));
    expect(button?.getAttribute("data-tooltip")).not.toBe(t("snapshots.backupDrives"));

    postJSON.mockResolvedValue({
      ok: true,
      created: true,
      drive_backup: {
        verified: true,
        folder: "serato-web-1",
        drives: [
          { label: "Music", status: "copied", present: true },
          { label: "OLD", status: "absent", present: false },
          { label: "LOCK", status: "read-only", present: true },
        ],
      },
    });
    await backupDriveCrates();
    expect(postJSON).toHaveBeenCalledWith("/api/snapshots", { action: "backup-drives" });
    const note = document.getElementById("snapshots-drives-note")?.textContent ?? "";
    expect(note).toContain("Copied: Music.");
    expect(note).toContain("Unplugged, not copied: OLD.");
    expect(note).toContain("Skipped: LOCK (read-only).");
    expect(document.getElementById("snapshots-status")?.textContent).toBe(t("snapshots.drivesSaved"));

    setLocale("es");
    try {
      renderSnapshots();
      const spanish = document.getElementById("snapshots-drives-note")?.textContent ?? "";
      expect(spanish).toContain("Copiadas: Music.");
      expect(spanish).toContain("Desconectadas, sin copiar: OLD.");
      expect(spanish).toContain("LOCK (solo lectura)");
      expect(spanish).not.toContain("Unplugged");
    } finally {
      setLocale("en");
    }
  });

  it("shows a failed rollback and does not call the restore a success", async () => {
    postJSON.mockRejectedValue(new Error("Restore failed and snapshot abc could not be put back either."));
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (String(url).includes("/api/operations")) {
        return new Response(JSON.stringify({
          operations: [{
            time: "2026-11-01T12:00:00Z",
            action: "restore",
            target: "snap-9",
            result: "rollback_failed",
            verified: false,
            rolled_back: false,
            snapshot_before: "before-1",
            snapshot_after: null,
          }],
        }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return snapshotResponse();
    }));
    applyStaticTooltips();
    await confirmSnapshotRestore();
    expect(state.snapshotMessage).toBe("");
    expect(document.getElementById("snapshot-status")?.textContent).toContain("could not be put back");
    expect(document.getElementById("snapshot-status")?.textContent).not.toContain("Restore finished");
    const alert = document.getElementById("operations-alert");
    expect(alert?.hidden).toBe(false);
    expect(alert?.textContent).toContain("could not be put back");
    expect(document.getElementById("operations-list")?.textContent).toContain("Could not put back");
    expect(document.getElementById("operations-list")?.textContent).toContain("Before before-1");
    expect(document.getElementById("operations-list")?.textContent).not.toContain("Unknown time");
    expect(document.getElementById("operations-refresh")?.getAttribute("data-tooltip")).toContain("operation log");
    expect(document.getElementById("operations-list")?.getAttribute("data-tooltip")).toContain("Operation log");
  });

  it("lists one checked restore in Spanish", () => {
    state.operations = [{
      time: "2026-11-01T12:00:00Z",
      action: "restore",
      target: "snap-9",
      result: "verified",
      verified: true,
      rolled_back: false,
      snapshot_before: "before-1",
      snapshot_after: "snap-9",
    }];
    state.operationsLoading = false;
    state.operationsError = "";
    setLocale("es");
    try {
      renderOperations();
      const text = document.getElementById("operations-list")?.textContent ?? "";
      expect(text).toContain("Restaurar");
      expect(text).toContain("snap-9");
      expect(text).toContain("Comprobado");
      expect(text).toContain("Antes before-1");
      expect(text).not.toContain("Hora desconocida");
      expect(document.getElementById("operations-alert")?.hidden).toBe(true);
    } finally {
      setLocale("en");
    }
  });

  it("names a drive with no label from its own string", async () => {
    state.snapshotLoading = false;
    state.snapshotError = "";
    state.snapshots = [];
    postJSON.mockResolvedValue({
      ok: true,
      created: true,
      drive_backup: {
        verified: true,
        folder: "serato-web-1",
        drives: [
          { status: "copied", drive_id: "dev-gig", present: true },
          { status: "permission", present: true },
        ],
      },
    });
    await backupDriveCrates();
    const note = document.getElementById("snapshots-drives-note")?.textContent ?? "";
    expect(note).toContain("Copied: dev-gig.");
    expect(note).toContain(`${t("snapshots.unknownDrive")} (no permission)`);
    expect(note).not.toContain(t("snapshots.unknownTime"));
    setLocale("es");
    try {
      renderSnapshots();
      const spanish = document.getElementById("snapshots-drives-note")?.textContent ?? "";
      expect(spanish).toContain(`${t("snapshots.unknownDrive")} (sin permiso)`);
      expect(spanish).not.toContain("Unknown time");
      expect(spanish).not.toContain("Hora desconocida");
    } finally {
      setLocale("en");
    }
  });

  it("shows a disk-space refusal on the drive line", async () => {
    state.snapshotLoading = false;
    state.snapshotError = "";
    state.snapshots = [];
    postJSON.mockRejectedValue(new Error(t("error.backup_no_space")));
    await backupDriveCrates();
    expect(document.getElementById("snapshots-drives-note")?.textContent).toBe(t("error.backup_no_space"));
    expect(document.getElementById("snapshots-list")?.textContent).toContain("No backups yet");
  });

  it("does not repaint a closed plan dialog", async () => {
    postJSON.mockResolvedValue(plan);
    await openSnapshotPlan("snap-9");
    closePlan();
    document.getElementById("snapshot-plan")?.replaceChildren();
    repaintSnapshotPlan();
    expect(document.getElementById("snapshot-plan")?.textContent ?? "").toBe("");
  });
});
