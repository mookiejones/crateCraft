/**
 * Snapshots view renders from one React snapshots context.
 */

import { createElement } from "react";
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const postJSON = vi.hoisted(() => vi.fn());
const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../../lib/api", async () => {
  const actual = await vi.importActual<typeof import("../../lib/api")>("../../lib/api");
  return { ...actual, postJSON };
});

vi.mock("../../lib/ui/shared-dialog", async () => {
  const actual = await vi.importActual<typeof import("../../lib/ui/shared-dialog")>(
    "../../lib/ui/shared-dialog",
  );
  return { ...actual, openConfirm };
});

import { AppProviders } from "../../app/providers";
import { t } from "../../lib/i18n";
import { loadSnapshots, setIncludeSecrets, setRestoreHome, unmountSnapshots } from "../../lib/snapshots/restore";
import { state } from "../../lib/state";
import { drainReactScheduler, installPage } from "../test-page";
import { SnapshotsPanel } from "../../pages/SnapshotsPanel";
import { RestoreDialog } from "../../pages/RestoreDialog";

function headerFields(root: ParentNode): string[] {
  return [...root.querySelectorAll<HTMLElement>("#snapshots-list .MuiDataGrid-columnHeader")]
    .map((node) => node.getAttribute("data-field") ?? "");
}

