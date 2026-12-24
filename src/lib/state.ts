/**
 * Page state for the library screen.
 *
 * The server remains the source of truth. This object is the last payload
 * plus the view the user has open. ROW matches --row in app.css.
 * FILE_ROW matches --file-row.
 */

import type {
  Crate,
  CratePin,
  DuplicateGroup,
  FileCrumb,
  FileEntry,
  FileRoot,
  LibraryRoot,
  HistorySession,
  OperationEntry,
  PendingUndo,
  LibraryCopies,
  PresetRecord,
  SeratoStatus,
  DriveBackup,
  SnapshotInfo,
  TrashItem,
  Track,
} from "./api-types";
import type { MessageKey } from "./i18n";

// Row height in pixels. It matches --row in app.css. The painter divides
// the scroll offset by this value, so the two must stay equal.
export const ROW = 36;
export const FILE_ROW = 44;
export const ROOT_ROW = 64;

// The second item is the message key for the color name.
export const COLORS: Array<[number, MessageKey]> = [
  [0xffffff, "color.none"],
  [0xcc0000, "color.red"],
  [0xff8800, "color.orange"],
  [0xffcc00, "color.yellow"],
  [0x33aa55, "color.green"],
  [0x2255cc, "color.blue"],
  [0x8833cc, "color.purple"],
  [0xe23b8a, "color.pink"],
];

export const COLOR_NAMES: Record<string, number> = {
  none: 0xffffff,
  red: 0xcc0000,
  orange: 0xff8800,
  yellow: 0xffcc00,
  green: 0x33aa55,
  blue: 0x2255cc,
  purple: 0x8833cc,
  pink: 0xe23b8a,
};

export interface PageState {
  tracks: Track[];
  byId: Map<number, Track>;
  crates: Crate[];
  crateTracks: Map<number, Set<number>>;
  /** Preset crates of this space, keyed by crate id. */
  presets: Record<string, PresetRecord>;
  /** Verified live library plus complete snapshots. */
  copies: LibraryCopies | null;
  /** Pinned crates of this space, from crate-pins.json beside settings. */
  cratePins: CratePin[];
  rootId: number | null | undefined;
  activeCrate: number | "all";
  secondCrate: number | "all";
  splitCrates: boolean;
  focusedPane: "a" | "b";
  query: string;
  /** Picker value: empty is all fields, otherwise one TextSearchField. */
  searchField: string;
  crateQuery: string;
  crateSort: string;
  sort: string;
  sortDir: number;
  /** Rank of each id under Sort by sound (#541), or null when not active. */
  soundOrder: Map<number, number> | null;
  /** Sort to put back when Sort by sound is undone. */
  soundPrevious: { sort: string; sortDir: number } | null;
  selectedId: number | null;
  request: number;
  expanded: Set<number | "all">;
  space: string;
  mode: string;
  writable: boolean;
  serato: SeratoStatus | null | undefined;
  historySessions: HistorySession[];
  historyId: number | null;
  entries: Track[];
  duplicateIds: Set<number> | null;
  duplicateGroups: DuplicateGroup[];
  duplicateSpace: string;
  telemetryConsent: boolean | null;
  telemetryConfigured: boolean;
  wizardComplete: boolean;
  filesPath: string;
  filesParent: string | null;
  filesEntries: FileEntry[];
  filesSelected: Set<string>;
  filesPick: "move" | "move_folder" | null;
  filesPickPaths: string[];
  filesPickSource: string;
  filesLoading: boolean;
  filesError: string;
  filesMessage: string;
  filesTruncated: boolean;
  filesAtRoots: boolean;
  filesRoots: LibraryRoot[];
  filesRoot: FileRoot | null;
  filesBreadcrumb: FileCrumb[];
  filesElsewhere: boolean;
  filesActive: number;
  filesQuery: string;
  filesSearching: boolean;
  snapshots: SnapshotInfo[];
  trash: TrashItem[];
  driveBackup: DriveBackup | null;
  operations: OperationEntry[];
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
  gigToken: number;
  cloudToken: number;
  driftToken: number;
  octaveToken: number;
  flacseekToken: number;
  playersToken: number;
  stickToken: number;
  healthToken: number;
  statsToken: number;
  scanToken: number;
  bitrateToken: number;
  tagsToken: number;
  lostToken: number;
  energyToken: number;
  reanalyzeToken: number;
  audioToken: number;
  gainToken: number;
  keychangeToken: number;
  carriedToken: number;
  brokenToken: number;
  liveToken: number;
  engineToken: number;
  streamsToken: number;
  compareToken: number;
  view: Track[];
  viewB: Track[];
}

export const state: PageState = {
  tracks: [],
  byId: new Map(),
  crates: [],
  crateTracks: new Map(),
  presets: {},
  copies: null,
  cratePins: [],
  rootId: null,
  activeCrate: "all",
  secondCrate: "all",
  splitCrates: false,
  focusedPane: "a",
  query: "",
  searchField: "",
  crateQuery: "",
  crateSort: "order",
  sort: "name",
  sortDir: 1,
  soundOrder: null,
  soundPrevious: null,
  selectedId: null,
  request: 0,
  expanded: new Set(),
  space: "Serato Library",
  mode: "crates",
  writable: false,
  serato: null,
  historySessions: [],
  historyId: null,
  entries: [],
  duplicateIds: null,
  duplicateGroups: [],
  duplicateSpace: "",
  telemetryConsent: null,
  telemetryConfigured: false,
  wizardComplete: false,
  filesPath: "",
  filesParent: null,
  filesEntries: [],
  filesSelected: new Set(),
  filesPick: null,
  filesPickPaths: [],
  filesPickSource: "",
  filesLoading: false,
  filesError: "",
  filesMessage: "",
  filesTruncated: false,
  filesAtRoots: false,
  filesRoots: [],
  filesRoot: null,
  filesBreadcrumb: [],
  filesElsewhere: false,
  filesActive: 0,
  filesQuery: "",
  filesSearching: false,
  snapshots: [],
  trash: [],
  driveBackup: null,
  operations: [],
  operationsLoading: false,
  operationsError: "",
  snapshotLoading: false,
  snapshotError: "",
  snapshotMessage: "",
  snapshotUndo: null,
  writeBlock: "",
  writeBlockCode: "",
  writeBlockParams: null,
  seratoRunning: false,
  snapshotPlanId: "",
  gigToken: 0,
  cloudToken: 0,
  driftToken: 0,
  octaveToken: 0,
  flacseekToken: 0,
  playersToken: 0,
  stickToken: 0,
  healthToken: 0,
  statsToken: 0,
  scanToken: 0,
  bitrateToken: 0,
  tagsToken: 0,
  lostToken: 0,
  energyToken: 0,
  reanalyzeToken: 0,
  audioToken: 0,
  gainToken: 0,
  keychangeToken: 0,
  carriedToken: 0,
  brokenToken: 0,
  liveToken: 0,
  engineToken: 0,
  streamsToken: 0,
  compareToken: 0,
  view: [],
  viewB: [],
};
