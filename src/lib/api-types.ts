/**
 * JSON shapes the page reads from the local library server.
 *
 * These types describe the fields the screen uses. They are not a second
 * copy of the database schema. A missing key is undefined at runtime, and
 * the page already treats that as empty.
 */

export interface LibraryGeneration {
  kind?: string;
  source?: string;
  version?: string;
  build?: string;
  newest_version?: string;
  database?: string;
  log_name?: string;
  mounted?: boolean | null;
  downgrade?: boolean;
  confirmed?: boolean | null;
  reason?: string;
  install_version?: string;
}

export interface SeratoStatus {
  writable?: boolean;
  message?: string;
  file_manager?: string;
  open?: boolean;
  /** Stable code when `message` is a translated notice. */
  code?: string;
  /** Placeholder values for `code`, such as the Serato build. */
  params?: Record<string, string>;
  /** Serato 4, Serato 5, or unknown, and why that was chosen. */
  generation?: LibraryGeneration;
  /** Windows Controlled folder access. Missing before the server answers. */
  controlled_folder_access?: "off" | "on" | "audit" | "unknown" | "unsupported";
  /** True when a Serato DJ process is running. Missing before the server answers. */
  serato_running?: boolean;
}

/**
 * Read-time notice when Serato has not flushed today's crates.
 *
 * `crates` are the names on disk in `_Serato_` at the moment of the read.
 * A crate that exists only in Serato's memory is not listed.
 */
export interface SessionFlush {
  serato_open?: boolean;
  crates_pending_flush?: boolean;
  code?: string;
  message?: string;
  may_miss?: string;
  crates?: string[];
}

export interface EditFields {
  color?: number | string | null;
  rating?: number | string | null;
  is_beatgrid_locked?: boolean | number | string | null;
  portable_id?: string;
  [key: string]: string | number | boolean | null | undefined;
}

export interface Marker {
  color?: string;
  start_ms?: number | string;
  end_ms?: number | string;
  name?: string;
  index?: number;
  locked?: boolean;
  position?: number | string | null;
  /** Stored beatgrid time in seconds. The panel string is `position`. */
  position_seconds?: number;
  bpm?: number | string | null;
  beats?: number | string | null;
}

export interface Flip {
  enabled?: boolean;
  name?: string;
  index?: number;
}

export interface CopyRow {
  id?: number;
  file?: string;
  bitrate?: number | string;
  missing?: boolean;
  crates?: string;
  play_count?: number | null;
}

export interface MembershipCrate {
  id: number;
  name?: string;
  smart?: boolean;
}

export type TrackValue =
  | string
  | number
  | boolean
  | null
  | SeratoStatus
  | EditFields
  | Marker[]
  | Flip[]
  | CopyRow[]
  | MembershipCrate[]
  | FieldGroup[]
  | number[]
  | string[];

export interface Track {
  id: number;
  name?: string;
  artist?: string;
  album?: string;
  genre?: string;
  key?: string;
  file?: string;
  title?: string;
  bpm?: number | string | null;
  length?: string;
  length_ms?: number | string | null;
  color?: number | string | null;
  emoji?: string;
  missing?: boolean;
  /** Unplugged-drive track. Distinct from `missing`. */
  offline?: boolean;
  /** Drive name when `offline` is set. */
  offline_drive?: string;
  /** Live reason: streaming, drive offline, file missing, no path, or unknown. */
  unplayable_reason?: string | null;
  stems?: boolean;
  entry?: boolean;
  deck?: string;
  played?: string;
  start?: number | string | null;
  file_size?: number | string | null;
  file_on_disk?: boolean;
  in_prepare?: boolean;
  play_count?: number | null;
  /** Serato star rating 0–1. The Energy column uses Grouping `Energy N` when set, otherwise this 1–5 map. */
  rating?: number | null;
  /** Unix seconds when the library row was added. */
  time_added?: number | string | null;
  /** Latest played history_entry.start_time, or null. */
  last_played?: number | string | null;
  /**
   * Cue points in the file. True when a cue was read, false when the file
   * was read and the cue list was empty, null when the file was not read.
   * Loops do not count. Omitted on history rows.
   */
  has_cues?: boolean | null;
  /**
   * True only when cues, analysis, and the file are all present. Null when
   * any check is unknown. Omitted on history rows.
   */
  prepped?: boolean | null;
  /** Known-false piece names: cues, analysed, file. */
  prepped_missing?: string[];
  /** Unknown piece names, in that same order. */
  prepped_unknown?: string[];
  /** Analysis bit or beatgrid. Null when neither was read. */
  analysed?: boolean | null;
  /** File opened for reading. Null when the check was skipped. */
  file_present?: boolean | null;
  comments?: string;
  grouping?: string;
  composer?: string;
  resolved_path?: string;
  crate_ids?: number[];
  serato?: SeratoStatus | null;
  edit?: EditFields;
  cues?: Marker[];
  loops?: Marker[];
  flips?: Flip[];
  beatgrid?: Marker[];
  beatgrid_warning?: string | null;
  beatgrid_warning_code?: string | null;
  markers_found?: boolean;
  markers_unavailable?: boolean;
  copies?: CopyRow[];
  crates?: MembershipCrate[] | string;
  groups?: FieldGroup[];
  asset_id?: number;
  notes?: string;
  start_time?: number | string | null;
  added?: number;
  order?: number;
  bitrate?: number | string;
  [key: string]: TrackValue | undefined;
}

export interface Crate {
  id: number;
  name: string;
  parent?: number | null;
  depth?: number;
  smart?: boolean;
  expanded?: boolean;
  tracks?: number[];
  color?: number | string | null;
  rules?: SmartCrateRules | null;
  count?: number | null;
  childCount?: number;
  holds?: boolean;
  added?: number;
  order?: number;
  drive_status?: string;
  drive_name?: string;
}

/** One pinned crate from GET or POST /api/crate-pins. */
export interface CratePin {
  id: number;
  added: number | null;
  name: string;
}

/** GET or POST /api/crate-pins. */
export interface CratePinsReply {
  space: string;
  pins: CratePin[];
}

export interface SmartRule {
  field?: string;
  operator?: string;
  attribute?: string;
  operation?: string;
  value?: string | number | null;
}

export interface SmartCrateRules {
  rules?: SmartRule[];
  conjunction?: string;
}

export interface DetailField {
  label?: string;
  column?: string;
  display: string;
  value?: string | number | null;
}

export interface FieldGroup {
  name?: string;
  fields: DetailField[];
}

export interface RelatedHit {
  title?: string;
  name?: string;
  artist?: string;
  key?: string;
  bpm?: number | string | null;
  asset_id?: number;
  in_library?: boolean;
}

/** One STRING, UINT32, or TIME predicate in a custom-rule preset. */
export type RuleLeaf =
  | { attribute: string; operation: string; value: string | number }
  | { attribute: string; operation: string; partial_date: number };

/** One extra nesting level of custom rules. Groups hold only leaves. */
export type RuleGroup = { conjunction: "AND" | "OR"; rules: RuleLeaf[] };

/** A crate preset as POST /api/smart-preset stores it. */
export type PresetSpec =
  | { kind: "harmonic"; key: string; crate?: number }
  | { kind: "bpm"; bpm: number; range: number; crate?: number }
  | { kind: "unplayed"; months: number; crate?: number }
  | { kind: "rules"; conjunction: "AND" | "OR"; rules: Array<RuleLeaf | RuleGroup>; crate?: number };

/** Kind of crate tree POST /api/crate-tree builds. */
export type CrateTreeKind = "bpm" | "key" | "genre" | "family";

/** A crate tree as POST /api/crate-tree stores it. */
export type CrateTreeSpec =
  | { kind: "bpm"; low: number; high: number; width: number; step: number; crate?: number }
  | { kind: "key"; crate?: number }
  | { kind: "genre"; min_tracks: number; limit: number; crate?: number }
  | { kind: "family"; min_tracks: number; limit: number; crate?: number };

/** One remembered preset crate in GET /api/library. */
export interface PresetRecord {
  preset: PresetSpec;
  updated?: number | null;
}

/** One verified destination in GET /api/library `copies`. */
export interface LibraryCopyDestination {
  kind: string;
  name: string;
  id?: string;
}

/** Library-level copy count. Distinct from per-track `copies` on a track. */
export interface LibraryCopies {
  verified: number;
  min_copies: number;
  destinations: LibraryCopyDestination[];
}

