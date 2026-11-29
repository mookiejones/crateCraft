/**
 * Stick check: coverage never passes when unchecked, and new controls
 * have tooltips that are not the control's name.
 */

import { describe, expect, it } from "vitest";
import { applyStaticTooltips } from "../lib/ui/tooltip";
import { coverageMark } from "../lib/gig/stick-health-view";
import { t } from "../lib/i18n";
import { installPage } from "./test-page";

describe("stick health view", () => {
  it("does not mark an unchecked coverage row as a pass", () => {
    expect(coverageMark({ state: "unchecked", passed: true })).toBe("unchecked");
    expect(coverageMark({ state: "unchecked", passed: false })).toBe("unchecked");
    expect(coverageMark({ state: "checked", passed: false })).toBe("fail");
    expect(coverageMark({ state: "checked", passed: true })).toBe("pass");
  });

  it("gives Stick check controls tooltips that differ from their labels", () => {
    installPage();
    applyStaticTooltips(document);
    const tab = document.querySelector<HTMLElement>('[data-view="stick"]');
    const before = document.getElementById("stick-before-export");
    const run = document.getElementById("stick-run");
    const drive = document.getElementById("stick-drive");
    expect(tab?.dataset.tooltipKey).toBe("tooltip.viewStick");
    expect(before?.dataset.tooltipKey).toBe("tooltip.stickBeforeExport");
    expect(run?.dataset.tooltipKey).toBe("tooltip.stickRun");
    expect(drive?.dataset.tooltipKey).toBe("tooltip.stickDrive");
    for (const node of [tab, before, run, drive]) {
      expect(node?.dataset.tooltip?.trim().length).toBeGreaterThan(10);
      const label = (node?.getAttribute("aria-label") || node?.textContent || "").trim();
      expect(node?.dataset.tooltip).not.toBe(label);
    }
    expect(t("tooltip.viewStick")).not.toBe(t("view.stick"));
    expect(t("tooltip.stickRun")).not.toBe(t("stick.run"));
    expect(t("tooltip.stickBeforeExport")).not.toBe(t("stick.beforeExport"));
    expect(t("tooltip.stickDrive")).not.toBe(t("stick.driveLabel"));
    const buttons = [...document.querySelectorAll("#stick-panel button")].map((node) => node.textContent?.trim());
    expect(buttons).not.toContain("Format");
  });
});
