/**
 * Salvage panel: analyze and preview write nothing; replace and undo confirm.
 */

import { createElement, act } from "react";
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const postJSON = vi.hoisted(() => vi.fn());
const openConfirm = vi.hoisted(() => vi.fn(async () => true));

vi.mock("../lib/api", async () => {
  const actual = await vi.importActual<typeof import("../lib/api")>("../lib/api");
  return { ...actual, postJSON };
});

vi.mock("../lib/ui/shared-dialog", async () => {
  const actual = await vi.importActual<typeof import("../lib/ui/shared-dialog")>("../lib/ui/shared-dialog");
  return { ...actual, openConfirm };
});

import { AppProviders } from "../app/providers";
import { CrateSalvagePanel } from "../components/CrateSalvagePanel";
import { codedText, t } from "../lib/i18n";
import { canApply, sourceLabel } from "../lib/snapshots/crate-salvage-view";
import type { SalvageReport } from "../lib/snapshots/crate-salvage";
import { drainReactScheduler, installPage } from "./test-page";

const readable: SalvageReport = {
  path: "/Volumes/Stick/_Serato_/Subcrates/House.crate",
  kind: "crate",
  readable: [{ path: "/Music/A.mp3", source: "live" }],
  unreadable: [{ name: "truncated-body" }],
  filled: [{ path: "/Music/B.mp3", source: "snap-1" }],
  sha256: "abc",
  preview: false,
  written: false,
};

function setValue(node: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
  setter?.call(node, value);
  node.dispatchEvent(new Event("input", { bubbles: true }));
  node.dispatchEvent(new Event("change", { bubbles: true }));
}

describe("crate-salvage-view", () => {
  it("refuses an empty plan and names a live source", () => {
    expect(canApply(null)).toBe(false);
    expect(canApply({ preview: false, written: false, readable: [], filled: [] })).toBe(false);
    expect(canApply(readable)).toBe(true);
    expect(sourceLabel("live")).toBe(t("crateSalvage.live"));
    expect(sourceLabel("snap-1")).toBe("snap-1");
  });
});

