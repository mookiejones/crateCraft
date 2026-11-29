/**
 * Quit-first prompt for a backup, export, or readiness check.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { el } from "../lib/dom";
import { loadGigCheck, wireGigCheck } from "../lib/gig/gig";
import { setLocale, t } from "../lib/i18n";
import { flushNote } from "../lib/session-flush";
import { state } from "../lib/state";
import { unmountSharedDialogs } from "../lib/ui/shared-dialog-mount";
import { takeSnapshot } from "../lib/snapshots/restore";
import { exportPlaylistM3u } from "../lib/ui/views";
import { installPage } from "./test-page";

function reply(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const ready = {
  ready: true,
  score: 100,
  hard_red: false,
  holding_it_back: [],
  missing_files: [],
  unavailable_drives: [],
  streaming_tracks: [],
  empty_crates: [],
  snapshot_note: "",
  changes: {
    crates_added: [],
    crates_removed: [],
    crates_edited: [],
    tracks_added: [],
    tracks_removed: [],
    cues_edited: [],
    grids_edited: [],
    tags_edited: [],
  },
  scope: { space: "Serato Library", crate_id: null, crate_name: null },
};

describe("session flush", () => {
  beforeEach(() => {
    installPage();
    state.seratoRunning = false;
    state.space = "Serato Library";
    state.mode = "crates";
    state.activeCrate = 3;
    wireGigCheck(() => {
      state.mode = "crates";
    });
  });

  afterEach(() => {
    state.seratoRunning = false;
    setLocale("en");
    unmountSharedDialogs();
    vi.restoreAllMocks();
  });

  it("keeps the tooltip different from the button name in English and Spanish", () => {
    expect(t("tooltip.sessionFlushContinue")).not.toBe(t("sessionFlush.continue"));
    expect(t("tooltip.sessionFlushWait")).not.toBe(t("sessionFlush.wait"));
    setLocale("es");
    expect(t("tooltip.sessionFlushContinue")).not.toBe(t("sessionFlush.continue"));
    expect(t("tooltip.sessionFlushWait")).not.toBe(t("sessionFlush.wait"));
    expect(t("sessionFlush.message")).toContain("Cierra Serato primero");
  });

  it("runs a readiness check with no prompt when Serato is quit", async () => {
    const fetchMock = vi.fn(async (_url: string) => reply(ready));
    vi.stubGlobal("fetch", fetchMock);
    await loadGigCheck();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/gig-check");
    expect(flushNote(undefined)).toBe("");
  });

  it("shows the quit-first prompt and skips the check when cancelled", async () => {
    state.seratoRunning = true;
    const fetchMock = vi.fn(async (url: string) => {
      if (String(url).includes("/api/status")) {
        return reply({ writable: false, serato_running: true, open: true });
      }
      return reply(ready);
    });
    vi.stubGlobal("fetch", fetchMock);
    const pending = loadGigCheck();
    await vi.waitFor(() => expect(el("confirm-dialog").open).toBe(true));
    expect(el("confirm-title").textContent).toBe(t("sessionFlush.title"));
    expect(el("confirm-message").textContent).toContain("Quit Serato first so today's crates are included");
    expect(el("confirm-confirm").getAttribute("aria-label")).toBe(t("sessionFlush.continue"));
    expect(el("confirm-cancel").getAttribute("aria-label")).toBe(t("sessionFlush.wait"));
    expect(el("confirm-confirm").getAttribute("data-tooltip")).toBe(t("tooltip.sessionFlushContinue"));
    expect(el("confirm-cancel").getAttribute("data-tooltip")).toBe(t("tooltip.sessionFlushWait"));
    expect(el("confirm-confirm").getAttribute("data-tooltip")).not.toBe(el("confirm-confirm").getAttribute("aria-label"));
    el("confirm-cancel").click();
    await pending;
    const urls = fetchMock.mock.calls.map((call) => String(call[0]));
    expect(urls.some((url) => url.includes("/api/gig-check"))).toBe(false);
  });

  it("continues the check and says today's crates may be missing", async () => {
    state.seratoRunning = true;
    const fetchMock = vi.fn(async (url: string) => {
      if (String(url).includes("/api/status")) {
        return reply({ writable: false, serato_running: true, open: true });
      }
      return reply({
        ...ready,
        session_flush: {
          serato_open: true,
          crates_pending_flush: true,
          crates: ["House"],
          message: "Quit Serato first so today's crates are included.",
        },
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    const pending = loadGigCheck();
    await vi.waitFor(() => expect(el("confirm-dialog").open).toBe(true));
    el("confirm-confirm").click();
    await pending;
    expect(document.getElementById("gig-session-flush")?.textContent).toBe(t("sessionFlush.mayMiss"));
    expect(flushNote({ crates_pending_flush: true, crates: ["House"] })).toBe(t("sessionFlush.mayMiss"));
  });

  it("does not save a backup when the prompt is cancelled", async () => {
    state.seratoRunning = true;
    const fetchMock = vi.fn(async (_url: string) => reply({ writable: false, serato_running: true, open: true }));
    vi.stubGlobal("fetch", fetchMock);
    const pending = takeSnapshot();
    await vi.waitFor(() => expect(el("confirm-dialog").open).toBe(true));
    expect(el("confirm-message").textContent).toContain("Quit Serato first so today's crates are included");
    el("confirm-cancel").click();
    await pending;
    const urls = fetchMock.mock.calls.map((call) => String(call[0]));
    expect(urls.some((url) => url.includes("/api/snapshots"))).toBe(false);
  });

  it("does not download an export when the prompt is cancelled", async () => {
    state.seratoRunning = true;
    const tags: string[] = [];
    const real = document.createElement.bind(document);
    vi.spyOn(document, "createElement").mockImplementation((tag: string) => {
      tags.push(tag);
      return real(tag);
    });
    vi.stubGlobal("fetch", vi.fn(async () => reply({ writable: false, serato_running: true })));
    exportPlaylistM3u();
    await vi.waitFor(() => expect(el("confirm-dialog").open).toBe(true));
    el("confirm-cancel").click();
    await vi.waitFor(() => expect(el("confirm-dialog").open).toBe(false));
    expect(tags).not.toContain("a");
  });
});
