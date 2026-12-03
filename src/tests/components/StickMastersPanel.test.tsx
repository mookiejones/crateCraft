/**
 * Check drive shows the lossless-copy controls with tooltips.
 */

import { createElement, act } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import { StickMastersPanel } from "../../components/StickMastersPanel";
import { t, type MessageKey } from "../../lib/i18n";
import { drainReactScheduler, installPage } from "../test-page";

describe("StickMastersPanel", () => {
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    installPage();
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    root.unmount();
    host.remove();
    vi.unstubAllGlobals();
  });

  it("renders review, write, and undo with tooltips that are not the labels", async () => {
    await act(async () => {
      flushSync(() => {
        root.render(createElement(AppProviders, { children: createElement(StickMastersPanel) }));
      });
      await drainReactScheduler();
    });
    expect(host.querySelector("#stick-masters-heading")?.textContent).toBe(t("stickMasters.heading"));
    const pairs: Array<[string, MessageKey, MessageKey]> = [
      ["#stick-masters-wav", "stickMasters.wav", "tooltip.stickMastersWav"],
      ["#stick-masters-aiff", "stickMasters.aiff", "tooltip.stickMastersAiff"],
      ["#stick-masters-review", "stickMasters.review", "tooltip.stickMastersReview"],
      ["#stick-masters-write", "stickMasters.write", "tooltip.stickMastersWrite"],
      ["#stick-masters-undo", "stickMasters.undo", "tooltip.stickMastersUndo"],
    ];
    for (const [selector, label, tip] of pairs) {
      const button = host.querySelector(selector);
      expect(button?.textContent).toBe(t(label));
      expect(button?.getAttribute("data-tooltip")).toBe(t(tip));
      expect(button?.getAttribute("data-tooltip")).not.toBe(button?.textContent);
    }
  });
});