/** GET /api/gig-checklist. Automatic steps are never done unless a saved check passed. */
export interface GigChecklistCoverage {
  id?: string;
  state?: string;
}

export interface GigChecklistItem {
  id?: "backup" | "export" | "read_back" | "second" | "prep" | "decks" | "spare";
  phase?: string;
  kind?: "auto" | "manual";
  status?: "done" | "open" | "attention";
  reason?: string;
  checked_at?: string | null;
  missing_count?: number | null;
  dest_name?: string | null;
  coverage?: GigChecklistCoverage[];
  note?: string;
  view?: string;
}

export interface GigChecklistPhase {
  id?: string;
  items?: GigChecklistItem[];
}

export interface GigChecklistReport {
  writes?: boolean;
  offline?: boolean;
  ready?: number;
  total?: number;
  percent?: number;
  next?: { id?: string; view?: string } | null;
  phases?: GigChecklistPhase[];
  error?: string;
  code?: string;
}

/** GET and POST /api/serato-rollback. */
export interface SeratoRollbackTrack {
  id?: number;
  title?: string;
  artist?: string;
}

export interface SeratoRollbackReport {
  preview?: boolean;
  written?: boolean;
  uninstalls?: boolean;
  downgrade_safe?: boolean;
  flexible_only_safe?: boolean;
  lucid_parsed?: boolean;
  serato_running?: boolean;
  snapshot_allowed?: boolean;
  archive_url?: string;
  promise?: string;
  promise_source?: string;
  hardware_note?: string;
  flexible_only?: SeratoRollbackTrack[];
  flexible_only_count?: number;
  skipped_count?: number;
  snapshot_id?: string | null;
  complete?: boolean;
  master?: boolean;
  root?: boolean;
  error?: string;
  code?: string;
}

/** GET /api/stale-stick. The saved file omits crates and passed. */
export interface StaleStickMissing {
  track?: string;
  path?: string;
  code?: string;
}

export interface StaleStickCrate {
  name?: string;
  missing?: StaleStickMissing[];
}

export interface StaleStickReport {
  id?: string;
  checked_at?: string;
  stick?: string;
  target?: string;
  missing_count?: number;
  coverage?: Record<string, string>;
  passed?: Record<string, boolean>;
  crates?: StaleStickCrate[];
  error?: string;
}

/** GET /api/usb-playlist-drift. Read-only compare of the two stick libraries. */
export interface UsbPlaylistDriftFinding {
  kind?: string;
  name?: string;
  path?: string;
  library?: string;
  detail?: string;
  device_tracks?: string[];
  onelibrary_tracks?: string[];
}

export interface UsbPlaylistDriftReport {
  writes?: boolean;
  merge?: boolean;
  stick?: string;
  device_library?: string;
  onelibrary?: string;
  in_sync?: boolean;
  findings?: UsbPlaylistDriftFinding[];
  fix?: string;
  export_hunch?: string;
  export_hunch_verified?: boolean;
  unchanged?: boolean;
  onelibrary_players?: string[];
  onelibrary_players_verified?: boolean;
  convert_step?: boolean;
  error?: string;
}

/** One crate djay leaves out or shows empty. */
export interface DjayCrateRow {
  id: number;
  name: string;
  space: string;
  /** `video_space` or `all_tracks_hidden`. */
  reason: string;
  tracks: number;
}

/** One track djay does not list. */
export interface DjayTrackRow {
  id: number;
  name: string;
  artist: string;
  file: string;
  /** `no_portable_id`. */
  reason: string;
}

/** One track whose Serato cues djay may not show. */
export interface DjayCueRow {
  id: number;
  name: string;
  artist: string;
  file: string;
  /** Cue count, or null when the track has no stored path. */
  cues: number | null;
  /** `track_hidden` or `format_unconfirmed`. */
  reason: string;
}

/** The cue pass for one crate. */
export interface DjayCueReport {
  checked: number;
  unread: number;
  tracks: DjayCueRow[];
}

/** GET /api/djay-view. Read-only. */
export interface DjayViewReport {
  djay_version: string;
  found: boolean;
  /** `matches` or `column_missing`. */
  membership_query: string;
  crate: number | null;
  crate_count: number;
  track_count: number;
  crates: DjayCrateRow[];
  tracks: DjayTrackRow[];
  hidden_tracks: number;
  /** Null when no crate was chosen. */
  cues: DjayCueReport | null;
  reads: string[];
  not_read: string[];
  error?: string;
}

export interface LibraryPayload {
  tracks: Track[];
  crates: Crate[];
  root_id?: number | null;
  serato?: SeratoStatus | null;
  /** Preset crates of this space, keyed by crate id. */
  presets?: Record<string, PresetRecord>;
  /** Verified live library plus complete snapshots. */
  copies?: LibraryCopies;
  error?: string;
}

export interface DuplicateGroup {
  ids?: number[];
}

export interface DuplicatePayload {
  groups?: DuplicateGroup[];
  error?: string;
}

export interface HistorySession {
  id: number;
  name?: string;
  start_time?: number | string | null;
  played?: number | string | null;
  [key: string]: string | number | boolean | null | undefined;
}

export interface HistoryPayload {
  sessions?: HistorySession[];
  entries?: Track[];
  error?: string;
}

export interface HistoryStatsTrack {
  asset_id?: number | null;
  id?: number;
  name?: string;
  artist?: string;
  plays?: number;
  last_played?: number | null;
  added?: number | null;
  play_count?: number;
}

export interface HistoryStatsArtist {
  artist?: string;
  plays?: number;
  tracks?: number;
  last_played?: number | null;
}

export interface HistoryStatsReport {
  from?: number | null;
  to?: number | null;
  plays?: number;
  sessions?: number;
  top_tracks?: HistoryStatsTrack[];
  top_artists?: HistoryStatsArtist[];
  idle_days?: number;
  not_played?: HistoryStatsTrack[];
  not_played_count?: number;
  error?: string;
  code?: string;
}

export interface WrappedTrack {
  title: string;
  artist: string;
  plays: number;
}

export interface WrappedArtist {
  artist: string;
  plays: number;
}

export interface WrappedGenre {
  genre: string;
  plays: number;
}

export interface WrappedKey {
  key: string;
  plays: number;
}

export interface WrappedPlay {
  title: string;
  artist: string;
}

export interface WrappedOldest {
  title: string;
  artist: string;
  field: "year" | "time_added";
  value: string;
}

/** Read-only year card from GET /api/wrapped. No paths or library ids. */
export interface WrappedReport {
  year: number;
  plays: number;
  played_seconds: number;
  played_time_known: number;
  played_time_fields: string[];
  gigs: number;
  top_tracks: WrappedTrack[];
  top_artists: WrappedArtist[];
  top_genres: WrappedGenre[];
  usual_tempo: number | null;
  usual_keys: WrappedKey[];
  first_time_plays: number;
  first_plays: WrappedPlay[];
  oldest: WrappedOldest | null;
  new_adds: number;
  new_adds_played: number;
}

export interface HistoryIdleCrate {
  preview?: boolean;
  written?: boolean;
  name?: string;
  idle_days?: number;
  count?: number;
  id?: number;
  tracks?: HistoryStatsTrack[];
  warning?: string;
  error?: string;
}

export interface FileEntry {
  name: string;
  kind: string;
  path: string;
  in_library?: boolean;
  missing?: boolean;
  detail?: string;
  /** Music root that can leave the laptop. Absent on an ordinary folder row. */
  removable?: boolean;
  /** Music root Serato already uses. Absent on an ordinary folder row. */
  serato?: boolean;
  /** Present on a name search. Higher is a closer match. */
  score?: number;
}

export interface FileRoot {
  name: string;
  path: string;
  kind: string;
  missing?: boolean;
}

export type LibraryRootKind = "music_library" | "serato_drive" | "user_folder";

export interface LibraryRoot {
  id: string;
  path: string;
  label: string;
  detail: string;
  kind: LibraryRootKind;
  serato: boolean;
  removable: boolean;
  missing: boolean;
}

export interface LibraryRootsPayload {
  roots: LibraryRoot[];
  computed_at: string;
}

export interface FileCrumb {
  name: string;
  path: string;
}

export interface FileChange {
  from?: string;
  to?: string;
  effect?: string;
  crates?: string[];
}

