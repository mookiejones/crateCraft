/**
 * Checkpoint controls on Backups post only from a click.
 */

import { createElement } from "react";
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const postJSON = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async () => {
  const actual = await vi.importActual<typeof import("../lib/api")>("../lib/api");
  return { ...actual, postJSON };
});

import { CheckpointPanel } from "../components/CheckpointPanel";
import { t } from "../lib/i18n";
import { unmountSnapshots } from "../lib/snapshots/restore";
import { installPage } from "./test-page";

/** loadSnapshots remounts the Backups Data Grid; jsdom on GHA can exceed waitFor's 1s default. */
const GRID_WAIT = { timeout: 10_000 };

function snapshotList(): Response {
  return new Response(JSON.stringify({
    snapshots: [],
    pending_undo: null,
    write_block: "",
    serato_running: false,
    trash: [],
  }), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("CheckpointPanel", () => {
  let root: Root | null = null;

  beforeEach(() => {
    installPage();
    postJSON.mockReset();
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (String(url).includes("operations")) {
        return new Response(JSON.stringify({ operations: [] }), { status: 200 });
      }
      return snapshotList();
    }));
  });

  afterEach(() => {
    if (root) {
      flushSync(() => root!.unmount());
      root = null;
    }
    unmountSnapshots();
    vi.unstubAllGlobals();
  });

  function mount(): HTMLElement {
    const host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    flushSync(() => {
      root!.render(createElement(CheckpointPanel));
    });
    return host;
  }

  it("shows tooltips and does not write on open", () => {
    const host = mount();
    expect(postJSON).not.toHaveBeenCalled();
    expect(host.querySelector("#checkpoint-take")?.getAttribute("data-tooltip")).toBe(t("tooltip.checkpoint"));
    expect(host.querySelector("#checkpoint-tool")?.getAttribute("data-tooltip")).toBe(t("tooltip.checkpointTool"));
    expect(host.querySelector("#checkpoint-automatic")?.getAttribute("data-tooltip")).toBe(t("tooltip.checkpointAutomatic"));
    expect(host.querySelector("#checkpoint-changes")?.getAttribute("data-tooltip")).toBe(t("tooltip.checkpointChanges"));
    expect(host.querySelector("#checkpoint-put-all")?.getAttribute("data-tooltip")).toBe(t("tooltip.putBackAll"));
    expect(host.querySelector<HTMLButtonElement>("#checkpoint-put-all")?.disabled).toBe(true);
  });

  it("posts a checkpoint and put-back only from the buttons", async () => {
    postJSON.mockImplementation(async (_url: string, body: { action: string }) => {
      if (body.action === "checkpoint") {
        return { ok: true, automatic: false, snapshot: { id: "cp-1", label: "Lexicon" } };
      }
      if (body.action === "checkpoint-changes") {
        return {
          snapshot_id: "cp-1",
          wrote: false,
          renamed: [],
          emptied: [{ drive_id: "tour", path: "Subcrates/House.crate", name: "House" }],
          moved: [],
          added: [],
        };
      }
      return { wrote: true };
    });
    const host = mount();
    host.querySelector<HTMLButtonElement>("#checkpoint-take")?.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/snapshots", { action: "checkpoint", tool: "Lexicon" });
    });
    await vi.waitFor(() => {
      expect(host.querySelector("#checkpoint-status")?.textContent).toBe(t("snapshots.checkpointSaved"));
      expect(host.querySelector("#checkpoint-put-0")?.getAttribute("data-tooltip")).toBe(t("tooltip.putBackCrate"));
      expect(host.querySelector<HTMLButtonElement>("#checkpoint-put-all")?.disabled).toBe(false);
    }, GRID_WAIT);
    host.querySelector<HTMLButtonElement>("#checkpoint-put-0")?.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/snapshots", {
        action: "checkpoint-put",
        id: "cp-1",
        confirm: true,
        path: "Subcrates/House.crate",
      });
    });
    await vi.waitFor(() => {
      expect(host.querySelector("#checkpoint-status")?.textContent).toBe(t("snapshots.checkpointPut"));
      expect(host.querySelector<HTMLButtonElement>("#checkpoint-put-all")?.disabled).toBe(false);
    }, GRID_WAIT);
    host.querySelector<HTMLButtonElement>("#checkpoint-put-all")?.click();
    await vi.waitFor(() => {
      expect(postJSON).toHaveBeenCalledWith("/api/snapshots", {
        action: "checkpoint-put",
        id: "cp-1",
        confirm: true,
      });
    });
    await vi.waitFor(() => {
      expect(host.querySelector("#checkpoint-status")?.textContent).toBe(t("snapshots.checkpointPut"));
      expect(host.querySelector<HTMLButtonElement>("#checkpoint-put-all")?.disabled).toBe(false);
    }, GRID_WAIT);
  });
});
