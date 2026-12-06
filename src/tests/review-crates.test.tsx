/**
 * Health Overview review crates: load, reveal, and a confirmed fill.
 */

import { createElement, useEffect, useState } from "react";
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HealthProvider, type HealthContextValue } from "../containers/HealthContext";
import { subscribeHealth } from "../lib/health/health-events";
import {
  fillReview,
  getReviewSnapshot,
  loadReview,
  resetReviewState,
  revealReviewFile,
  revealReviewTrack,
  undoReview,
} from "../lib/health/review-crates";
import { t } from "../lib/i18n";
import { state } from "../lib/state";
import { healthReport, healthValue } from "../lib/storybook/fixtures";
import { HealthPanel } from "../pages/HealthPanel";
import { installPage } from "./test-page";

const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../lib/ui/shared-dialog", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/ui/shared-dialog")>();
  return {
    ...actual,
    openConfirm: (next: import("../lib/ui/shared-dialog").ConfirmState) => openConfirm(next),
  };
});

type Call = { url: string; body: Record<string, unknown> | null };

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const listed = {
  preview: true,
  written: false,
  space: "Serato Library",
  folder: "_crateCraft generated",
  uncrated_name: "Not in a crate",
  orphan_name: "Not in the library",
  uncrated: {
    count: 1,
    tracks: [{ id: 2, name: "Loose", artist: "Ada", file: "loose.mp3" }],
  },
  orphans: {
    count: 1,
    files: [{ file: "loose.mp3", path: "/Music/loose.mp3" }],
  },
  snapshot_id: null,
};

const emptyScan = {
  ...listed,
  uncrated: { count: 0, tracks: [] },
  orphans: { count: 0, files: [] },
};

function current(): HealthContextValue {
  return {
    ...healthValue({ healthReport }),
    ...getReviewSnapshot(),
    loadReview,
    revealReviewTrack,
    revealReviewFile,
    fillReview,
    undoReview,
  };
}

function Harness() {
  const [value, setValue] = useState(current);
  useEffect(() => subscribeHealth(() => {
    flushSync(() => {
      setValue(current());
    });
  }), []);
  return createElement(HealthProvider, {
    value,
    children: createElement(HealthPanel),
  });
}

describe("review crates", () => {
  let host: HTMLDivElement;
  let root: Root;
  const calls: Call[] = [];
  let payload: unknown = listed;

  beforeEach(() => {
    installPage();
    resetReviewState();
    openConfirm.mockReset();
    calls.length = 0;
    payload = listed;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null;
        calls.push({ url: String(url), body });
        if (body?.action === "apply") {
          return json({ ...listed, preview: false, written: true, snapshot_id: "snap-1" });
        }
        if (body?.action === "reveal") return json({ written: false, path: body.path });
        if (String(url).includes("/api/reveal")) return json({ ok: true });
        return json(payload);
      }),
    );
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    flushSync(() => {
      root.render(createElement(Harness));
    });
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
    resetReviewState();
    vi.unstubAllGlobals();
  });

  function button(action: string): HTMLButtonElement {
    const node = host.querySelector<HTMLButtonElement>(`[data-health-action='${action}']`);
    if (!node) throw new Error(`missing ${action}`);
    return node;
  }

  it("loads the lists, reveals a row, and fills only after confirm", async () => {
    const load = button("review-load");
    expect(load.getAttribute("data-tooltip")).toBe(t("tooltip.healthReviewLoad"));
    expect(load.getAttribute("data-tooltip")).not.toBe(load.textContent);
    expect(button("review-fill").getAttribute("data-tooltip")).toBe(t("tooltip.healthReviewFill"));
    expect(button("review-undo").getAttribute("data-tooltip")).toBe(t("tooltip.healthReviewUndo"));

    flushSync(() => {
      load.click();
    });
    await vi.waitFor(() => {
      expect(host.textContent).toContain("Ada — Loose");
    });
    expect(host.textContent).not.toContain("Bea — Kept");
    expect(host.textContent).toContain("loose.mp3");
    expect(calls.some((call) => call.url.includes("/api/review-crates?space=") && call.body === null)).toBe(true);
    expect(calls[0]?.url).toContain(encodeURIComponent(state.space));

    const revealTrack = host.querySelector<HTMLButtonElement>("[data-health-action='review-reveal-track']");
    expect(revealTrack?.getAttribute("data-tooltip")).toBe(t("tooltip.healthReviewRevealTrack"));
    flushSync(() => {
      revealTrack?.click();
    });
    await vi.waitFor(() => {
      expect(calls.some((call) => call.url.includes("/api/reveal"))).toBe(true);
    });
    expect(calls.find((call) => call.url.includes("/api/reveal"))?.body).toEqual({ id: 2 });

    const revealFile = host.querySelector<HTMLButtonElement>("[data-health-action='review-reveal-file']");
    expect(revealFile?.getAttribute("data-tooltip")).toBe(t("tooltip.healthReviewRevealFile"));
    flushSync(() => {
      revealFile?.click();
    });
    await vi.waitFor(() => {
      expect(calls.some((call) => call.body?.action === "reveal")).toBe(true);
    });
    expect(calls.find((call) => call.body?.action === "reveal")?.body).toMatchObject({
      action: "reveal",
      path: "/Music/loose.mp3",
      space: state.space,
    });

    openConfirm.mockResolvedValue(false);
    flushSync(() => {
      button("review-fill").click();
    });
    await vi.waitFor(() => {
      expect(openConfirm).toHaveBeenCalled();
    });
    expect(calls.some((call) => call.body?.action === "apply")).toBe(false);

    openConfirm.mockResolvedValue(true);
    flushSync(() => {
      button("review-fill").click();
    });
    await vi.waitFor(() => {
      expect(calls.some((call) => call.body?.action === "apply")).toBe(true);
    });
    expect(calls.find((call) => call.body?.action === "apply")?.body).toMatchObject({
      action: "apply",
      confirm: true,
      uncrated: true,
      orphans: true,
      space: state.space,
    });
  });

  it("leaves Fill off when both lists are empty", async () => {
    payload = emptyScan;
    flushSync(() => {
      button("review-load").click();
    });
    await vi.waitFor(() => {
      expect(calls.some((call) => call.url.includes("/api/review-crates"))).toBe(true);
    });
    await vi.waitFor(() => {
      expect(button("review-fill").disabled).toBe(true);
    });
    flushSync(() => {
      button("review-fill").click();
    });
    expect(calls.some((call) => call.body?.action === "apply")).toBe(false);
    expect(openConfirm).not.toHaveBeenCalled();
  });
});
