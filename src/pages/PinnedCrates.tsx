/**
 * Pinned crates strip above the crate tree (#545).
 *
 * One click opens a pinned crate. The × button unpins it. Neither one
 * writes a Serato crate or the database. Pins whose crate is gone are
 * already left out by the snapshot.
 */

import { useCrates } from "../containers/CrateContext";
import type { PinnedRow } from "../lib/crates/crate-store";
import { colorHex } from "../lib/format";
import { formatNumber, t } from "../lib/i18n";
import { openPinnedCrate, unpinCrateTip } from "../lib/ui/tooltip-strings";
import { tooltipRef } from "../components/tooltip-ref";

function PinnedItem({ row }: { row: PinnedRow }) {
  const crates = useCrates();
  const hex = colorHex(row.color);
  return (
    <li className="pinned-row">
      <button
        type="button"
        className="pinned-crate"
        data-id={String(row.id)}
        aria-current={row.selected ? "true" : undefined}
        ref={tooltipRef(openPinnedCrate(row.name))}
        onClick={(event) => crates.select(row.id, event.nativeEvent)}
      >
        <span className="name">
          {hex ? <span className="swatch" style={{ background: hex }} /> : null}
          {row.name}
        </span>
        <span className="meta">{formatNumber(row.count)}</span>
      </button>
      <button
        type="button"
        className="pinned-unpin"
        data-id={String(row.id)}
        aria-label={t("cratePins.unpinNamed", { name: row.name })}
        ref={tooltipRef(unpinCrateTip(row.name))}
        onClick={() => crates.togglePin(row.id)}
      >
        <span aria-hidden="true">×</span>
      </button>
    </li>
  );
}

/**
 * Bookmarks row for pinned crates. Renders nothing when no crate is pinned.
 */
export function PinnedCrates() {
  const crates = useCrates();
  if (!crates.pinned.length) return null;
  return (
    <nav className="pinned-crates" aria-labelledby="pinned-crates-heading">
      <h2 id="pinned-crates-heading" className="pinned-heading">
        {t("cratePins.heading")}
      </h2>
      <ul>
        {crates.pinned.map((row) => (
          <PinnedItem key={row.id} row={row} />
        ))}
      </ul>
    </nav>
  );
}
