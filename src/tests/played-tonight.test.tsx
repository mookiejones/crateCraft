/**
 * Played tonight mark, version spread on the row, and the session button.
 */

import { createElement, type ReactElement } from "react";
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PlayedTonightControls } from "../components/PlayedTonightControls";
import type { Track } from "../lib/api-types";
import { setLocale, t } from "../lib/i18n";
import { replacePlayedTonight, resetPlayedTonight } from "../lib/played-tonight";
import { TrackTitleCell } from "../lib/ui/track-list-columns";
import { installPage } from "./test-page";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("played tonight", () => {
  let host: HTMLDivElement;
  let root: Root;
  const calls: Array<{ url: string; body: unknown }> = [];

  beforeEach(() => {
    installPage();
    setLocale("en");
    resetPlayedTonight();
    calls.length = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const body = init?.body ? JSON.parse(String(init.body)) as unknown : null;
        calls.push({ url: String(url), body });
        return json({
          ids: [4, 5],
          overlay: [4, 5],
          written: false,
          overlay_written: body !== null && (body as { action?: string }).action === "mark",
          preview: body === null,
          count: 2,
          snapshot_id: null,
        });
      }),
    );
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
    resetPlayedTonight();
    setLocale("en");
    vi.unstubAllGlobals();
  });

  function paint(node: ReactElement): void {
    flushSync(() => {
      root.render(node);
    });
  }

  it("shows the mark on a crate row and hides it on a history row", () => {
    replacePlayedTonight({ ids: [4], overlay: [4], canUndo: false });
    const track: Track = { id: 4, name: "Night" };
    paint(createElement(TrackTitleCell, { track }));
    const mark = host.querySelector(".played-tonight-mark");
    expect(mark?.getAttribute("aria-label")).toBe(t("playedTonight.mark"));
    expect(mark?.getAttribute("data-tooltip")).toBe(t("tooltip.playedTonightMark"));
    expect(mark?.getAttribute("data-tooltip")).not.toBe(mark?.getAttribute("aria-label"));

    paint(createElement(TrackTitleCell, { track: { id: 4, name: "Night", entry: true } }));
    expect(host.querySelector(".played-tonight-mark")).toBeNull();

    paint(createElement(TrackTitleCell, { track: { id: 9, name: "Other" } }));
    expect(host.querySelector(".played-tonight-mark")).toBeNull();
  });

  it("marks the open track and does not write a crate", async () => {
    paint(createElement(PlayedTonightControls, { trackId: 4, variant: "detail" }));
    const button = host.querySelector("button");
    expect(button?.getAttribute("aria-label")).toBe(t("playedTonight.markAction"));
    expect(button?.getAttribute("data-tooltip")).toBe(t("tooltip.playedTonightButton"));
    expect(button?.getAttribute("data-tooltip")).not.toBe(button?.getAttribute("aria-label"));
    const save = [...host.querySelectorAll("button")].find(
      (item) => item.getAttribute("aria-label") === t("playedTonight.save"),
    );
    expect(save?.getAttribute("data-tooltip")).toBe(t("tooltip.playedTonightSave"));
    expect(save?.getAttribute("data-tooltip")).not.toBe(save?.getAttribute("aria-label"));

    flushSync(() => {
      button?.click();
    });
    await vi.waitFor(() => {
      expect(calls.some((call) => (call.body as { action?: string } | null)?.action === "mark")).toBe(true);
    });
    const marked = calls.find((call) => (call.body as { action?: string } | null)?.action === "mark");
    expect(marked?.body).toMatchObject({ action: "mark", id: 4, space: "Serato Library" });
    expect(calls.some((call) => (call.body as { action?: string } | null)?.action === "create")).toBe(false);
  });

  it("uses the Spanish label and a different tooltip", () => {
    setLocale("es");
    replacePlayedTonight({ ids: [4], overlay: [4], canUndo: true });
    paint(createElement(PlayedTonightControls, { trackId: 4, variant: "detail" }));
    const button = host.querySelector("button");
    expect(button?.textContent).toBe(t("playedTonight.clear"));
    expect(button?.getAttribute("data-tooltip")).toBe(t("tooltip.playedTonightClear"));
    expect(button?.getAttribute("data-tooltip")).not.toBe(button?.getAttribute("aria-label"));
    const undo = [...host.querySelectorAll("button")].find(
      (item) => item.getAttribute("aria-label") === t("playedTonight.undo"),
    );
    expect(undo?.getAttribute("data-tooltip")).toBe(t("tooltip.playedTonightUndo"));
    expect(undo?.getAttribute("data-tooltip")).not.toBe(undo?.getAttribute("aria-label"));
  });
});
