/**
 * Engine crates: missing or stale legacy files, and a confirm step.
 *
 * Check again, Repair, and Undo stay in the HTML bar. The engine is
 * engine-crates.ts.
 */

import Button from "@mui/material/Button";
import type { EngineCratesPlan } from "../lib/api-types";
import { tooltipRef } from "../components/tooltip-ref";
import { t } from "../lib/i18n";
import { tips } from "../lib/ui/tooltip-strings";

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

function statusLabel(status: string): string {
  if (status === "missing") return t("engine.status.missing");
  if (status === "stale") return t("engine.status.stale");
  if (status === "unreadable") return t("engine.status.unreadable");
  return t("engine.status.inSync");
}

/**
 * Counts, the crate list, and Confirm after a preview.
 */
export function EngineCratesPanel({
  payload,
  pending,
  writable,
}: {
  payload: EngineCratesPlan;
  pending: boolean;
  writable: boolean;
}) {
  const crates = payload.crates || [];
  const databases = (payload.databases || []).filter((row) => row.status !== "in_sync");

  return (
    <>
      <p className="gig-note">{payload.unverified}</p>
      <p className="gig-note">
        {crates.length || databases.length
          ? t("engine.summary", {
            checked: payload.checked,
            missing: payload.missing,
            stale: payload.stale,
            synced: payload.in_sync,
          })
          : t("engine.empty")}
      </p>
      {crates.map((crate) => (
        <p key={`${crate.folder}-${crate.id}`} className="gig-note">
          <strong>{crate.path}</strong>
          {" — "}
          {crate.folder}
          {" — "}
          {statusLabel(crate.status)}
        </p>
      ))}
      {databases.map((row) => (
        <p key={row.folder} className="gig-note">
          {t("engine.database", { folder: row.folder, status: statusLabel(row.status) })}
        </p>
      ))}
      {pending && (crates.length || databases.length)
        ? (
          <>
            <p className="gig-note">{t("engine.preview", { count: crates.length })}</p>
            <Button
              type="button"
              size="small"
              variant="outlined"
              sx={BUTTON_SX}
              data-engine-action="confirm"
              disabled={!writable}
              ref={tooltipRef(tips.engineConfirm)}
            >
              {t("engine.confirm")}
            </Button>
          </>
        )
        : null}
    </>
  );
}
