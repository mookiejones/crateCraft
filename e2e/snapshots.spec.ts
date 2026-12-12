/**
 * Snapshots panel paints from SnapshotsContext.
 */

import { copyFileSync, mkdirSync, readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";

async function saveShot(page: Page, name: string): Promise<void> {
  mkdirSync("e2e/output", { recursive: true });
  const local = `e2e/output/${name}.png`;
  await page.screenshot({ path: local });
  try {
    mkdirSync("/opt/cursor/artifacts", { recursive: true });
    copyFileSync(local, `/opt/cursor/artifacts/${name}.png`);
  } catch {
    // The artifact directory is only present for the cloud review.
  }
}

test.beforeEach(async ({ page }) => {
  const html = readFileSync("static/index.html", "utf8").replace(/<script[\s\S]*?<\/script>/g, "");
  await page.setContent(html, { waitUntil: "domcontentloaded" });
  await page.addStyleTag({ path: "static/tokens.css" });
  await page.addStyleTag({ path: "static/app.css" });
  await page.addScriptTag({ path: "e2e/dist/snapshots.js" });
  await page.waitForFunction(() => document.body.dataset.snapshots === "ready");
});

test("the snapshots list renders from context", async ({ page }) => {
  await page.locator("#snapshots-panel").evaluate((node) => {
    if (node instanceof HTMLElement) {
      node.hidden = false;
      node.style.width = "1120px";
    }
  });
  await expect(page.locator("#snapshots-list")).toContainText("manual");
  await expect(page.locator("#snapshots-list .MuiDataGrid-columnHeader[data-field='created']")).toHaveCount(1);
  await expect(page.locator("#snapshots-list .MuiDataGrid-columnHeader[data-field='size']")).toHaveCount(1);
  await expect(page.locator("#snapshots-list .MuiDataGrid-columnHeader[data-field='status']")).toHaveCount(1);
  await expect(page.getByRole("button", { name: "Review restore" })).toHaveCount(1);
  await expect(page.locator('#snapshots-list [data-action="prune"]')).toHaveText("Prune");
  await expect(page.locator("#snapshots-list .MuiDataGrid-columnHeader[data-field='label']")).toHaveCount(1);
  await expect(page.locator('#snapshots-list [data-action="label"]')).toHaveText("Label");
  await expect(page.locator('#snapshots-list [data-action="hold"]')).toHaveText("Hold");
  await expect(page.locator('#snapshots-list [data-action="compare"]')).toHaveText("Compare");
  await expect(page.locator("#snapshots-same-drive")).toHaveText(
    "Backups on this drive are lost if the drive dies. Keep a copy on another drive.",
  );
  await page.locator("#snapshots-panel").screenshot({ path: "e2e/output/snapshot-hold.png" });
  await expect(page.locator("#snapshots-take")).toHaveAttribute("data-tooltip", /.+/);
  await expect(page.locator("#music-mirror-heading")).toHaveText("Music files");
  await expect(page.locator("#laptop-sync-heading")).toHaveText("Backup laptop");
  await expect(page.locator("#laptop-sync-preview-drive")).toBeDisabled();
  await expect(page.locator("#laptop-sync-preview-drive")).toHaveAttribute("data-tooltip", /free space/);
  await expect(page.locator("#laptop-sync-copy-drive")).toBeDisabled();
  await page.locator("#laptop-sync").scrollIntoViewIfNeeded();
  await page.locator("#laptop-sync").screenshot({ path: "e2e/output/backup-laptop.png" });
  await expect(page.locator("#lan-stage-heading")).toHaveText("Backup Mac");
  await expect(page.locator("#lan-stage-listen")).toHaveAttribute("data-tooltip", /staged copy/);
  await expect(page.locator("#lan-stage-preview")).toBeDisabled();
  await expect(page.locator("#lan-stage-send")).toBeDisabled();
  await expect(page.locator("#music-mirror-dest")).toBeVisible();
  await expect(page.locator("#music-mirror-preview")).toBeDisabled();
  await page.locator("#music-mirror-dest").fill("/Volumes/Backup");
  await expect(page.locator("#music-mirror-preview")).toBeEnabled();
  await expect(page.locator("#music-mirror-copy")).toBeEnabled();
  await page.locator("#music-mirror").scrollIntoViewIfNeeded();
  await expect(page.locator("#gig-lock-heading")).toHaveText("Gig Lock");
  await expect(page.locator("#gig-lock-preview")).toBeVisible();
  await expect(page.locator("#gig-lock-apply")).toBeVisible();
  await expect(page.locator("#gig-lock-drop")).toBeVisible();
  await page.locator("#gig-lock-queue").scrollIntoViewIfNeeded();
  await expect(page.locator("#batch-heading")).toHaveText("Batch");
  await expect(page.locator("#batch-preview")).toBeDisabled();
  await expect(page.locator("#batch-preview")).toHaveAttribute("data-tooltip", /.+/);
  await expect(page.locator("#batch-apply")).toBeDisabled();
  await page.locator("#batch-queue").scrollIntoViewIfNeeded();
  await saveShot(page, "snapshots_list");
});

test("review restore lists crate membership and deleted crates", async ({ page }) => {
  await page.evaluate(() => {
    window.fetch = async (input, init) => {
      const url = String(input);
      const method = (init && init.method) || "GET";
      if (url.includes("/api/snapshots") && method === "POST") {
        return new Response(JSON.stringify({
          dry_run: true,
          crates: {
            added: [],
            removed: [],
            changed: [{
              name: "House",
              tracks_added: ["track.mp3"],
              tracks_removed: ["other.mp3"],
            }],
            unavailable: [],
          },
          deleted: { crates: [{ name: "Old" }], tracks: [], cues: [], grids: [] },
        }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response("{}", { status: 404 });
    };
  });
  await page.locator("#snapshots-panel").evaluate((node) => {
    if (node instanceof HTMLElement) node.hidden = false;
  });
  await page.getByRole("button", { name: "Review restore" }).click();
  await expect(page.locator("#snapshot-plan")).toContainText("House: tracks added track.mp3. tracks removed other.mp3");
  await expect(page.locator("#snapshot-plan")).toContainText("Deleted crates: 1. Old");
  await expect(page.locator("#snapshot-kept")).toHaveText(
    "Kept 0 crates and 0 tracks you added after this backup",
  );
  await expect(page.locator("#snapshot-exact")).toHaveText("Exact rewind");
  await expect(page.locator("#snapshot-exact")).toHaveAttribute(
    "data-tooltip",
    "Exact rewind removes 0 crates and 0 tracks added after this backup",
  );
  await expect(page.locator("#snapshot-touched")).toHaveText("What changed: master.sqlite");
  await saveShot(page, "snapshot_restore_plan");
});