/** One row a bulk tool listed and did not write. */
export interface SampleLeftAlone {
  from?: string;
  to?: string;
  assets?: number[];
  reason?: string;
  id?: number;
  file?: string;
}

export interface FilesPayload {
  path?: string;
  parent?: string | null;
  entries?: FileEntry[];
  search?: boolean;
  query?: string;
  roots?: FileRoot[];
  root?: FileRoot | null;
  breadcrumb?: FileCrumb[];
  elsewhere?: boolean;
  truncated?: boolean;
  serato?: SeratoStatus | null;
  error?: string;
  ok?: boolean;
  summary?: string;
  warning?: string;
  changes?: FileChange[];
  more?: number;
  needs_confirm?: boolean;
  browse?: string;
  skipped?: string[];
  /** Stems files and Stems crate entries that follow the change (#528). */
  stems?: FileStems;
  /** True when this result is the 5-item sample and the rest stays locked. */
  sample?: boolean;
  full_locked?: boolean;
  sample_id?: string;
  /** True when the preview has more than five eligible items. */
  sample_required?: boolean;
  eligible?: number;
  left_alone?: SampleLeftAlone[];
  remaining_count?: number;
  wrote?: boolean;
}

export interface FileStems {
  files?: string[];
  file_count?: number;
  crates?: string[];
  crate_entries?: number;
}

export interface FilesBody {
  action: string;
  confirm?: boolean;
  path?: string;
  name?: string;
  paths?: string[];
  destination?: string;
  replacement?: string;
  matches?: { id: number; path: string }[];
  crate?: number;
  space?: string;
  /** Finish a stored sample instead of planning the paths again. */
  accept?: boolean;
  sample_id?: string;
}

export interface RelinkCandidate {
  path: string;
  confidence: string;
  reason: string;
}

export interface RelinkMatch {
  asset_id: number;
  title?: string;
  artist?: string;
  stored?: string;
  candidates?: RelinkCandidate[];
}

export interface RelinkRemap {
  from?: string;
  to?: string;
  count?: number;
}

export interface RelinkPlan {
  missing?: number;
  unavailable_drives?: string[];
  matches?: RelinkMatch[];
  remaps?: RelinkRemap[];
  scanned?: number;
  truncated?: boolean;
  error?: string;
  code?: string;
}

export interface MergeCrate {
  id?: number;
  name?: string;
  space?: string;
  list_order?: number | null;
}

export interface CratesReplacePreview {
  ok?: boolean;
  from_id?: number;
  to_id?: number;
  space?: string;
  from?: { id?: number; file?: string; name?: string; artist?: string };
  to?: { id?: number; file?: string; name?: string; artist?: string };
  crates_added?: MergeCrate[];
  crates_kept?: MergeCrate[];
  crates_removed?: MergeCrate[];
  retire?: boolean;
  writable?: boolean;
  preview?: boolean;
  warning?: string | null;
}

export interface MergeField {
  field?: string;
  label?: string;
  before?: string | number | null;
  after?: string | number | null;
}

export interface MergeFile {
  file?: string;
  reason?: string;
  reason_code?: string;
  used_by?: string[];
  on_disk?: boolean;
  blocks_trash?: boolean;
}

export interface MergeCueCopy {
  file?: string;
  markers?: boolean;
  beatgrid?: boolean;
  status?: string;
}

export interface MergePreview {
  crates_added?: MergeCrate[];
  crates_kept?: MergeCrate[];
  spaces_added?: string[];
  fields?: MergeField[];
  history_repointed?: boolean;
  history_entries?: number;
  removed?: Array<{ id?: number }>;
  files?: MergeFile[];
  cue_warning?: string;
  cue_copy?: MergeCueCopy | null;
  /** Stems files beside the removed copies and Stems crate entries dropped (#528). */
  stems?: { files?: string[]; trashed?: string[]; crate_entries?: number };
  writable?: boolean;
  kept?: { file?: string };
  warning?: string;
  ok?: boolean;
  preview?: boolean;
  summary?: string;
  wrote?: boolean;
  sample?: boolean;
  full_locked?: boolean;
  sample_id?: string;
  sample_required?: boolean;
  eligible?: number;
  left_alone?: SampleLeftAlone[];
  remaining_count?: number;
  remove_ids?: number[];
}

export interface RelatedTrack {
  id?: number;
  asset_id?: number;
  name?: string;
  artist?: string;
  title?: string;
  file?: string;
  path?: string;
  note?: string;
  rating?: number | null;
  reasons?: string[];
  mutual?: boolean;
  in_library?: boolean;
  track?: RelatedHit;
}

export interface RelatedPayload {
  saved?: RelatedTrack[];
  suggested?: RelatedTrack[];
  crate_name?: string;
  error?: string;
  ok?: boolean;
  track?: { asset_id?: number; in_library?: boolean };
}

export interface VersionFamilyTrack {
  id: number;
  title: string;
  artist: string;
}

export interface VersionFamilyGroup {
  artist: string;
  stem: string;
  title: string;
  crate_name: string;
  note?: string;
  track_ids: number[];
  tracks: VersionFamilyTrack[];
}

export interface VersionFamilyPlan {
  preview?: boolean;
  written?: boolean;
  groups?: VersionFamilyGroup[];
  crates?: Array<{ id?: number; name?: string; track_ids?: number[] }>;
  links?: number;
  error?: string;
}

export interface PlayedTonightTrack {
  id: number;
  title: string;
  artist: string;
  reasons: string[];
}

/** Session overlay plus an optional Played tonight crate. `written` is the library. */
export interface PlayedTonightReport {
  day?: string;
  preview?: boolean;
  written?: boolean;
  changed?: boolean;
  overlay_written?: boolean;
  undone?: boolean;
  queued?: boolean;
  tracks?: PlayedTonightTrack[];
  ids?: number[];
  overlay?: number[];
  from_history?: number[];
  count?: number;
  folder?: string;
  crate?: string;
  existing?: boolean;
  snapshot_id?: string | null;
  would_add?: number[];
  id?: number;
  error?: string;
  code?: string;
}

export interface RekordboxSettings {
  hot_loops?: boolean;
  memory_cues?: boolean;
  key_notation?: string;
  omit_third_party_cues?: boolean;
}

export interface IconApplyResult {
  applied: boolean;
  platform: string;
  target: string;
  reason: string;
  colorway: string;
  follows_theme: boolean;
  href: string;
}

export interface SettingsPayload {
  telemetry_consent?: boolean | null;
  telemetry_configured?: boolean;
  needs_consent_prompt?: boolean;
  wizard_complete?: boolean;
  layout?: {
    track_list_width: number | null;
    drawer_open?: boolean | null;
    detail_sections?: Record<string, boolean>;
  };
  app_version?: string;
  rekordbox?: RekordboxSettings;
  /** Saved page language, or null to follow the OS. */
  language?: string | null;
  /** Theme id: serato-like, dark-club, light, or classic. */
  colorway?: string;
  /** True when the Dock or taskbar icon should match the theme. */
  icon_follows_theme?: boolean;
  /** Page icon for the saved choice. */
  icon_href?: string;
  /** Result of changing the running icon. Present after a theme save. */
  icon?: IconApplyResult;
  /** True queues crate and track edits until Gig Lock is off. */
  gig_lock?: boolean;
  /** True when an AcoustID user key is saved. The key itself is not sent. */
  acoustid_user_key_set?: boolean;
  /** Verified copies required before prune or duplicate-group delete. 1–9. */
  min_copies?: number;
  /** Volume names that do not count as verified copies. */
  untrusted_volumes?: string[];
  /** Remapped shortcut chords. Empty means Serato defaults plus extras. */
  shortcuts?: Record<string, Array<{ key: string; mod?: boolean; shift?: boolean; alt?: boolean }>>;
  /** BPM, key, and cues stay put when true. */
  protected_fields?: { bpm?: boolean; key?: boolean; cues?: boolean };
  /** Protected fields a save left unchanged. */
  restored?: string[];
  error?: string;
  code?: string;
}

/** JSON body of POST /api/acoustid. The user key is never included. */
export interface AcoustidLookup {
  preview?: boolean;
  cancelled?: boolean;
  user_key_set?: boolean;
  client_key_set?: boolean;
  cached?: boolean;
  mbid?: string | null;
  recorded_at?: string;
  needs_confirm?: boolean;
  wrote_tags?: boolean;
  error?: string;
  code?: string;
}

