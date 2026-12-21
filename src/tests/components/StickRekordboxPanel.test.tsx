/**
 * Check drive loads rekordbox stick status and keeps PreMerge off by default.
 * Restore and Undo ask before they write the stick.
 */

import { createElement, act } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../../lib/ui/shared-dialog", async () => {
  const actual = await vi.importActual<typeof import("../../lib/ui/shared-dialog")>(
    "../../lib/ui/shared-dialog",
  );
  return { ...actual, openConfirm };
});

import { AppProviders } from "../../app/providers";
import { StickRekordboxPanel } from "../../components/StickRekordboxPanel";
import { setStickDrive } from "../../lib/gig/portable";
import { t } from "../../lib/i18n";
import { drainReactScheduler, installPage } from "../test-page";

const ready = {
  status: "ready",
  snapshot_id: "snap-1",
  undo_id: "undo-1",
  audio_covered: false,
  premerge_available: true,
  default_source: "snapshot",
  premerge: {
    available: true,
    default: false,
    folders: [{ name: "2026-12-01 120000", complete: true, files: ["export.pdb"] }],
  },
};

describe("StickRekordboxPanel", () => {
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    installPage();
    setStickDrive("");
    openConfirm.mockReset();
    openConfirm.mockResolvedValue(false);
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    root.unmount();
    host.remove();
    setStickDrive("");
    vi.unstubAllGlobals();
    await drainReactScheduler();
  });

  async function mountReady(fetchMock: ReturnType<typeof vi.fn>): Promise<void> {
    vi.stubGlobal("fetch", fetchMock);
    flushSync(() => {
      root.render(createElement(AppProviders, { children: createElement(StickRekordboxPanel) }));
    });
    await act(async () => {
      setStickDrive("/Volumes/STICK");
    });
    await act(async () => {
      await drainReactScheduler();
    });
  }

  function posted(fetchMock: ReturnType<typeof vi.fn>, action: string): boolean {
    return fetchMock.mock.calls.some((call) => {
      const init = call[1] as RequestInit | undefined;
      return Boolean(
        init && typeof init.body === "string" && init.body.includes(`"action":"${action}"`),
      );
    });
  }

  it("says audio is not covered and keeps PreMerge unchecked", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      expect(String(input).startsWith("/api/stick-rekordbox?")).toBe(true);
      return new Response(JSON.stringify(ready), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    await mountReady(fetchMock);
    expect(host.textContent).toContain(t("stickRekordbox.audio"));
    const box = host.querySelector<HTMLInputElement>("#stick-rekordbox-premerge");
    expect(box?.checked).toBe(false);
    expect(host.querySelector("#stick-rekordbox-snapshot")?.getAttribute("data-tooltip-key")).toBe(
      "tooltip.stickRekordboxSnapshot",
    );
    expect(host.querySelector("#stick-rekordbox-restore")?.getAttribute("data-tooltip-key")).toBe(
      "tooltip.stickRekordboxRestore",
    );
    const restore = host.querySelector<HTMLElement>("#stick-rekordbox-restore");
    expect(restore?.dataset.tooltip).not.toBe(restore?.textContent?.trim());
  });

  it("does not restore or undo when confirm is cancelled", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).startsWith("/api/stick-rekordbox?")) {
        return new Response(JSON.stringify(ready), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ ...ready, written: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    await mountReady(fetchMock);
    host.querySelector<HTMLButtonElement>("#stick-rekordbox-restore")?.click();
    await vi.waitFor(() => {
      expect(openConfirm).toHaveBeenCalledTimes(1);
    });
    expect(posted(fetchMock, "restore")).toBe(false);
    host.querySelector<HTMLButtonElement>("#stick-rekordbox-undo")?.click();
    await vi.waitFor(() => {
      expect(openConfirm).toHaveBeenCalledTimes(2);
    });
    expect(posted(fetchMock, "undo")).toBe(false);
  });

  it("restores and undoes only after confirm", async () => {
    openConfirm.mockResolvedValue(true);
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).startsWith("/api/stick-rekordbox?")) {
        return new Response(JSON.stringify(ready), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      const body = typeof init?.body === "string" ? init.body : "";
      return new Response(
        JSON.stringify({
          ...ready,
          written: true,
          verified: true,
          undo_id: body.includes('"undo"') ? "" : "undo-1",
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      );
    });
    await mountReady(fetchMock);
    host.querySelector<HTMLButtonElement>("#stick-rekordbox-restore")?.click();
    await vi.waitFor(() => {
      expect(posted(fetchMock, "restore")).toBe(true);
    });
    expect(openConfirm).toHaveBeenCalledWith({
      title: t("stickRekordbox.restore"),
      message: t("stickRekordbox.restoreConfirm"),
      confirmLabel: t("stickRekordbox.restore"),
    });
    host.querySelector<HTMLButtonElement>("#stick-rekordbox-undo")?.click();
    await vi.waitFor(() => {
      expect(posted(fetchMock, "undo")).toBe(true);
    });
  });
});
