/**
 * Unfinished writes: empty list, one row, Retry, and Restore confirm.
 */

import { createElement, act } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { UnfinishedWrites } from "../../components/UnfinishedWrites";
import { setLocale, t } from "../../lib/i18n";
import { state } from "../../lib/state";
import { drainReactScheduler, installPage } from "../test-page";

const row = {
  id: "row-1",
  file: "/music/batch/same-b.mp3",
  attempted: "Move to /music/dest",
  reason: "The file could not be moved.",
  action: "move",
  snapshot_id: "snap-1",
  code: "move_skipped",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("UnfinishedWrites", () => {
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  let posts: unknown[];
  let rows: unknown[];

  beforeEach(() => {
    installPage();
    setLocale("en");
    state.filesPath = "/music";
    state.filesElsewhere = false;
    posts = [];
    rows = [];
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("unfinished=1")) return json({ unfinished: rows });
      if (init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { action?: string; overwrite?: boolean };
        posts.push(body);
        if (body.action === "restore" && body.overwrite !== true) {
          return json({
            error: "A later change is not overwritten until you confirm.",
            code: "restore_needs_overwrite",
          }, 409);
        }
        rows = [];
        return json({ ok: true, unfinished: [] });
      }
      return json({ path: "/music", entries: [], parent: null, elsewhere: false });
    }));
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
    vi.unstubAllGlobals();
  });

  async function shown(): Promise<void> {
    flushSync(() => {
      root.render(createElement(UnfinishedWrites));
    });
    await act(async () => {
      await drainReactScheduler();
    });
  }

  it("shows the empty line when the list is empty", async () => {
    await shown();
    await vi.waitFor(() => {
      expect(host.querySelector(".files-empty")?.textContent).toBe(t("files.unfinishedEmpty"));
    });
    expect(host.querySelector("#files-unfinished-title")?.textContent).toBe(t("files.unfinishedTitle"));
    expect(host.querySelector("button")).toBeNull();
  });

  it("lists the file, the attempt, and the reason", async () => {
    rows = [row];
    await shown();
    await vi.waitFor(() => {
      expect(host.querySelector("#files-unfinished-retry-row-1")).not.toBeNull();
    });
    const text = host.textContent ?? "";
    expect(text).toContain("same-b.mp3");
    expect(text).toContain("Move to /music/dest");
    expect(text).toContain(t("error.move_skipped"));
    const retry = host.querySelector<HTMLButtonElement>("#files-unfinished-retry-row-1");
    const restore = host.querySelector<HTMLButtonElement>("#files-unfinished-restore-row-1");
    expect(retry?.getAttribute("aria-label")).toBe(`${t("files.unfinishedRetry")} same-b.mp3`);
    expect(restore?.getAttribute("aria-label")).toBe(`${t("files.unfinishedRestore")} same-b.mp3`);
    expect(retry?.dataset.tooltipKey).toBe("tooltip.filesUnfinishedRetry");
    expect(restore?.dataset.tooltipKey).toBe("tooltip.filesUnfinishedRestore");
  });

  it("posts retry with confirm and leaves overwrite off", async () => {
    rows = [row];
    await shown();
    await vi.waitFor(() => {
      expect(host.querySelector("#files-unfinished-retry-row-1")).not.toBeNull();
    });
    await act(async () => {
      host.querySelector<HTMLButtonElement>("#files-unfinished-retry-row-1")?.click();
      await drainReactScheduler();
    });
    await vi.waitFor(() => {
      expect(posts).toEqual([{ action: "retry", id: "row-1", confirm: true }]);
    });
    expect(host.querySelector(".files-empty")?.textContent).toBe(t("files.unfinishedEmpty"));
  });

  it("asks before a later restore overwrites, then sends overwrite", async () => {
    rows = [row];
    await shown();
    await vi.waitFor(() => {
      expect(host.querySelector("#files-unfinished-restore-row-1")).not.toBeNull();
    });
    await act(async () => {
      host.querySelector<HTMLButtonElement>("#files-unfinished-restore-row-1")?.click();
      await drainReactScheduler();
    });
    await vi.waitFor(() => {
      expect(host.querySelector("#files-unfinished-note")?.textContent).toBe(t("error.restore_needs_overwrite"));
    });
    expect(posts).toEqual([{ action: "restore", id: "row-1", confirm: true }]);
    await act(async () => {
      host.querySelector<HTMLButtonElement>("#files-unfinished-restore-row-1")?.click();
      await drainReactScheduler();
    });
    await vi.waitFor(() => {
      expect(posts[1]).toEqual({ action: "restore", id: "row-1", confirm: true, overwrite: true });
    });
  });
});