describe("CrateSalvagePanel", () => {
  let root: Root | undefined;
  const confirm = window.confirm;

  beforeEach(() => {
    installPage();
    postJSON.mockReset();
    openConfirm.mockReset();
    openConfirm.mockResolvedValue(true);
    window.confirm = vi.fn(() => true);
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => readable,
    })));
  });

  afterEach(() => {
    window.confirm = confirm;
    vi.unstubAllGlobals();
    if (root) {
      root.unmount();
      root = undefined;
    }
    drainReactScheduler();
  });

  function render(): HTMLElement {
    const host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    flushSync(() => {
      root!.render(createElement(AppProviders, { children: createElement(CrateSalvagePanel) }));
    });
    return host;
  }

  it("names the controls and keeps tooltips off the labels", () => {
    const host = render();
    expect(host.querySelector("#crate-salvage-heading")?.textContent).toBe(t("crateSalvage.heading"));
    const path = host.querySelector<HTMLInputElement>("#crate-salvage-path");
    expect(path?.getAttribute("aria-label")).toBe(t("crateSalvage.path"));
    expect(path?.getAttribute("data-tooltip")).toBe(t("tooltip.crateSalvagePath"));
    expect(path?.getAttribute("data-tooltip")).not.toBe(path?.getAttribute("aria-label"));
    const buttons: Array<[string, string, string]> = [
      ["crate-salvage-analyze", "crateSalvage.analyze", "tooltip.crateSalvageAnalyze"],
      ["crate-salvage-preview", "crateSalvage.preview", "tooltip.crateSalvagePreview"],
      ["crate-salvage-apply", "crateSalvage.apply", "tooltip.crateSalvageApply"],
      ["crate-salvage-undo", "crateSalvage.undo", "tooltip.crateSalvageUndo"],
    ];
    for (const [id, label, tip] of buttons) {
      const button = host.querySelector<HTMLButtonElement>(`#${id}`);
      expect(button, id).not.toBeNull();
      expect(button?.getAttribute("aria-label")).toBe(t(label as "crateSalvage.analyze"));
      expect(button?.getAttribute("data-tooltip")).toBe(t(tip as "tooltip.crateSalvageAnalyze"));
      expect(button?.getAttribute("data-tooltip")).not.toBe(button?.textContent);
    }
    expect(host.querySelector<HTMLButtonElement>("#crate-salvage-analyze")?.disabled).toBe(true);
    expect(host.querySelector<HTMLButtonElement>("#crate-salvage-apply")?.disabled).toBe(true);
    expect(host.querySelector<HTMLButtonElement>("#crate-salvage-undo")?.disabled).toBe(true);
    expect(window.confirm).not.toHaveBeenCalled();
  });

  it("analyzes and previews without confirm, then replace confirms", async () => {
    const host = render();
    const field = host.querySelector<HTMLInputElement>("#crate-salvage-path");
    expect(field).not.toBeNull();
    await act(async () => {
      setValue(field!, "/Volumes/Stick/_Serato_/Subcrates/House.crate");
    });
    await act(async () => {
      host.querySelector<HTMLButtonElement>("#crate-salvage-analyze")?.click();
      await drainReactScheduler();
    });
    expect(openConfirm).not.toHaveBeenCalled();
    expect(postJSON).not.toHaveBeenCalled();
    expect(host.textContent).toContain("/Music/A.mp3");
    expect(host.textContent).toContain(t("crateSalvage.live"));
    expect(host.querySelector<HTMLButtonElement>("#crate-salvage-apply")?.disabled).toBe(false);
    expect(host.querySelector<HTMLButtonElement>("#crate-salvage-undo")?.disabled).toBe(true);

    postJSON.mockResolvedValueOnce({ ...readable, preview: true });
    await act(async () => {
      host.querySelector<HTMLButtonElement>("#crate-salvage-preview")?.click();
      await drainReactScheduler();
    });
    expect(openConfirm).not.toHaveBeenCalled();
    expect(postJSON).toHaveBeenCalledWith("/api/crate-salvage", {
      action: "preview",
      path: "/Volumes/Stick/_Serato_/Subcrates/House.crate",
    });

    openConfirm.mockResolvedValueOnce(false);
    await act(async () => {
      host.querySelector<HTMLButtonElement>("#crate-salvage-apply")?.click();
      await drainReactScheduler();
    });
    expect(openConfirm).toHaveBeenCalledTimes(1);
    expect(postJSON).toHaveBeenCalledTimes(1);
    expect(window.confirm).not.toHaveBeenCalled();

    openConfirm.mockResolvedValueOnce(true);
    postJSON.mockResolvedValueOnce({ ...readable, preview: false, written: true, snapshot_id: "pre-1" });
    await act(async () => {
      host.querySelector<HTMLButtonElement>("#crate-salvage-apply")?.click();
      await drainReactScheduler();
    });
    expect(postJSON).toHaveBeenCalledWith("/api/crate-salvage", {
      action: "apply",
      path: "/Volumes/Stick/_Serato_/Subcrates/House.crate",
      confirm: true,
    });
    expect(host.querySelector<HTMLButtonElement>("#crate-salvage-undo")?.disabled).toBe(false);

    openConfirm.mockResolvedValueOnce(true);
    postJSON.mockResolvedValueOnce({ preview: false, written: false, snapshot_id: "pre-1", restored: true });
    await act(async () => {
      host.querySelector<HTMLButtonElement>("#crate-salvage-undo")?.click();
      await drainReactScheduler();
    });
    expect(postJSON).toHaveBeenCalledWith("/api/crate-salvage", {
      action: "undo",
      confirm: true,
      snapshot_id: "pre-1",
    });
    expect(host.querySelector<HTMLButtonElement>("#crate-salvage-undo")?.disabled).toBe(true);
    expect(window.confirm).not.toHaveBeenCalled();
  });

  it("shows the empty code in the active language", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        preview: false,
        written: false,
        readable: [],
        unreadable: [{ name: "truncated-body" }],
        filled: [],
        message: "Nothing readable was found, and no backup has those tracks.",
        code: "crate_salvage_empty",
      }),
    })));
    const host = render();
    const field = host.querySelector<HTMLInputElement>("#crate-salvage-path");
    await act(async () => {
      setValue(field!, "/Volumes/Stick/_Serato_/database V2");
    });
    await act(async () => {
      host.querySelector<HTMLButtonElement>("#crate-salvage-analyze")?.click();
      await drainReactScheduler();
    });
    const status = host.querySelector("#crate-salvage-status");
    expect(status?.getAttribute("role")).toBe("status");
    expect(status?.textContent).toBe(codedText(
      "Nothing readable was found, and no backup has those tracks.",
      "crate_salvage_empty",
    ));
    expect(host.querySelector<HTMLButtonElement>("#crate-salvage-apply")?.disabled).toBe(true);
    expect(host.textContent).toContain(t("crateSalvage.empty") === status?.textContent
      ? t("crateSalvage.empty")
      : t("error.crate_salvage_empty"));
  });
});