/** JSON body of GET /api/version. commit is null when git cannot name one. */
export interface VersionPayload {
  version: string;
  commit: string | null;
  source: "release" | "git" | "dev";
}

export interface LogsPayload {
  text?: string;
  truncated?: boolean;
  error?: string;
}

export interface RekordboxCarryRow {
  id?: string;
  carries?: string;
}

export interface RekordboxOnelibraryWarning {
  players?: string[];
  verified?: boolean;
  convert?: boolean;
  writes_onelibrary?: boolean;
}

export interface RekordboxReport {
  xml?: string;
  report?: string[];
  loss_codes?: string[];
  carry_over?: RekordboxCarryRow[];
  onelibrary?: RekordboxOnelibraryWarning;
  error?: string;
}

export interface CrateWriteResult {
  warning?: string;
  error?: string;
  id?: number;
  name?: string;
  added?: number;
  unmatched_count?: number;
  queued?: boolean;
  /** Files whose bytes changed in this write, such as master.sqlite. */
  touched?: string[];
}

export interface PlanName {
  name?: string;
  path?: string;
  drive_label?: string;
}

/** Crate whose track list differs from the snapshot. */
export interface ChangedCrate extends PlanName {
  tracks_added?: string[];
  tracks_removed?: string[];
}

export interface PlanGroup {
  added?: PlanName[];
  removed?: PlanName[];
  changed?: ChangedCrate[];
  unavailable?: PlanName[];
}

/** Markers2 cues, loops, and flips on one restore frame side. */
export interface FrameCueSet {
  cues?: Marker[];
  loops?: Marker[];
  flips?: Flip[];
}

export interface FrameDiff {
  path?: string;
  drive_id?: string;
  /** Cue set, grid markers, or null when that side has no file. */
  before?: FrameCueSet | unknown[] | null;
  after?: FrameCueSet | unknown[] | null;
}

export interface DeletedPlan {
  crates?: PlanName[];
  tracks?: PlanName[];
  cues?: FrameDiff[];
  grids?: FrameDiff[];
}

/** One asset whose BPM, key, beatgrid, or waveform differs in a restore plan. */
export interface AnalysisPlanRow {
  id?: number;
  path?: string;
  name?: string;
  fields?: string[];
  frames?: string[];
  spotify?: boolean;
}

/** Dry-run restore plan from POST /api/snapshots action plan. */
export interface RestorePlan {
  crates?: PlanGroup;
  tracks?: PlanGroup;
  cues?: FrameDiff[];
  grids?: FrameDiff[];
  deleted?: DeletedPlan;
  /**
   * Crate files the snapshot database has not heard of. Restore writes
   * them into the library so Serato 4/5 does not delete them on launch.
   */
  crates_registered?: PlanName[];
  /** Crate files whose snapshot copy has no hash or could not be read. */
  crates_skipped?: PlanName[];
  /** English warning when crate files will not be registered. */
  registration_warning?: string | null;
  /** Catalog code for `registration_warning`. */
  registration_warning_code?: string | null;
  dry_run?: boolean;
  /** Crates added after this snapshot that a default restore keeps. */
  kept_crates?: number;
  /** Tracks added after this snapshot that a default restore keeps. */
  kept_tracks?: number;
  /** True when a later row had no readable time and was kept. */
  kept_undatable?: boolean;
  /** English note when cue edits have no preimage. The page uses its own catalog sentence. */
  kept_cues?: string | null;
  /**
   * Snapshot tracks on present drives, how many are already in this
   * library, and whether that share is normal, low, or none.
   */
  overlap?: {
    snapshot_tracks: number;
    in_library: number;
    level: "none" | "low" | "normal";
  };
  restore_blocked?: string | null;
  /** Catalog code for `restore_blocked` when that sentence can be translated. */
  restore_blocked_code?: string;
  /** Placeholder values for `restore_blocked_code`. */
  restore_blocked_params?: Record<string, string>;
  /** Analysis rows kept in the shown diff. */
  analysis?: AnalysisPlanRow[];
  /** Analysis-only Spotify rows omitted until include_analysis is true. */
  analysis_hidden?: AnalysisPlanRow[];
  /** True when the request asked to show Spotify analysis rows. */
  include_analysis?: boolean;
  /** Spotify assets whose analysis moved and can be shown or hidden. */
  spotify_analysis_count?: number;
  error?: string;
}

export interface SnapshotInfo {
  id: string;
  created?: string;
  trigger?: string;
  serato_version?: string;
  serato_build?: string;
  unavailable_drives?: string[];
  reason?: string;
  /** Hash check of the stored database copy. */
  integrity?: string;
  /** Optional byte size when the API sends one. */
  size?: number;
  /** Files this snapshot's write changed, such as master.sqlite. */
  touched?: string[];
  /** Short name stored on the manifest. Empty when unset. */
  label?: string;
  /** True when prune must leave this snapshot in place. */
  held?: boolean;
  /** True when this snapshot stored a saved key. The key itself is not sent. */
  contains_secrets?: boolean;
}

export interface PendingUndo {
  restore_id?: string;
  source?: string;
  /** spotify-analysis, mixed, or other. */
  kind?: string;
  /** Spotify assets whose analysis moved in that outside change. */
  spotify_count?: number;
}

export interface DriveCopy {
  drive_id?: string;
  label?: string;
  role?: string;
  present?: boolean;
  status?: string;
  files?: number;
}

/** Newest finished plain backup, after its hashes have been checked. */
export interface DriveBackup {
  folder?: string;
  verified?: boolean;
  drives?: DriveCopy[];
}

export interface OperationEntry {
  time?: string;
  action?: string;
  operation?: string;
  target?: string;
  result?: string;
  verified?: boolean;
  rolled_back?: boolean;
  snapshot_before?: string | null;
  snapshot_after?: string | null;
}

export interface OperationList {
  operations?: OperationEntry[];
  error?: string;
  code?: string;
}

export interface TrashItem {
  id: string;
  kind: "snapshot" | "audio";
  name: string;
  held_at: string;
  purge_at: string;
  purge_cancelled: boolean;
  status: "held" | "restored" | "purged";
  days_left: number;
  label: "held" | "due" | "cancelled";
}

export interface RestoreStripBar {
  id: string;
  created: string;
  change: number;
  deleted: boolean;
  crates: number;
}

export interface DeletedCrate {
  snapshot_id: string;
  disappeared: string | null;
  after_newest: boolean;
  name: string;
  path: string;
  drive_id: string;
  source: string;
  tracks: string[];
  restore_name: string;
}

export interface RestoreHome {
  safe_until: string | null;
  empty: boolean;
  files_restored: boolean;
  strip: RestoreStripBar[];
  deleted: DeletedCrate[];
}

export interface SnapshotList {
  home: RestoreHome;
  snapshots?: SnapshotInfo[];
  /** Held trash rows. Paths stay on the server. */
  trash?: TrashItem[];
  pending_undo?: PendingUndo | null;
  write_block?: string;
  /** Catalog code for `write_block` when that sentence can be translated. */
  write_block_code?: string;
  /** Placeholder values for `write_block_code`. */
  write_block_params?: Record<string, string>;
  serato_running?: boolean;
  drive_backup?: DriveBackup | null;
  error?: string;
}

export interface GigDeduction {
  code: string;
  points: number;
  hard_red: boolean;
  summary: string;
}

export interface GigTagFieldDiff {
  field: string;
  before: string;
  after: string;
}

export interface GigTagDiff {
  path: string;
  fields: GigTagFieldDiff[];
}

export interface GigChanges {
  crates_added: string[];
  crates_removed: string[];
  crates_edited: string[];
  tracks_added: string[];
  tracks_removed: string[];
  cues_edited: string[];
  grids_edited: string[];
  tags_edited: string[];
  tag_diffs?: GigTagDiff[];
}

export interface CloudTrack {
  path: string;
  title: string;
  artist: string;
  crate: string;
  provider: string;
  status: string;
  reason: string;
}

export interface CloudLocation {
  role: string;
  provider: string;
  path: string;
  optimize_storage: boolean | null;
}

export interface CloudCounts {
  local: number;
  cloud: number;
  missing: number;
  unknown: number;
  offline: number;
}

