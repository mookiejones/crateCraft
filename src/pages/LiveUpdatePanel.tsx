/**
 * Live Update: each smart crate's flag, and a confirm step.
 *
 * Check again, Turn off, Turn on, and Undo stay in the HTML bar. The
 * engine is live-update.ts.
 */

import Button from "@mui/material/Button";
import type { LiveUpdateCrate, LiveUpdatePlan } from "../lib/api-types";
import { tooltipRef } from "../components/tooltip-ref";
import { t } from "../lib/i18n";
import { tips } from "../lib/ui/tooltip-strings";

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

function flagLabel(crate: LiveUpdateCrate): string {
  if (crate.live_updates === true) return t("live.flag.on");
  if (crate.live_updates === false) return t("live.flag.off");
  return t("live.flag.unknown");
}

function countLabel(count: number | null, known: "live.rules" | "live.matches", unknown: "live.rulesUnknown" | "live.matchesUnknown"): string {
  if (count === null) return t(unknown);
  return t(known, { count });
}

/**
 * Counts, the crate list, and Confirm after a preview.
 */
export function LiveUpdatePanel({
  payload,
  selected,
  pending,
  writable,
  onToggle,
}: {
  payload: LiveUpdatePlan;
  selected: ReadonlySet<number>;
  pending: boolean | null;
  writable: boolean;
  onToggle: (id: number) => void;
}) {
  const crates = payload.crates || [];
  const chosen = crates.filter((crate) => {
    if (pending === null || !crate.toggleable || !selected.has(crate.id)) return false;
    return crate.live_updates !== pending;
  });

  return (
    <>
      <p className="gig-note">
        {crates.length
          ? t("live.summary", { checked: payload.checked, count: payload.heavy })
          : t("live.empty")}
      </p>
      {crates.length
        ? <p className="gig-note">{t("live.threshold", { rules: payload.heavy_rules, matches: payload.heavy_matches })}</p>
        : null}
      {crates.length
        ? crates.map((crate) => (
          <label key={crate.id} className="gig-note" style={{ display: "flex", alignItems: "center", gap: 8, minHeight: 44 }}>
            {crate.toggleable
              ? (
                <input
                  type="checkbox"
                  data-live-id={crate.id}
                  checked={selected.has(crate.id)}
                  aria-label={crate.name}
                  ref={tooltipRef(tips.livePick)}
                  onChange={() => onToggle(crate.id)}
                />
              )
              : null}
            <span>
              <strong>{crate.path}</strong>
              {" — "}
              {flagLabel(crate)}
              {" — "}
              {countLabel(crate.rule_count, "live.rules", "live.rulesUnknown")}
              {" — "}
              {countLabel(crate.match_count, "live.matches", "live.matchesUnknown")}
              {crate.heavy ? ` — ${t("live.heavy")}` : ""}
              {crate.toggleable ? "" : ` — ${t("live.unknownNote")}`}
            </span>
          </label>
        ))
        : <p className="gig-note">{t("live.empty")}</p>}
      {pending !== null && chosen.length
        ? (
          <>
            <p className="gig-note">
              {pending
                ? t("live.previewOn", { count: chosen.length })
                : t("live.previewOff", { count: chosen.length })}
            </p>
            <Button
              type="button"
              size="small"
              variant="outlined"
              sx={BUTTON_SX}
              data-live-action="confirm"
              disabled={!writable}
              ref={tooltipRef(pending ? tips.liveConfirmOn : tips.liveConfirmOff)}
            >
              {pending ? t("live.confirmOn") : t("live.confirmOff")}
            </Button>
          </>
        )
        : null}
    </>
  );
}
