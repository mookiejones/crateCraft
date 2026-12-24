/**
 * Shared Before a gig state for the gig check, Cloud-only, Tempo drift, BPM check, and Won't play.
 *
 * Fetch stays in `gig.ts`, `cloud.ts`, `drift.ts`, `octave.ts`, and `players.ts`. This context is the one React
 * read path. Providers subscribe to those engines so both screens see
 * the same snapshots.
 */

import { createContext, useContext, type ReactNode } from "react";
import type { BpmSanityReport, CloudFilesReport, FlacSeekReport, GigReport, PlayerCompatReport, StickDriveRow, StickHealthReport, TempoDriftReport } from "../lib/api-types";
import type { PortableSnapshot } from "../lib/gig/portable";

export type GigSnapshot = {
  report: GigReport | null;
  stepIndex: number;
  checkedAt: Date | null;
};

export type DriftSnapshot = {
  report: TempoDriftReport | null;
  scope: string;
};

export type OctaveSnapshot = {
  report: BpmSanityReport | null;
  scope: string;
  busy: boolean;
};

export type FlacSeekSnapshot = {
  report: FlacSeekReport | null;
  scope: string;
  busy: boolean;
};

export type PlayersSnapshot = {
  report: PlayerCompatReport | null;
  scope: string;
  show: string;
};

export type CloudSnapshot = {
  report: CloudFilesReport | null;
  scope: string;
};

export type StickSnapshot = {
  report: StickHealthReport | null;
  drives: StickDriveRow[];
  status: string;
  busy: boolean;
};

export type { PortableSnapshot };

export type GigContextValue = {
  gig: GigSnapshot;
  cloud: CloudSnapshot;
  drift: DriftSnapshot;
  octave: OctaveSnapshot;
  flacseek: FlacSeekSnapshot;
  players: PlayersSnapshot;
  portable: PortableSnapshot;
  stick: StickSnapshot;
  nextStep: () => void;
  backStep: () => void;
  exit: () => void;
  /** Check again and measure loudness for files with no cached value (#544). */
  measureLoudness: () => void;
};

const GigContext = createContext<GigContextValue | null>(null);

/**
 * Supply one Before a gig snapshot to a React tree.
 *
 * @param value Current snapshots and the step actions.
 * @param children Tree that may call `useGig`.
 */
export function GigStateProvider({
  value,
  children,
}: {
  value: GigContextValue;
  children: ReactNode;
}) {
  return <GigContext value={value}>{children}</GigContext>;
}

/**
 * Read the shared gig check, Cloud-only, Tempo drift, BPM check, and Won't play snapshots.
 *
 * Throws when no `GigStateProvider` is above this component.
 *
 * @returns The snapshots and step actions for this island.
 */
export function useGig(): GigContextValue {
  const value = useContext(GigContext);
  if (value === null) {
    throw new Error("useGig must be used within GigStateProvider");
  }
  return value;
}