export interface CloudFilesReport {
  counts?: CloudCounts;
  cloud_files?: CloudTrack[];
  unknown_files?: CloudTrack[];
  cloud_locations?: CloudLocation[];
  /** True only when Optimize Mac Storage is on and the note is not dismissed. */
  optimize_warning?: boolean;
  scope?: { space: string; crate_id: number | null; crate_name: string | null };
  error?: string;
}

export interface GigPathRow {
  path: string;
  title: string;
  artist: string;
  crate: string;
  reason?: string;
}

export interface GigUpdateReason {
  code: string;
  summary: string;
  params?: Record<string, string>;
}

export interface GigUpdateRelease {
  product: string;
  label: string;
  version: string;
  published: string;
}

/** Safe-to-update verdict. Unknown does not hard-red the ready score. */
export interface GigUpdateSafety {
  verdict: string;
  reasons?: GigUpdateReason[];
  new_release_within_7_days: boolean;
  releases?: GigUpdateRelease[];
  serato_version?: string;
  os_name?: string;
  os_version?: string;
  os_label?: string;
  hardware?: string[];
}

/** Read-only XDJ-1000MK2 warning. Null when the check did not warn. */
export interface DeckFreezeWarning {
  player: string;
  track_count: number;
  categories: string[];
  summary: string;
}

/** One track whose loudness sits far from its crate (#544). */
export interface GigLoudnessOutlier {
  path: string;
  title: string;
  artist: string;
  lufs: number;
  gap: number;
}

/** One parse problem from the library-readable check (#562). */
export interface LibraryReadableProblem {
  kind?: string;
  name?: string;
  issue?: string;
  crate_id?: number;
  asset_id?: number;
  drive?: string;
}

/** Read-only parse check after an outside change (#562). */
export interface LibraryReadableReport {
  problems?: LibraryReadableProblem[];
  problem_count?: number;
  sampled_tags?: number;
  good_snapshot?: { id?: string; label?: string } | null;
  no_snapshot?: string;
  salvage?: string;
  written?: boolean;
  preview?: boolean;
}

/** Crate loudness against itself. Null for the whole space. */
export interface GigLoudness {
  median: number | null;
  measured: number;
  unmeasured: number;
  unreadable: number;
  gap: number;
  outliers: GigLoudnessOutlier[];
  /** Section analysis (#16) is not available yet, so this stays null. */
  structure: null;
}

/** One crate member named by the set-spacing check (#582). */
export interface GigSpacingTrack {
  id: number;
  title: string;
  artist: string;
  crate: string;
}

/** Two or more versions of one song in the selected crate (#582). */
export interface GigSameSong {
  artist: string;
  stem: string;
  tracks: GigSpacingTrack[];
}

/** The same artist on two neighbouring tracks (#582). */
export interface GigSameArtist {
  artist: string;
  crate: string;
  first: GigSpacingTrack;
  second: GigSpacingTrack;
}

/** Warn-only set-crate spacing. Null for the whole space. */
export interface GigSetSpacing {
  same_song: GigSameSong[];
  same_artist: GigSameArtist[];
}

export interface GigReport {
  ready: boolean;
  score: number;
  hard_red: boolean;
  holding_it_back?: GigDeduction[];
  deck_freeze?: DeckFreezeWarning | null;
  loudness?: GigLoudness | null;
  /** Same-song and same-artist spacing for the selected crate (#582). */
  set_spacing?: GigSetSpacing | null;
  /** Parse check of database V2, crates, and a sample of tags (#562). */
  library_readable?: LibraryReadableReport | null;
  /** Stems files or Stems crate entries that lost their track (#528). */
  orphaned_stems?: Array<{ kind: "sidecar" | "crate"; path: string }>;
  missing_files?: GigPathRow[];
  unavailable_drives?: Array<{ name: string; track_count: number; crates: string[]; reason?: string }>;
  streaming_tracks?: Array<{ service: string; path: string; title: string; artist: string; crate: string; reason?: string }>;
  no_path_tracks?: GigPathRow[];
  unchecked_tracks?: GigPathRow[];
  empty_crates?: Array<{ name: string; warning: string }>;
  cloud_files?: CloudTrack[];
  unknown_files?: CloudTrack[];
  cloud_locations?: CloudLocation[];
  counts?: CloudCounts;
  /** True only when Optimize Mac Storage is on and the note is not dismissed. */
  optimize_warning?: boolean;
  snapshot_note?: string;
  snapshot_id?: string;
  changes?: GigChanges | null;
  scope?: { space: string; crate_id: number | null; crate_name: string | null };
  checked_at?: string;
  update_safety?: GigUpdateSafety | null;
  /** Set when this check read `_Serato_` while Serato DJ was open. */
  session_flush?: SessionFlush;
  error?: string;
}

/** One child crate in a tonight plan or write result (#429). */
export interface TonightChild {
  kind?: string;
  name: string;
  count: number;
  id?: number;
  tracks?: Array<{ id: number; name: string; artist: string }>;
}

/** Preview or create result from GET/POST /api/tonight. */
export interface TonightPlan {
  preview?: boolean;
  written?: boolean;
  folder?: string;
  tonight?: string;
  newest?: number;
  played?: number;
  children?: TonightChild[];
  count?: number;
  id?: number;
  name?: string;
  existing?: { id: number; name: string } | null;
  replaced?: { id: number; name: string } | null;
  warning?: string;
  snapshot_id?: string | null;
  undone?: boolean;
  error?: string;
  code?: string;
}

export interface TempoDriftFlag {
  id: number;
  name: string;
  artist: string;
  file: string;
  reasons: string[];
  bpm_min: number | null;
  bpm_max: number | null;
}

export interface TempoDriftReport {
  crate: number | null;
  checked: number;
  not_found: number;
  unreadable: number;
  too_quiet: number;
  unchecked: number;
  mapped: number;
  flags: TempoDriftFlag[];
  error?: string;
  code?: string;
}

export interface BpmSanityFlag {
  id: number;
  name: string;
  artist: string;
  file: string;
  bpm: number;
  suggested: number;
  fix: "x2" | "div2";
  kind: string;
}

export interface BpmSanityReport {
  crate: number | null;
  checked: number;
  anchor: number | null;
  skipped: number;
  ready: boolean;
  flags: BpmSanityFlag[];
  beatgrid: string;
  error?: string;
  code?: string;
}

export interface BpmSanityWrite {
  ok: boolean;
  written: boolean;
  id: number;
  bpm: number;
  beatgrid: string;
}

export interface FlacSeekFile {
  id: number | null;
  name: string;
  artist: string;
  file: string;
  rel?: string;
  fingerprint?: string | null;
  can_fix: boolean;
  reason: string;
  padding: number;
}

export interface FlacSeekReport {
  scope: string;
  crate: number | null;
  drive: string;
  checked: number;
  skipped: number;
  missing: number;
  too_little_padding: number;
  files: FlacSeekFile[];
  read_only: boolean;
  error?: string;
  code?: string;
}

export interface FlacSeekWrite {
  ok?: boolean;
  written?: boolean;
  preview?: boolean;
  files?: string[];
  count?: number;
  snapshot_id?: string | null;
  writable?: FlacSeekFile[];
}

export interface PlayerCompatDocument {
  code: string;
  url: string;
}

export interface PlayerCompatLimit {
  kind: string;
  rates: number[];
  depths: number[];
  versions: string[];
  min_kbps: number | null;
  max_kbps: number | null;
}

export interface PlayerCompatCounts {
  will_play: number;
  check_first: number;
  wont_play: number;
  unknown: number;
}

export interface PlayerCompatTrack {
  id: number;
  name: string;
  artist: string;
  file: string;
  extension: string;
  codec: string;
  rate_hz: number | null;
  depth: number | null;
  bitrate_kbps: number | null;
  version: string;
  verdict: "will_play" | "check_first" | "wont_play" | "unknown";
  reasons: string[];
  fix: string;
}

export interface PlayerCompatReport {
  player: string;
  documents: PlayerCompatDocument[];
  filesystems: string[];
  filesystems_not_supported: string[];
  notes: string[];
  limits: PlayerCompatLimit[];
  read_only: boolean;
  scope: string;
  crate: number | null;
  checked: number;
  counts: PlayerCompatCounts;
  tracks: PlayerCompatTrack[];
  error?: string;
  code?: string;
}

