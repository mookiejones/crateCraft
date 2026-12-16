/**
 * Shared snapshot list and restore-plan state.
 *
 * The engine stays in `restore.ts`. This context is the one React read
 * path. Providers subscribe so the list and the restore dialog see the
 * same snapshot.
 */

import { createContext, useContext, type ReactNode } from "react";
import type {
  DriveBackup,
  OperationEntry,
  PendingUndo,
  RestoreHome,
  RestorePlan,
  SnapshotInfo,
  TrashItem,
} from "../lib/api-types";
import type { MessageKey } from "../lib/i18n";

export type RestorePart = "database" | "drives" | "frames" | "secrets";

export type SnapshotsSnapshot = {
  snapshots: readonly SnapshotInfo[];
  trash: readonly TrashItem[];
  driveBackup: DriveBackup | null;
  operations: readonly OperationEntry[];
  operationsLoading: boolean;
  operationsError: string;
  snapshotLoading: boolean;
  snapshotError: string;
  snapshotMessage: MessageKey | "";
  snapshotUndo: PendingUndo | null;
  writeBlock: string;
  writeBlockCode: string;
  writeBlockParams: Record<string, string | number> | null;
  seratoRunning: boolean;
  snapshotPlanId: string;
  plan: RestorePlan | null;
  planOpen: boolean;
  includeSpotifyAnalysis: boolean;
  includeSecrets: boolean;
  restoreDatabase: boolean;
  restoreDrives: boolean;
  restoreFrames: boolean;
  restoreSecrets: boolean;
  feedbackOpen: boolean;
  feedbackReceiptId: string;
  feedbackMissing: boolean;
  feedbackNote: string;
  feedbackReceiptSummary: string;
  feedbackStatus: string;
  feedbackBusy: boolean;
  planStatus: string;
  taking: boolean;
  backingDrives: boolean;
  confirming: boolean;
  driveNoteError: string;
  statusOverride: string;
  home: RestoreHome;
};

export type SnapshotsContextValue = SnapshotsSnapshot & {
  loadSnapshots: () => Promise<void>;
  loadOperations: () => Promise<void>;
  takeSnapshot: () => Promise<void>;
  pruneSnapshot: (snapshotId: string) => Promise<void>;
  labelSnapshot: (snapshotId: string, label: string) => Promise<void>;
  holdSnapshot: (snapshotId: string, held: boolean) => Promise<void>;
  compareSnapshot: (snapshotId: string) => Promise<void>;
  restoreTrash: (itemId: string) => Promise<void>;
  cancelTrash: (itemId: string) => Promise<void>;
  purgeTrash: (itemId: string) => Promise<void>;
  backupDriveCrates: () => Promise<void>;
  openSnapshotPlan: (snapshotId: string) => Promise<void>;
  setIncludeSpotifyAnalysis: (include: boolean) => Promise<void>;
  setIncludeSecrets: (include: boolean) => void;
  setRestorePart: (part: RestorePart, on: boolean) => void;
  setFeedbackMissing: (missing: boolean) => void;
  setFeedbackNote: (note: string) => void;
  viewRestoreReceipt: () => Promise<void>;
  submitRestoreFeedback: () => Promise<void>;
  dismissRestoreFeedback: () => void;
  confirmSnapshotRestore: (exact?: boolean, confirmDifferent?: boolean) => Promise<void>;
  restoreCrate: (snapshotId: string, path: string, name: string) => Promise<void>;
  closePlan: () => void;
  failSnapshots: (error: unknown) => void;
  setSnapshotDialogStatus: (message: string) => void;
};

const SnapshotsContext = createContext<SnapshotsContextValue | null>(null);

/**
 * Supply one snapshot list to a React tree.
 *
 * @param value Current list, plan, and the engine actions.
 * @param children Tree that may call `useSnapshots`.
 */
export function SnapshotsProvider({
  value,
  children,
}: {
  value: SnapshotsContextValue;
  children: ReactNode;
}) {
  return <SnapshotsContext value={value}>{children}</SnapshotsContext>;
}

/**
 * Read the shared snapshots view.
 *
 * Throws when no `SnapshotsProvider` is above this component.
 *
 * @returns The list, plan, and actions for this island.
 */
export function useSnapshots(): SnapshotsContextValue {
  const value = useContext(SnapshotsContext);
  if (value === null) {
    throw new Error("useSnapshots must be used within SnapshotsProvider");
  }
  return value;
}
