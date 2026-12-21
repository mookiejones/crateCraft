/**
 * Library still readable panel on Gig Ready.
 *
 * Problems are listed once. Show and restore are buttons. No dialog opens
 * per problem.
 */

import { createElement } from "react";
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LibraryReadablePanel } from "../components/LibraryReadablePanel";
import { t } from "../lib/i18n";
import * as restore from "../lib/snapshots/restore";
import * as views from "../lib/ui/views";
import { state } from "../lib/state";

vi.mock("../lib/ui/views", async () => {
  const actual = await vi.importActual<typeof views>("../lib/ui/views");
  return {
    ...actual,
    setMode: vi.fn(),
    selectCrate: vi.fn(),
    selectTrack: vi.fn(),
  };
});

describe("LibraryReadablePanel", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    state.seratoRunning = false;
    state.writeBlock = "";
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
  });

  it("lists each problem once with Show and opens the restore plan", () => {
    const openPlan = vi.spyOn(restore, "openSnapshotPlan").mockResolvedValue(undefined);
    flushSync(() => {
      root.render(createElement(LibraryReadablePanel, {
        report: {
          problems: [
            { kind: "crate", name: "House", issue: "truncated-body", crate_id: 4 },
            { kind: "database", name: "database V2", issue: "truncated-header" },
          ],
          good_snapshot: { id: "snap-good", label: "Before" },
        },
      }));
    });
    expect(host.textContent).toContain(t("gig.readableCrate", { name: "House", issue: t("gig.readableIssue.truncatedBody") }));
    expect(host.textContent).toContain(t("gig.readableDatabaseBare", { issue: t("gig.readableIssue.truncatedHeader") }));
    expect(host.textContent).not.toContain("truncated-body");
    expect(host.textContent).toContain(t("gig.readableHeading"));
    expect(host.textContent).toContain(t("gig.readableSnapshot", { label: "Before" }));
    expect(host.textContent).not.toContain("Library still readable");
    const shows = [...host.querySelectorAll("button")].filter(
      (button) => button.getAttribute("aria-label") === t("gig.readableShow", { name: "House" }),
    );
    expect(shows).toHaveLength(1);
    const show = shows[0]!;
    expect(show.dataset.tooltipKey).toBe("tooltip.gigReadableShow");
    expect(show.getAttribute("data-tooltip")).not.toBe(show.getAttribute("aria-label"));
    show.click();
    expect(views.selectCrate).toHaveBeenCalledWith(4);
    const previous = state.crates;
    state.crates = [{ id: 9, name: "Warmup" }];
    flushSync(() => {
      root.render(createElement(LibraryReadablePanel, {
        report: {
          problems: [{ kind: "crate", name: "Warmup", issue: "unreadable" }],
          good_snapshot: { id: "snap-good" },
        },
      }));
    });
    const named = [...host.querySelectorAll("button")].find(
      (button) => button.getAttribute("aria-label") === t("gig.readableShow", { name: "Warmup" }),
    );
    named?.click();
    expect(views.selectCrate).toHaveBeenCalledWith(9);
    state.crates = previous;
    const restoreButton = [...host.querySelectorAll("button")].find(
      (button) => button.getAttribute("aria-label") === t("gig.readableRestore"),
    );
    expect(restoreButton?.dataset.tooltipKey).toBe("tooltip.gigReadableRestore");
    expect(restoreButton?.getAttribute("data-tooltip")).not.toBe(restoreButton?.getAttribute("aria-label"));
    restoreButton?.click();
    expect(openPlan).toHaveBeenCalledWith("snap-good");
    expect(host.querySelector("[role='dialog']")).toBeNull();
  });

  it("says there is no good snapshot and does not offer restore", () => {
    flushSync(() => {
      root.render(createElement(LibraryReadablePanel, {
        report: {
          problems: [{ kind: "crate", name: "House", issue: "unreadable" }],
          good_snapshot: null,
        },
      }));
    });
    expect(host.textContent).toContain(t("gig.readableNoSnapshot"));
    expect(host.textContent).toContain(t("gig.readableSalvage"));
    const labels = [...host.querySelectorAll("button")].map((button) => button.getAttribute("aria-label"));
    expect(labels).not.toContain(t("gig.readableRestore"));
    const salvage = [...host.querySelectorAll("button")].find(
      (button) => button.getAttribute("aria-label") === t("gig.readableOpenSalvage"),
    );
    expect(salvage?.getAttribute("data-tooltip")).not.toBe(salvage?.getAttribute("aria-label"));
  });
});