function snapshotResponse(): Response {
  return new Response(JSON.stringify({
    snapshots: state.snapshots,
    pending_undo: null,
    write_block: "",
    serato_running: false,
  }), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("SnapshotsPanel context", () => {
  let panelRoot: Root | null = null;

  beforeEach(() => {
    installPage();
    postJSON.mockReset();
    openConfirm.mockReset();
    openConfirm.mockResolvedValue(false);
    setIncludeSecrets(false);
    setRestoreHome(null);
    vi.stubGlobal("fetch", vi.fn(async () => snapshotResponse()));
    state.snapshotLoading = false;
    state.snapshotError = "";
    state.snapshotMessage = "";
    state.snapshotUndo = null;
    state.writeBlock = "";
    state.writeBlockCode = "";
    state.writeBlockParams = null;
    state.driveBackup = null;
    state.operations = [];
    state.operationsLoading = false;
    state.operationsError = "";
    state.trash = [];
    state.snapshots = [
      {
        id: "snap-1",
        created: "2026-01-01 12:00",
        trigger: "manual",
        serato_version: "4.0.10",
        serato_build: "4010213",
        reason: "Safety copy",
        integrity: "ok",
      },
    ];
  });

  afterEach(async () => {
    try {
      panelRoot?.unmount();
    } catch {
      // installPage already dropped the host.
    }
    panelRoot = null;
    unmountSnapshots();
    await drainReactScheduler();
    await drainReactScheduler();
  });

  it("renders a Data Grid of when, size, and status with Restore as a row action", () => {
    const host = document.createElement("div");
    document.body.append(host);
    panelRoot = createRoot(host);
    flushSync(() => {
      panelRoot!.render(createElement(AppProviders, { children: createElement(SnapshotsPanel) }));
    });
    expect(host.querySelector("#snapshots-list .MuiDataGrid-root")).not.toBeNull();
    expect(headerFields(host)).toEqual(["created", "size", "status", "label", "restore"]);
    expect(host.querySelector("#snapshots-same-drive")?.textContent).toBe(t("snapshots.sameDrive"));
    expect(host.querySelector("#snapshots-list")?.textContent).toContain("2026-01-01 12:00");
    expect(host.querySelector("#snapshots-list")?.textContent).toContain("manual");
    expect(host.querySelector("#snapshots-list")?.textContent).toContain(t("snapshots.sizeUnknown"));
    expect(host.querySelector("#snapshots-list")?.textContent).toContain(t("snapshots.statusOk"));
    expect(
      host.querySelector<HTMLButtonElement>('#snapshots-list .MuiDataGrid-cell[data-field="restore"] button')?.textContent,
    ).toBe(t("snapshots.reviewRestore"));
    const prune = host.querySelector<HTMLButtonElement>('#snapshots-list [data-action="prune"]');
    expect(prune?.textContent).toBe(t("snapshots.prune"));
    expect(prune?.getAttribute("data-tooltip")).toBe(t("tooltip.pruneSnapshot"));
    expect(host.querySelector("#snapshots-take")?.getAttribute("data-tooltip")).toBe(t("tooltip.snapshotsTake"));
    expect(host.querySelector("#music-mirror-heading")?.textContent).toBe(t("musicMirror.heading"));
    expect(host.querySelector("#laptop-sync-heading")?.textContent).toBe(t("laptopSync.heading"));
    expect(host.querySelector("#laptop-sync-preview-drive")?.getAttribute("data-tooltip")).not.toBe(
      host.querySelector("#laptop-sync-preview-drive")?.getAttribute("aria-label"),
    );
    expect(host.querySelector("#lan-stage-heading")?.textContent).toBe(t("lanStage.heading"));
    expect(host.querySelector("#lan-stage-listen")?.getAttribute("data-tooltip")).toBe(t("tooltip.lanStageListen"));
    expect(host.querySelector("#music-mirror-dest")).not.toBeNull();
    expect(host.querySelector("#snapshots-drives")?.getAttribute("data-tooltip")).not.toBe(
      host.querySelector("#snapshots-drives")?.getAttribute("aria-label"),
    );
    expect(host.querySelector("#operations-list")?.textContent).toContain(t("operations.empty"));
    expect(host.querySelector("#batch-heading")?.textContent).toBe(t("batch.heading"));
    expect(host.querySelector("#trash-held-heading")?.textContent).toBe(t("snapshots.trashHeading"));
    expect(host.querySelector("#trash-held")?.textContent).toContain(t("snapshots.trashEmpty"));
  });

  it("enables permanent remove only after the window and keeps tooltips on disabled buttons", () => {
    state.trash = [
      {
        id: "held-1",
        kind: "audio",
        name: "song.mp3",
        held_at: "2026-01-15T12:00:00+00:00",
        purge_at: "2026-01-22T12:00:00+00:00",
        purge_cancelled: false,
        status: "held",
        days_left: 7,
        label: "held",
      },
      {
        id: "due-1",
        kind: "snapshot",
        name: "snap-old",
        held_at: "2026-01-01T12:00:00+00:00",
        purge_at: "2026-01-08T12:00:00+00:00",
        purge_cancelled: false,
        status: "held",
        days_left: 0,
        label: "due",
      },
      {
        id: "stop-1",
        kind: "audio",
        name: "kept.mp3",
        held_at: "2026-01-15T12:00:00+00:00",
        purge_at: "2026-01-22T12:00:00+00:00",
        purge_cancelled: true,
        status: "held",
        days_left: 0,
        label: "cancelled",
      },
    ];
    const host = document.createElement("div");
    document.body.append(host);
    panelRoot = createRoot(host);
    flushSync(() => {
      panelRoot!.render(createElement(AppProviders, { children: createElement(SnapshotsPanel) }));
    });
    const restore = host.querySelector<HTMLButtonElement>("#trash-restore-held-1");
    const cancel = host.querySelector<HTMLButtonElement>("#trash-cancel-stop-1");
    const early = host.querySelector<HTMLButtonElement>("#trash-purge-held-1");
    const due = host.querySelector<HTMLButtonElement>("#trash-purge-due-1");
    expect(restore?.disabled).toBe(false);
    expect(cancel?.disabled).toBe(true);
    expect(early?.disabled).toBe(true);
    expect(due?.disabled).toBe(false);
    expect(restore?.parentElement?.getAttribute("data-tooltip")).toBe(t("tooltip.trashRestore"));
    expect(cancel?.parentElement?.getAttribute("data-tooltip")).toBe(t("tooltip.trashCancel"));
    expect(early?.parentElement?.getAttribute("data-tooltip")).toBe(t("tooltip.trashPurge"));
    expect(host.querySelector("#trash-held")?.textContent).toContain(t("snapshots.trashHeld", { days: 7 }));
    expect(host.querySelector("#trash-held")?.textContent).toContain(t("snapshots.trashDue"));
    expect(host.querySelector("#trash-held")?.textContent).toContain(t("snapshots.trashCancelled"));
  });

  it("posts create when Take a backup is pressed", async () => {
    postJSON.mockResolvedValue({ ok: true });
    const host = document.createElement("div");
    document.body.append(host);
    panelRoot = createRoot(host);
    flushSync(() => {
      panelRoot!.render(createElement(AppProviders, { children: createElement(SnapshotsPanel) }));
    });
    host.querySelector<HTMLButtonElement>("#snapshots-take")?.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/snapshots", {
        action: "create",
        include_secrets: false,
      });
    });
  });

  it("posts include_secrets when Save the saved key is checked", async () => {
    postJSON.mockResolvedValue({ ok: true });
    const host = document.createElement("div");
    document.body.append(host);
    panelRoot = createRoot(host);
    flushSync(() => {
      panelRoot!.render(createElement(AppProviders, { children: createElement(SnapshotsPanel) }));
    });
    host.querySelector<HTMLInputElement>("#snapshots-include-secrets")?.click();
    host.querySelector<HTMLButtonElement>("#snapshots-take")?.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/snapshots", {
        action: "create",
        include_secrets: true,
      });
    });
  });

  it("keeps restore confirm off when the plan is blocked and uses an MUI Dialog", async () => {
    postJSON.mockResolvedValue({ restore_blocked: "Quit Serato before restoring." });
    const host = document.createElement("div");
    document.body.append(host);
    panelRoot = createRoot(host);
    flushSync(() => {
      panelRoot!.render(createElement(AppProviders, {
        children: createElement("div", null, createElement(SnapshotsPanel), createElement(RestoreDialog)),
      }));
    });
    host.querySelector<HTMLButtonElement>('#snapshots-list .MuiDataGrid-cell[data-field="restore"] button')?.click();
    await vi.waitFor(() => {
      expect(document.querySelector(".MuiDialog-root")).not.toBeNull();
      expect(document.getElementById("snapshot-dialog")?.getAttribute("role")).toBe("dialog");
      expect(document.getElementById("snapshot-block")?.textContent).toBe("Quit Serato before restoring.");
      expect((document.getElementById("snapshot-confirm") as HTMLButtonElement).disabled).toBe(true);
    });
  });

  it("shows restore parts and the saved key only when that backup has one", async () => {
    postJSON.mockResolvedValue({
      dry_run: true,
      restore_blocked: null,
      crates: { added: [], removed: [], changed: [] },
    });
    const first = state.snapshots[0];
    if (!first) throw new Error("fixture row missing");
    state.snapshots = [{ ...first, contains_secrets: true }];
    const host = document.createElement("div");
    document.body.append(host);
    panelRoot = createRoot(host);
    flushSync(() => {
      panelRoot!.render(createElement(AppProviders, {
        children: createElement("div", null, createElement(SnapshotsPanel), createElement(RestoreDialog)),
      }));
    });
    host.querySelector<HTMLButtonElement>('#snapshots-list .MuiDataGrid-cell[data-field="restore"] button')?.click();
    await vi.waitFor(() => {
      expect(document.getElementById("restore-part-database")).not.toBeNull();
      expect(document.getElementById("restore-part-secrets")).not.toBeNull();
    });
    const database = document.getElementById("restore-part-database") as HTMLInputElement;
    const drives = document.getElementById("restore-part-drives") as HTMLInputElement;
    const frames = document.getElementById("restore-part-frames") as HTMLInputElement;
    const secrets = document.getElementById("restore-part-secrets") as HTMLInputElement;
    expect(database.checked).toBe(true);
    expect(drives.checked).toBe(true);
    expect(frames.checked).toBe(true);
    expect(secrets.checked).toBe(false);
    expect(database.getAttribute("data-tooltip")).toBe(t("tooltip.restorePartDatabase"));
    expect(secrets.getAttribute("data-tooltip")).toBe(t("tooltip.restorePartSecrets"));
    database.click();
    drives.click();
    frames.click();
    await vi.waitFor(() => {
      expect((document.getElementById("snapshot-confirm") as HTMLButtonElement).disabled).toBe(true);
      expect(document.getElementById("snapshot-status")?.textContent).toBe("");
    });
  });

  it("shows the write-block reason on the panel", () => {
    state.writeBlock = "Quit Serato before restoring.";
    const host = document.createElement("div");
    document.body.append(host);
    panelRoot = createRoot(host);
    flushSync(() => {
      panelRoot!.render(createElement(AppProviders, { children: createElement(SnapshotsPanel) }));
    });
    const block = host.querySelector("#snapshots-block");
    expect(block?.textContent).toBe("Quit Serato before restoring.");
    expect(block instanceof HTMLElement && block.hidden).toBe(false);
  });

  it("shows the backup home and posts restore-crate only after confirm", async () => {
    const home = {
      safe_until: "2026-01-01 12:00",
      empty: false,
      files_restored: false,
      strip: [{
        id: "snap-1",
        created: "2026-01-01 12:00",
        change: 1,
        deleted: true,
        crates: 2,
      }],
      deleted: [{
        snapshot_id: "snap-1",
        disappeared: "2026-01-02 12:00",
        after_newest: false,
        name: "Friday",
        path: "container/10",
        drive_id: "library",
        source: "database",
        tracks: ["Music/same-a.mp3"],
        restore_name: "Friday",
      }],
    };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
      snapshots: state.snapshots,
      pending_undo: null,
      write_block: "",
      serato_running: false,
      home,
      operations: [],
    }), { status: 200, headers: { "Content-Type": "application/json" } })));
    let release: (value: boolean) => void = () => {};
    const gate = new Promise<boolean>((resolve) => {
      release = resolve;
    });
    openConfirm.mockReturnValue(gate);
    await loadSnapshots();
    const host = document.createElement("div");
    document.body.append(host);
    panelRoot = createRoot(host);
    flushSync(() => {
      panelRoot!.render(createElement(AppProviders, { children: createElement(SnapshotsPanel) }));
    });
    expect(host.querySelector("#restore-safe-until")?.textContent).toBe(
      t("snapshots.safeUntil", { time: "2026-01-01 12:00" }),
    );
    expect(host.querySelector("#restore-files-note")?.textContent).toBe(t("snapshots.filesNotRestored"));
    expect(host.querySelector(".snapshot-strip-bar")?.getAttribute("data-deleted")).toBe("true");
    expect(host.querySelector("#snapshot-strip")?.getAttribute("data-tooltip")).toBe(t("tooltip.snapshotStrip"));
    const button = host.querySelector<HTMLButtonElement>("#restore-crate-container-10");
    expect(button?.getAttribute("data-tooltip")).toBe(t("tooltip.restoreCrate"));
    button?.click();
    await vi.waitFor(() => {
      expect(openConfirm).toHaveBeenCalledTimes(1);
    });
    release(false);
    await gate;
    await Promise.resolve();
    expect(postJSON.mock.calls.some((call) => {
      const body = call[1] as { action?: string } | undefined;
      return body?.action === "restore-crate";
    })).toBe(false);
    openConfirm.mockResolvedValue(true);
    postJSON.mockResolvedValue({ ok: true });
    button?.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/snapshots", {
        action: "restore-crate",
        snapshot_id: "snap-1",
        path: "container/10",
        confirm: true,
      });
    });
  });
});