export interface BitrateSuspect {
  id: number;
  name: string;
  artist: string;
  file: string;
  reason: string;
  stated_kbps: number | null;
  estimated_kbps: number | null;
  cutoff_hz: number;
}

export interface BitrateCheckReport {
  crate: number | null;
  checked: number;
  not_found: number;
  unreadable: number;
  too_quiet: number;
  unchecked: number;
  suspects: BitrateSuspect[];
  error?: string;
  code?: string;
}

export interface BitrateCratePlan extends BitrateCheckReport {
  preview: boolean;
  written: boolean;
  name: string;
  added: number;
  saved: { id: number; name: string } | null;
  warning?: string | null;
}

export interface LanStageFile {
  file?: string;
  name?: string;
  artist?: string;
  rel?: string;
  size?: number;
  reason_code?: string;
  reason?: string;
}

export interface LanStageCrate {
  id?: number;
  name?: string;
  color?: number | null;
  smart?: boolean;
  ancestry?: string[];
  tracks?: number;
  matched?: number;
}

export interface LanStageInbox {
  id?: string;
  label?: string;
  status?: string;
  file_count?: number;
  byte_count?: number;
  skipped_count?: number;
  failed_count?: number;
  crates?: number;
  snapshot_id?: string | null;
  auto_mirror?: boolean;
}

export interface LanStageReport {
  ok?: boolean;
  preview?: boolean;
  written?: boolean;
  library_written?: boolean;
  staged?: boolean;
  removed?: boolean;
  undone?: boolean;
  auto_mirror?: boolean;
  listening?: boolean;
  code?: string;
  port?: number | null;
  host?: string;
  addresses?: string[];
  inbox?: LanStageInbox[];
  id?: string;
  label?: string;
  status?: string;
  space?: string;
  crates?: LanStageCrate[];
  files?: LanStageFile[];
  skipped?: LanStageFile[];
  failed?: LanStageFile[];
  file_count?: number;
  byte_count?: number;
  skipped_count?: number;
  failed_count?: number;
  fingerprint?: string;
  sent?: number;
  matched?: number;
  unmatched?: LanStageFile[];
  unmatched_count?: number;
  snapshot_id?: string | null;
  queued?: boolean;
  error?: string;
}

export interface MusicMirrorRow {
  id?: number;
  source?: string;
  dest?: string;
  name?: string;
  artist?: string;
}

export interface MusicMirrorReport {
  dest?: string;
  space?: string;
  preview?: boolean;
  written?: boolean;
  copied?: number;
  name?: string;
  saved?: { id: number; name: string } | null;
  warning?: string | null;
  copy?: MusicMirrorRow[];
  copy_count?: number;
  skip_count?: number;
  only_laptop?: MusicMirrorRow[];
  only_laptop_count?: number;
  restore?: MusicMirrorRow[];
  restore_count?: number;
  skip_newer?: MusicMirrorRow[];
  skip_newer_count?: number;
  mismatch?: MusicMirrorRow[];
  mismatch_count?: number;
  relink?: MusicMirrorRow[];
  relink_count?: number;
  relink_result?: { ok?: boolean; preview?: boolean; changes?: unknown[] };
  error?: string;
  code?: string;
}

export interface LaptopSyncRow {
  rel?: string;
  file?: string;
  reason?: string;
  from?: string;
  to?: string;
  path?: string;
}

export interface LaptopSyncReport {
  direction?: string;
  drive?: string;
  role?: string;
  preview?: boolean;
  written?: boolean;
  auto_mirror?: boolean;
  one_way?: boolean;
  source_account?: string;
  dest_account?: string;
  new_count?: number;
  changed_count?: number;
  trash_count?: number;
  kept_count?: number;
  skipped_count?: number;
  rewrite_count?: number;
  failed_count?: number;
  drive_free_bytes?: number;
  mac_free_bytes?: number;
  needed_bytes?: number;
  drive_ok?: boolean;
  mac_ok?: boolean;
  verify?: boolean;
  awake?: boolean;
  fingerprint?: string;
  snapshot_id?: string;
  warning?: string;
  warning_code?: string;
  serato_running?: boolean;
  rewrites?: LaptopSyncRow[];
  skipped?: LaptopSyncRow[];
  failed?: LaptopSyncRow[];
  error?: string;
  code?: string;
}

export interface StickBackupRow {
  file?: string;
  rel?: string;
  source?: string;
  dest?: string;
}

export interface StickMasterTrack {
  id?: number | null;
  name?: string;
  artist?: string;
  file?: string;
  rel?: string;
  cues?: number;
  grid?: number;
  cached?: boolean;
  crate?: string;
}

export interface StickMasterSkip {
  id?: number | null;
  name?: string;
  file?: string;
  /** Skip code. The page turns it into a sentence. */
  reason?: string;
}

/** GET and POST /api/stick-masters. Masters are not rewritten. */
export interface StickMastersReport {
  stick?: string;
  format?: string;
  preview?: boolean;
  written?: boolean;
  masters_unchanged?: boolean;
  fingerprint?: string;
  count?: number;
  tracks?: StickMasterTrack[];
  skipped?: StickMasterSkip[];
  skip_count?: number;
  snapshot_id?: string;
  library_snapshot_id?: string;
  crate?: string;
  error?: string;
  code?: string;
}

export interface StickRekordboxFile {
  name?: string;
  present?: boolean;
  sha256?: string;
}

export interface StickRekordboxFolder {
  name?: string;
  complete?: boolean;
  files?: string[];
}

export interface StickRekordboxReport {
  drive?: string;
  status?: string;
  preview?: boolean;
  written?: boolean;
  verified?: boolean;
  audio_covered?: boolean;
  audio_note?: string;
  files?: StickRekordboxFile[];
  has_sync?: boolean;
  snapshot_id?: string;
  undo_id?: string;
  library_snapshot_id?: string;
  source?: string;
  order?: string[];
  ready?: boolean;
  origin?: string;
  restore_files?: string[];
  remove_files?: string[];
  copied?: StickRekordboxFile[];
  premerge_available?: boolean;
  default_source?: string;
  missing_drive?: boolean;
  error?: string;
  code?: string;
  premerge?: {
    available?: boolean;
    path?: string;
    folders?: StickRekordboxFolder[];
    default?: boolean;
  };
}

export interface StickCloneNameRow {
  name?: string;
  rel?: string;
  kind?: string;
  smart?: boolean;
  track_count?: number;
}

export interface StickCloneReport {
  source?: string;
  dest?: string;
  mode?: string;
  preview?: boolean;
  written?: boolean;
  copied?: number;
  verified?: boolean;
  snapshot_id?: string;
  copy_count?: number;
  skip_count?: number;
  missing_count?: number;
  failed_count?: number;
  bytes?: number;
  free_bytes?: number | null;
  occupied?: boolean;
  different_library?: boolean;
  needs_confirm?: boolean;
  extra_files?: string[];
  extra_count?: number;
  no_space?: boolean;
  track_count?: number;
  fingerprint?: string;
  crates?: StickCloneNameRow[];
  playlists?: StickCloneNameRow[];
  selected_crates?: string[];
  selected_playlists?: string[];
  error?: string;
  code?: string;
}

export interface StickBackupReport {
  source?: string;
  dest?: string;
  preview?: boolean;
  written?: boolean;
  copied?: number;
  verified?: boolean;
  warning?: string | null;
  warning_codes?: string[];
  last_backup?: { dest?: string; at?: string; verified?: boolean } | null;
  copy?: StickBackupRow[];
  copy_count?: number;
  skip_count?: number;
  mismatch?: StickBackupRow[];
  mismatch_count?: number;
  fat_tolerance?: boolean;
  error?: string;
  code?: string;
}

export interface HistoryRescueSource {
  id?: string;
  kind?: string;
  label?: string;
  status?: string;
  detail?: string;
  path?: string;
  created?: string;
}

export interface HistoryRescueReport {
  preview?: boolean;
  written?: boolean;
  action?: string;
  source?: string;
  space?: string;
  sources?: HistoryRescueSource[];
  write_back?: { allowed?: boolean; reason?: string | null; code?: string | null };
  only_live?: unknown[];
  only_live_count?: number;
  only_source?: unknown[];
  only_source_count?: number;
  both?: unknown[];
  both_count?: number;
  disagree?: unknown[];
  disagree_count?: number;
  sessions?: unknown[];
  session_count?: number;
  parent?: { id?: number; name?: string } | null;
  parent_name?: string;
  crates?: unknown[];
  crate_count?: number;
  restored?: unknown[];
  restored_count?: number;
  skipped?: unknown[];
  skipped_count?: number;
  snapshot_id?: string | null;
  error?: string;
  code?: string;
}

