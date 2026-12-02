/**
 * Backup laptop copy and the Backups panel controls.
 */

import { createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";

import { AppProviders } from "../app/providers";
import { LaptopSyncPanel } from "../components/LaptopSyncPanel";
import { t } from "../lib/i18n";
import { hasSyncDrive, syncReasonText, syncStatusText } from "../lib/snapshots/laptop-sync-view";
import { drainReactScheduler, installPage } from "./test-page";

describe("laptop-sync-view", () => {
  it("requires a drive and names free space", () => {
    expect(hasSyncDrive("  ")).toBe(false);
    expect(hasSyncDrive("/Volumes/BACKUP")).toBe(true);
    expect(syncStatusText(null)).toBe("");
    const line = syncStatusText({
      new_count: 2,
      changed_count: 1,
      trash_count: 3,
      rewrite_count: 4,
      drive_free_bytes: 10,
      mac_free_bytes: 20,
      drive_ok: false,
      mac_ok: true,
    });
    expect(line).toContain(t("laptopSync.noSpace"));
    expect(line).toContain("2");
    expect(syncReasonText("shortcut")).toBe(t("laptopSync.reason.shortcut"));
    expect(syncReasonText("nope")).toBe(t("laptopSync.reason.unknown"));
  });
});

describe("LaptopSyncPanel", () => {
  let root: Root | null = null;

  afterEach(() => {
    if (root) {
      root.unmount();
      root = null;
    }
    document.body.innerHTML = "";
  });

  it("gives every control a tooltip that is not its label", async () => {
    installPage();
    const host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    root.render(createElement(AppProviders, { children: createElement(LaptopSyncPanel) }));
    await drainReactScheduler();
    expect(host.querySelector("#laptop-sync-heading")?.textContent).toBe(t("laptopSync.heading"));
    const ids = [
      "laptop-sync-drive",
      "laptop-sync-verify",
      "laptop-sync-preview-drive",
      "laptop-sync-copy-drive",
      "laptop-sync-preview-mac",
      "laptop-sync-copy-mac",
      "laptop-sync-undo",
    ];
    for (const id of ids) {
      const node = host.querySelector<HTMLElement>(`#${id}`);
      expect(node, id).not.toBeNull();
      const tip = node?.getAttribute("data-tooltip") || "";
      const label = node?.getAttribute("aria-label") || "";
      expect(tip.length, id).toBeGreaterThan(0);
      expect(tip, id).not.toBe(label);
    }
    expect(host.querySelector<HTMLButtonElement>("#laptop-sync-preview-drive")?.disabled).toBe(true);
    expect(host.querySelector<HTMLButtonElement>("#laptop-sync-copy-drive")?.disabled).toBe(true);
  });
});
