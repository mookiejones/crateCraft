/**
 * Backups home: how far crates are safe, one bar per backup, recently deleted crates.
 *
 * Restore creates a new crate. Audio files and cues inside files stay put.
 */

import Button from "@mui/material/Button";
import type { RestoreHome as RestoreHomeState } from "../lib/api-types";
import { t } from "../lib/i18n";
import { tips } from "../lib/ui/tooltip-strings";
import { tooltipRef } from "./tooltip-ref";

/**
 * Status, change strip, and the recently deleted crate list.
 *
 * @param home Server home. `files_restored` stays false.
 * @param onRestore Called with the snapshot id, path, and visible name.
 */
export function RestoreHome({
  home,
  onRestore,
}: {
  home: RestoreHomeState;
  onRestore: (snapshotId: string, path: string, name: string) => void;
}) {
  const status = home.safe_until
    ? t("snapshots.safeUntil", { time: home.safe_until })
    : t("snapshots.safeUntilNone");
  return (
    <section id="restore-home" aria-labelledby="restore-deleted-heading">
      <p id="restore-safe-until" role="status">{status}</p>
      <p id="restore-files-note">{t("snapshots.filesNotRestored")}</p>
      <div
        id="snapshot-strip"
        role="img"
        aria-label={t("snapshots.stripLabel")}
        ref={tooltipRef(tips.snapshotStrip)}
      >
        {home.strip.map((bar) => (
          <span
            key={bar.id}
            className="snapshot-strip-bar"
            data-deleted={bar.deleted ? "true" : "false"}
            style={{ flexGrow: Math.max(bar.change, 1) }}
            aria-label={bar.deleted
              ? t("snapshots.stripDeleted", { time: bar.created, change: bar.change })
              : t("snapshots.stripBar", {
                time: bar.created,
                change: bar.change,
                crates: bar.crates,
              })}
          />
        ))}
      </div>
      <h3 id="restore-deleted-heading">{t("snapshots.recentlyDeleted")}</h3>
      {home.deleted.length === 0 ? (
        <p id="restore-deleted-empty">{t("snapshots.recentlyDeletedEmpty")}</p>
      ) : (
        <ul id="restore-deleted">
          {home.deleted.map((row) => (
            <li key={`${row.snapshot_id}:${row.path}`}>
              <span>{row.restore_name}</span>
              <Button
                id={`restore-crate-${row.path.replace(/\//g, "-")}`}
                type="button"
                size="small"
                ref={tooltipRef(tips.restoreCrate)}
                onClick={() => {
                  onRestore(row.snapshot_id, row.path, row.restore_name);
                }}
              >
                {t("snapshots.restore")}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