export interface WriteQueueItem {
  id?: string;
  path?: string;
  action?: string;
  label?: string;
  queued_at?: number;
  conflict?: boolean;
  layer?: string;
  skipped?: string;
}

export interface WriteQueueUndoItem {
  id?: string;
  label?: string;
  applied_at?: number;
  layer?: string;
}

export interface WriteQueueListing {
  gig_lock: boolean;
  locked: boolean;
  pending: WriteQueueItem[];
  undo: WriteQueueUndoItem[];
  preview?: boolean;
  applied?: WriteQueueItem[];
  skipped?: WriteQueueItem[];
  layers?: string[];
  undone?: string;
  error?: string;
  code?: string;
}

export interface BatchItem {
  kind: "track" | "crate";
  id: number;
  name: string;
}

export interface BatchDestination {
  id: number;
  name: string;
}

export interface BatchPreview {
  first: BatchItem;
  would_add: number;
}

export interface BatchListing {
  queue: BatchItem[];
  destination: BatchDestination | null;
  preview: BatchPreview | null;
  can_undo: boolean;
  added?: number;
}

export type JobKind = "tag_spelling" | "snapshot_restore";

export type JobState =
  | "queued"
  | "running"
  | "success"
  | "partial"
  | "failed"
  | "cancelled";

export interface Job {
  id: string;
  kind: JobKind;
  label: string;
  state: JobState;
  done: number;
  total: number;
  current: string;
  errors: string[];
  snapshot_id: string | null;
  /** Restore receipt id when this job wrote one. Null when there is no receipt. */
  receipt_id?: string | null;
  cancelable: boolean;
  created_at: number;
  finished_at: number | null;
}

export interface JobList {
  jobs: Job[];
}

export interface FileScanProblem {
  id: number;
  name: string;
  artist: string;
  file: string;
  problem: string;
  detail: string;
}

export interface FileScanReport {
  depth: string;
  crate: number | null;
  checked: number;
  not_found: number;
  unchecked: number;
  counts?: Record<string, number>;
  problems?: FileScanProblem[];
  error?: string;
  code?: string;
}

export interface LibraryHealthTrack {
  id: number;
  name: string;
  artist: string;
  file: string;
}

export interface TrackQuality {
  format: string | null;
  bitrate_kbps: number | null;
  peak_db: number | null;
}

export interface LibraryHealthQualityTrack extends LibraryHealthTrack {
  quality: TrackQuality;
}

export interface LibraryHealthQualitySection {
  count: number;
  dismissed: number;
  tracks: LibraryHealthQualityTrack[];
}

export interface LibraryHealthSection {
  count: number;
  tracks: LibraryHealthTrack[];
}

export interface LibraryHealthFile {
  file: string;
  path: string;
}

export interface LibraryHealthFiles {
  count: number;
  files: LibraryHealthFile[];
}

export interface LibraryHealthDuplicateGroup {
  name: string;
  artist: string;
  seconds: number;
  ids: number[];
}

export interface SuspiciousCueDrop {
  index: number;
  start_ms: number;
  name: string;
}

export interface SuspiciousCueTrack {
  id: number;
  name: string;
  artist: string;
  file: string;
  cues: SuspiciousCueDrop[];
}

export interface SuspiciousCuePlan {
  preview: boolean;
  written: boolean;
  space: string;
  crate: number | null;
  count: number;
  dropped: number;
  tracks: SuspiciousCueTrack[];
  error?: string;
  code?: string;
  touched?: string[];
}

export interface AlbumArtCandidate {
  release_id: string;
  title: string;
  artist: string;
  mime: string;
  thumb: string;
}

export interface AlbumArtPlan {
  preview: boolean;
  written: boolean;
  id: number;
  name: string;
  artist: string;
  album: string;
  file: string;
  candidates: AlbumArtCandidate[];
  error?: string;
  code?: string;
}

export interface AlbumArtMissing {
  space: string;
  crate: number | null;
  checked: number;
  tracks: LibraryHealthTrack[];
  error?: string;
  code?: string;
}

export interface PathFormEntry {
  id: number;
  path: string;
  keep: boolean;
}

export interface PathFormGroup {
  keep_id: number;
  keep_path: string;
  ids: number[];
  paths: PathFormEntry[];
}

export interface PathFormsSection {
  count: number;
  groups: PathFormGroup[];
}

export interface PathFormPlan {
  preview: boolean;
  written: boolean;
  space: string;
  crate: number | null;
  count: number;
  dropped: number;
  groups: PathFormGroup[];
  warnings: string[];
  snapshot_id: string | null;
  error?: string;
  code?: string;
  touched?: string[];
}

export interface LibraryHealthReport {
  space: string;
  crate: number | null;
  checked: number;
  missing: LibraryHealthSection;
  no_bpm: LibraryHealthSection;
  no_key: LibraryHealthSection;
  no_beatgrid: LibraryHealthSection;
  no_artwork: LibraryHealthSection;
  suspicious_cues: LibraryHealthSection;
  empty_genre: LibraryHealthSection;
  no_crate: LibraryHealthSection;
  unused: LibraryHealthFiles;
  duplicates: { count: number; groups: LibraryHealthDuplicateGroup[] };
  path_forms?: PathFormsSection;
  quality: LibraryHealthQualitySection;
  error?: string;
  code?: string;
}

export interface TagSpelling {
  value: string;
  count: number;
}

export interface TagClusterGroup {
  key: string;
  suggested: string;
  tracks: number;
  spellings: TagSpelling[];
}

export interface TagClusters {
  field: string;
  values: number;
  groups: TagClusterGroup[];
  error?: string;
  code?: string;
}

export interface TagClusterChange {
  id: number;
  from: string;
  to: string;
  remixer?: string;
  field?: string;
}

export interface TagClusterFileSkip {
  id: number;
  reason: string;
}

export interface TagClusterPlan {
  field: string;
  value: string;
  key: string;
  changes: TagClusterChange[];
  written: boolean;
  files_written?: number[];
  files_skipped?: TagClusterFileSkip[];
  /** Rows a refresh leaves alone because Serato changed them since crateCraft wrote them (#529). */
  held?: TagClusterHeld[];
  error?: string;
  code?: string;
}

export interface TagClusterHeld {
  id: number;
  field: string;
  from: string;
  to: string;
  last_written: string;
  reason: "theirs" | "conflict" | "removed";
}

export interface LostTagFix {
  asset_id: number;
  path: string;
  current: { name: string; artist: string };
  proposed: { name?: string; artist?: string };
}

export interface LostTagsPlan {
  checked: number;
  unreadable: number;
  fixes: LostTagFix[];
  written?: boolean;
  preview?: boolean;
  error?: string;
  code?: string;
}

export interface EnergyFix {
  asset_id: number;
  path: string;
  grouping: string;
  energy: number;
  source: "tag" | "audio";
  proposed: string;
}

export interface EnergyPlan {
  checked: number;
  unreadable: number;
  fixes: EnergyFix[];
  written?: boolean;
  preview?: boolean;
  error?: string;
  code?: string;
}

/** One track on a re-analyze plan (#473). */
export interface ReanalyzeTrack {
  id: number;
  name: string;
  artist: string;
  file: string;
  analysis_flags: number;
  locked: boolean;
  cleared: string[];
  has_markers2: boolean;
}

/** Locked beatgrid row skipped unless include_locked. */
export interface ReanalyzeLockedTrack {
  id: number;
  name: string;
  artist: string;
  file: string;
}

/** GET/POST /api/reanalyze plan. */
export interface ReanalyzePlan {
  preview: boolean;
  written: boolean;
  count: number;
  tracks: ReanalyzeTrack[];
  locked: ReanalyzeLockedTrack[];
  clear_frames: boolean;
  include_locked: boolean;
  markers2: string;
  message?: string;
  /** A location file for one of these tracks is not on disk. */
  drive_absent?: boolean;
  error?: string;
  code?: string;
}

