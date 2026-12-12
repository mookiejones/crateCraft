/**
 * Hold, label, and compare on the Backups snapshot list.
 *
 * Hold and release preview before confirm. Compare posts only for two
 * different rows. A blank label is a clear, not a cancel.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const postJSON = vi.hoisted(() => vi.fn());
const openConfirm = vi.hoisted(() => vi.fn());
const openCratePrompt = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async () => {
  const actual = await vi.importActual<typeof import("../lib/api")>("../lib/api");
  return { ...actual, postJSON };
});

vi.mock("../lib/ui/shared-dialog", async () => {
  const actual = await vi.importActual<typeof import("../lib/ui/shared-dialog")>(
    "../lib/ui/shared-dialog",
  );
  return { ...actual, openConfirm, openCratePrompt };
});

import { t } from "../lib/i18n";
import { compareCrateCounts, snapshotStatusText } from "../lib/snapshots/restore-view";
import {
  compareSnapshot,
  holdSnapshot,
  labelSnapshot,
  pruneSnapshot,
  renderSnapshots,
  unmountSnapshots,
} from "../lib/snapshots/restore";
import { state } from "../lib/state";
import { drainReactScheduler, installPage } from "./test-page";

function snapshotResponse(): Response {
  return new Response(JSON.stringify({
    snapshots: state.snapshots,
    pending_undo: null,
    write_block: "",
    serato_running: false,
  }), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("snapshot hold", () => {
  beforeEach(() => {
    installPage();
    state.snapshots = [
      {
        id: "held-1",
        created: "2026-01-02 09:00",
        trigger: "manual",
        serato_version: "4.0.10",
        serato_build: "4010213",
        reason: "Before the gig",
        integrity: "ok",
        label: "Friday",
        held: true,
      },
      {
        id: "open-1",
        created: "2026-01-01 12:00",
        trigger: "manual",
        serato_version: "4.0.10",
        serato_build: "4010213",
        reason: "Safety copy",
        integrity: "ok",
      },
    ];
    state.snapshotLoading = false;
    state.snapshotError = "";
    state.snapshotMessage = "";
    state.snapshotUndo = null;
    state.trash = [];
    state.operations = [];
    postJSON.mockReset();
    postJSON.mockResolvedValue({ ok: true, preview: true });
    openConfirm.mockReset();
    openConfirm.mockResolvedValue(true);
    openCratePrompt.mockReset();
    openCratePrompt.mockResolvedValue(null);
    vi.stubGlobal("fetch", vi.fn(async () => snapshotResponse()));
  });

  afterEach(async () => {
    postJSON.mockResolvedValue({
      crates: { added: [], removed: [], changed: [] },
      dry_run: true,
      changed: false,
    });
    await compareSnapshot("__arm");
    await compareSnapshot("__other");
    unmountSnapshots();
    await drainReactScheduler();
  });

  it("counts crates and names a held row", () => {
    expect(compareCrateCounts({})).toEqual({ added: 0, removed: 0, changed: 0 });
    expect(compareCrateCounts({ crates: { added: [{ name: "Friday" }] } })).toEqual({
      added: 1,
      removed: 0,
      changed: 0,
    });
    expect(compareCrateCounts({
      crates: { added: [{ name: "Friday" }], removed: [], changed: [{ name: "House" }, { name: "Warmup" }] },
    })).toEqual({ added: 1, removed: 0, changed: 2 });
    const held = state.snapshots[0];
    const open = state.snapshots[1];
    if (!held || !open) throw new Error("fixture rows missing");
    expect(snapshotStatusText(held)).toContain(t("snapshots.held"));
    expect(snapshotStatusText(open)).not.toContain(t("snapshots.held"));
    expect(snapshotStatusText({ ...held, contains_secrets: true })).toContain(t("snapshots.includesKey"));
    expect(snapshotStatusText(open)).not.toContain(t("snapshots.includesKey"));
  });

  it("shows the label, Hold or Release, and the same-drive line", () => {
    renderSnapshots();
    const host = document.getElementById("snapshots-panel");
    expect(host?.querySelector("#snapshots-same-drive")?.textContent).toBe(t("snapshots.sameDrive"));
    expect(host?.querySelector("#snapshots-same-drive")?.getAttribute("data-tooltip")).toBe(
      t("tooltip.snapshotsSameDrive"),
    );
    expect(host?.querySelector('.MuiDataGrid-cell[data-field="label"]')?.textContent).toContain("Friday");
    const release = host?.querySelector<HTMLButtonElement>('[data-action="release"]');
    const hold = host?.querySelector<HTMLButtonElement>('[data-action="hold"]');
    expect(release?.textContent).toBe(t("snapshots.release"));
    expect(release?.getAttribute("aria-label")).toBe(t("snapshots.release"));
    expect(release?.getAttribute("data-tooltip")).toBe(t("tooltip.snapshotRelease"));
    expect(hold?.textContent).toBe(t("snapshots.hold"));
    expect(hold?.getAttribute("data-tooltip")).toBe(t("tooltip.snapshotHold"));
    expect(host?.querySelector('[data-action="label"]')?.getAttribute("data-tooltip")).toBe(
      t("tooltip.snapshotLabel"),
    );
    expect(host?.querySelector('[data-action="compare"]')?.textContent).toBe(t("snapshots.compare"));
    expect(host?.textContent).toContain(t("snapshots.held"));
  });

  it("previews a hold and writes only after confirm", async () => {
    postJSON.mockResolvedValueOnce({ ok: true, preview: true, held: true }).mockResolvedValueOnce({ ok: true });
    await holdSnapshot("open-1", false);
    expect(postJSON).toHaveBeenNthCalledWith(1, "/api/snapshots", {
      action: "hold",
      id: "open-1",
      held: true,
    });
    expect(openConfirm).toHaveBeenCalledWith({
      title: t("snapshots.holdTitle"),
      message: t("snapshots.holdMessage"),
      confirmLabel: t("snapshots.hold"),
    });
    expect(postJSON).toHaveBeenNthCalledWith(2, "/api/snapshots", {
      action: "hold",
      id: "open-1",
      held: true,
      confirm: true,
    });
    expect(state.snapshotMessage).toBe("snapshots.heldSaved");
  });

  it("asks to release a held backup and skips the write when confirm is cancelled", async () => {
    openConfirm.mockResolvedValue(false);
    await holdSnapshot("held-1", true);
    expect(openConfirm).toHaveBeenCalledWith({
      title: t("snapshots.releaseTitle"),
      message: t("snapshots.releaseMessage"),
      confirmLabel: t("snapshots.release"),
    });
    expect(postJSON).toHaveBeenCalledTimes(1);
    expect(postJSON).toHaveBeenCalledWith("/api/snapshots", {
      action: "hold",
      id: "held-1",
      held: false,
    });
    expect(state.snapshotMessage).toBe("");
  });

  it("leaves a refused hold on the status line", async () => {
    renderSnapshots();
    postJSON.mockResolvedValue({
      ok: false,
      error: "This backup is held. Release the hold before pruning it.",
      code: "snapshot_held",
    });
    await holdSnapshot("held-1", true);
    expect(openConfirm).not.toHaveBeenCalled();
    expect(document.getElementById("snapshots-status")?.textContent).toBe(t("error.snapshot_held"));
  });

  it("shows the held prune refusal in the active language", async () => {
    renderSnapshots();
    postJSON.mockResolvedValue({
      ok: false,
      preview: true,
      error: "This backup is held. Release the hold before pruning it.",
      code: "snapshot_held",
    });
    await pruneSnapshot("held-1");
    expect(openConfirm).not.toHaveBeenCalled();
    expect(document.getElementById("snapshots-status")?.textContent).toBe(t("error.snapshot_held"));
  });

  it("clears a label when the field is blank and skips a cancel", async () => {
    openCratePrompt.mockResolvedValueOnce(null);
    await labelSnapshot("held-1", "Friday");
    expect(postJSON).not.toHaveBeenCalled();

    openCratePrompt.mockResolvedValueOnce("");
    postJSON.mockResolvedValueOnce({ ok: true });
    await labelSnapshot("held-1", "Friday");
    expect(postJSON).toHaveBeenCalledWith("/api/snapshots", {
      action: "label",
      id: "held-1",
      label: "",
    });
    expect(state.snapshotMessage).toBe("snapshots.labelSaved");
  });

  it("compares two different backups and refuses the same row twice", async () => {
    renderSnapshots();
    await compareSnapshot("held-1");
    expect(postJSON).not.toHaveBeenCalled();
    expect(document.getElementById("snapshots-status")?.textContent).toBe(t("snapshots.comparePick"));

    await compareSnapshot("held-1");
    expect(postJSON).not.toHaveBeenCalled();
    expect(document.getElementById("snapshots-status")?.textContent).toBe(t("snapshots.compareSame"));

    postJSON.mockResolvedValueOnce({
      crates: { added: [{ name: "Friday" }], removed: [{ name: "Old" }], changed: [] },
      dry_run: true,
      changed: false,
    });
    await compareSnapshot("open-1");
    expect(postJSON).toHaveBeenCalledWith("/api/snapshots", {
      action: "compare",
      id: "held-1",
      other: "open-1",
    });
    expect(document.getElementById("snapshots-status")?.textContent).toBe(
      t("snapshots.compareResult", { added: 1, removed: 1, changed: 0 }),
    );
  });
});
