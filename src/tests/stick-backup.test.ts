import { afterEach, describe, expect, it } from "vitest";
import { hasStickBackupDest, stickBackupStatusText } from "../lib/gig/stick-backup-view";
import { setLocale, t } from "../lib/i18n";

describe("stick-backup-view", () => {
  afterEach(() => {
    setLocale("en");
  });

  it("requires a dest folder", () => {
    expect(hasStickBackupDest("")).toBe(false);
    expect(hasStickBackupDest(" /Volumes/Backup ")).toBe(true);
  });

  it("formats preview and verified status", () => {
    expect(
      stickBackupStatusText({
        fat_tolerance: true,
        copy_count: 2,
        skip_count: 1,
        mismatch_count: 0,
        last_backup: { dest: "/Volumes/Backup", at: "2026-11-20T14:30:00Z" },
      }),
    ).toContain("2");
    expect(
      stickBackupStatusText({
        written: true,
        verified: true,
        warning: "Stale database warning.",
        last_backup: { dest: "/Volumes/Backup", at: "2026-11-20T14:30:00Z" },
      }),
    ).toContain(t("stickBackup.verified"));
    expect(
      stickBackupStatusText({
        written: true,
        verified: true,
        warning: "Stale database warning.",
        last_backup: { dest: "/Volumes/Backup", at: "2026-11-20T14:30:00Z" },
      }),
    ).toContain("Stale database warning.");
    expect(stickBackupStatusText({ written: true, verified: false })).toBe(t("stickBackup.failed"));
    setLocale("es");
    const translated = stickBackupStatusText({
      written: true,
      verified: false,
      warning: "ENGLISH SERVER",
      warning_codes: ["stale", "unreadable"],
    });
    expect(translated).toContain(t("stickBackup.stale"));
    expect(translated).toContain(t("stickBackup.unreadable"));
    expect(translated).not.toContain("ENGLISH SERVER");
    expect(t("stickBackup.stale")).not.toBe(
      "This stick's Serato database is older than tracks on the stick. Tracks may be missing in Serato even though the files are there.",
    );
    expect(
      stickBackupStatusText({
        last_backup: { dest: "/Volumes/Backup", at: "2026-11-20T14:30:00Z" },
      }),
    ).toContain("/Volumes/Backup");
  });
});