export interface GainChangedTrack {
  id: number;
  name: string;
  artist: string;
  file: string;
  path: string;
  gain_db: number;
  gain_text: string;
  auto_gain: number;
  bpm: string;
}

export interface GainChangedReport {
  checked: number;
  offline: number;
  not_found: number;
  unreadable: number;
  tracks: GainChangedTrack[];
  folder: string;
  name: string;
  note: string;
  preview?: boolean;
  written?: boolean;
  added?: number;
  reset?: number;
  id?: number;
  snapshot_id?: string;
  undone?: boolean;
  error?: string;
  code?: string;
}

export interface KeyChangesTrack {
  id: number;
  title: string;
  artist: string;
  path: string;
  old: string;
  new: string;
  file_key: string | null;
  disagree: boolean;
}

export interface KeyChangesReport {
  checked: number;
  changed: number;
  tracks: KeyChangesTrack[];
  note: string;
  written: boolean;
  disagree_only: boolean;
  restored?: number;
  snapshot_id?: string;
  undone?: boolean;
  error?: string;
  code?: string;
}

/** One blank field crateCraft can fill, or already filled (#532). */
export interface CarriedTagsFill {
  field: "bpm" | "key" | "cues";
  value: string | number | Array<{ index: number; start_ms: number; name: string; color?: string }> | null;
  previous?: unknown;
  source?: string;
  method?: string;
}

/** One track in the carried-tags report. */
export interface CarriedTagsTrack {
  id: number;
  title: string;
  artist: string;
  path: string;
  source: string;
  method: string;
  weak: boolean;
  fills: CarriedTagsFill[];
  lines: string[];
  apply_by_default: boolean;
  restorable?: boolean;
  changed?: string[];
}

/** One cue fill the scan left alone. */
export interface CarriedTagsSkip {
  id: number;
  title: string;
  path: string;
  reason: "wav";
}

/** GET/POST /api/carried-tags plan. */
export interface CarriedTagsReport {
  checked: number;
  tracks: CarriedTagsTrack[];
  lines: string[];
  skipped?: CarriedTagsSkip[];
  stored?: CarriedTagsTrack[];
  source?: string;
  collection?: string;
  note: string;
  written: boolean;
  preview?: boolean;
  weak?: number;
  filled?: number;
  restored?: number;
  snapshot_id?: string;
  undone?: boolean;
  error?: string;
  code?: string;
  queued?: boolean;
}

/** One smart crate whose rules row is missing (#489). */
export interface BrokenSmartCrate {
  id: number;
  name: string;
  path: string;
  reason: "missing_rules" | "missing_table";
  restorable: boolean;
  source: "snapshot" | "backup" | "sandbox" | "mirror" | "rules" | null;
  source_at: string | null;
}

/** GET/POST /api/broken-smart plan. */
export interface BrokenSmartPlan {
  checked: number;
  crates: BrokenSmartCrate[];
  preview?: boolean;
  written?: boolean;
  snapshot_id?: string | null;
  queued?: boolean;
  error?: string;
  code?: string;
}

/** One smart crate on the Live Update list (#504). */
export interface LiveUpdateCrate {
  id: number;
  name: string;
  path: string;
  /** True, false, or null when the flag was not a boolean. */
  live_updates: boolean | null;
  rule_count: number | null;
  match_count: number | null;
  heavy: boolean;
  toggleable: boolean;
}

/** GET/POST /api/live-update plan. */
export interface LiveUpdatePlan {
  checked: number;
  heavy: number;
  heavy_rules: number;
  heavy_matches: number;
  crates: LiveUpdateCrate[];
  preview?: boolean;
  written?: boolean;
  changed?: number;
  snapshot_id?: string | null;
  warning?: string;
  queued?: boolean;
  error?: string;
  code?: string;
}

/** One crate whose legacy file is missing, stale, or unreadable (#551). */
export interface EngineCrateRow {
  id: number;
  name: string;
  path: string;
  filename: string;
  folder: string;
  status: "missing" | "stale" | "unreadable" | "in_sync";
  tracks: number;
}

/** One _Serato_ folder's database V2 status. */
export interface EngineDatabaseRow {
  folder: string;
  status: "missing" | "stale" | "unreadable" | "in_sync" | "ok";
  missing_tracks: number;
}

/** GET/POST /api/engine-crates plan. */
export interface EngineCratesPlan {
  checked: number;
  in_sync: number;
  missing: number;
  stale: number;
  unreadable: number;
  crates: EngineCrateRow[];
  databases: EngineDatabaseRow[];
  database_stale: boolean;
  unverified: string;
  preview?: boolean;
  written?: boolean;
  changed?: number;
  snapshot_id?: string | null;
  queued?: boolean;
  error?: string;
  code?: string;
}

export interface AudioChangedTrack {
  id: number;
  name: string;
  artist: string;
  file: string;
  path: string;
  reasons: string[];
  size: number;
  duration_ms: number | null;
  hash: string;
}

export interface AudioChangedReport {
  checked: number;
  offline: number;
  not_found: number;
  unreadable: number;
  changed: AudioChangedTrack[];
  warning: string;
  error?: string;
  code?: string;
}

export interface AudioChangedPlan extends AudioChangedReport {
  preview?: boolean;
  written?: boolean;
  name?: string;
  added?: number;
  saved?: { id: number; name: string } | null;
}

export interface AudioReanalyzePlan extends AudioChangedReport {
  preview: boolean;
  written: boolean;
  rewrites_cues: boolean;
  rewrites_grid: boolean;
  note: string;
  count: number;
}

export interface CrateCompareTrack {
  id: number;
  name: string;
  artist: string;
}

export interface CrateCompareSide {
  id: number;
  name: string;
  smart: boolean;
  tracks: number;
}

export interface CrateCompareReport {
  a: CrateCompareSide;
  b: CrateCompareSide;
  subcrates: boolean;
  both: CrateCompareTrack[];
  only_a: CrateCompareTrack[];
  only_b: CrateCompareTrack[];
  error?: string;
  code?: string;
}

export interface CrateComparePlan extends CrateCompareReport {
  set: "both" | "only_a" | "only_b";
  name: string;
  count: number;
  preview: boolean;
  written: boolean;
  id?: number;
  added?: number;
  warning?: string;
}

export interface StreamingCandidate {
  path: string;
  confidence: string;
  reason: string;
  usable: boolean;
}

export interface StreamingCratePlace {
  id: number;
  name: string;
  list_order: number | null;
}

export interface StreamingTrack {
  asset_id: number;
  service: string;
  title: string;
  artist: string;
  color: number | null;
  stored: string;
  cues: string;
  crates: StreamingCratePlace[];
  match: StreamingCandidate | null;
  candidates: StreamingCandidate[];
}

export interface StreamingSwapPlan {
  tracks: StreamingTrack[];
  truncated: boolean;
  cues: string;
  note: string;
  roots: string[];
  preview: boolean;
  written: boolean;
  swaps?: Array<{ asset_id: number; path: string }>;
  error?: string;
  code?: string;
}

export interface StickDriveRow {
  path: string;
  label: string;
  filesystem: string | null;
}

export interface StickDriveList {
  drives: StickDriveRow[];
  format_offered: boolean;
  error?: string;
  code?: string;
}

export interface StickCoverageItem {
  id: string;
  state: string;
  present: boolean | null;
  passed: boolean;
  detail: string;
}

export interface StickSampleRow {
  name: string;
  bytes: number;
  seconds: number;
  read_back: boolean;
  error: string;
  slow: boolean;
}

export interface StickHealthReport {
  drive: string;
  name: string;
  missing_drive: boolean;
  status: string;
  dying: boolean;
  passed: boolean;
  slow: boolean;
  read_errors: number;
  warning: string;
  partition_map: string;
  filesystem: string | null;
  free_bytes: number | null;
  total_bytes: number | null;
  format_offered: boolean;
  format_blocked: string;
  time_machine: boolean;
  samples: StickSampleRow[];
  sample_count: number;
  bytes_read: number;
  seconds: number;
  coverage: StickCoverageItem[];
  onelibrary_players: string[];
  temp_cleaned: boolean;
  writes: boolean;
  error?: string;
  code?: string;
}

export interface ErrorBody {
  error?: string;
  /** Stable code for a known error sentence. The page translates it. */
  code?: string;
  /** Placeholder values for a parameterized `code`. */
  params?: Record<string, string>;
  serato?: SeratoStatus | null;
}
