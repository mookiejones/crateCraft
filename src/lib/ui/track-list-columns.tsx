/**
 * MUI X Data Grid column defs for crate and history lists.
 *
 * Play is its own first column. Title is the name plus swatch, emoji,
 * a prepped mark, a played tonight mark, a named unplayable reason, and missing or offline badges.
 * Sort keys match the keys `buildView` already uses.
 */

import type { MouseEvent } from "react";
import type { GridColDef, GridRenderCellParams } from "@mui/x-data-grid";
import type { Track } from "../api-types";
import { clockLabel, colorHex, dateLabel, lengthLabel, trackEnergy } from "../format";
import { formatNumber, t, type MessageKey } from "../i18n";
import { playerStrings } from "../player/player-strings";
import { PlayButton } from "../../components/PlayButton";
import { WavePreview } from "../../components/WavePreview";
import { state } from "../state";
import { PlayedTonightMark } from "../../components/PlayedTonightControls";
import { isUnplayableReason, unplayableLabel, unplayableTip } from "../tracks/unplayable-reason";
import { preppedView } from "./prepped-mark";
import { tooltipRef } from "./tooltip";
import { sortTip, tips, type TipSpec } from "./tooltip-strings";

export type TrackColumnField =
  | "play"
  | "name"
  | "artist"
  | "bpm"
  | "key"
  | "energy"
  | "genre"
  | "time_added"
  | "last_played"
  | "play_count"
  | "length_ms"
  | "deck"
  | "played"
  | "start";

export type DataColumnField = Exclude<TrackColumnField, "play">;

/** 8.5rem at 16px. Spanish “Reproducida” fits without clipping. */
export const HISTORY_PLAYED_WIDTH = 136;

export const TRACK_COLUMN_FIELDS: DataColumnField[] = [
  "name",
  "artist",
  "bpm",
  "key",
  "energy",
  "genre",
  "time_added",
  "last_played",
  "play_count",
  "length_ms",
];

export const HISTORY_COLUMN_FIELDS: DataColumnField[] = [
  "name",
  "artist",
  "deck",
  "played",
  "start",
];

const COLUMN_LABEL: Record<DataColumnField, MessageKey> = {
  name: "column.title",
  artist: "column.artist",
  bpm: "column.bpm",
  key: "column.key",
  energy: "column.energy",
  genre: "column.genre",
  time_added: "column.added",
  last_played: "column.lastPlayed",
  play_count: "column.plays",
  length_ms: "column.time",
  deck: "column.deck",
  played: "column.played",
  start: "column.time",
};

const NUMERIC = new Set<TrackColumnField>([
  "bpm",
  "energy",
  "time_added",
  "last_played",
  "play_count",
  "length_ms",
  "start",
]);

export type TrackListColumnHandlers = {
  selectTrack: (id: number) => void;
  onFocusList: () => void;
};

function Cell({ text, numeric = false }: { text: string; numeric?: boolean }) {
  return <span className={numeric ? "cell num" : "cell"}>{text}</span>;
}

/**
 * Title cell: name, color swatch, emoji, prepped mark, played tonight, and unplayable word.
 *
 * Play lives in its own column. The mark is omitted when the row has no
 * `prepped` field, which is how history rows stay unmarked. A live
 * unplayable reason replaces the older missing and offline badges.
 *
 * @param track Row.
 * @returns Title contents.
 */
export function TrackTitleCell({ track }: { track: Track }) {
  const hex = colorHex(track.color);
  const mark = preppedView(track);
  const reason = isUnplayableReason(track.unplayable_reason) ? track.unplayable_reason : null;
  return (
    <span className="cell">
      <span className="title-line">
        {hex ? <span className="swatch" style={{ background: hex }} /> : null}
        {track.emoji ? <span>{track.emoji}</span> : null}
        <span className="title">{track.name || t("track.untitled")}</span>
        {mark ? (
          <span
            className={`prepped-mark prepped-mark-${mark.state}`}
            tabIndex={0}
            aria-label={mark.sentence}
            ref={tooltipRef(mark.tip)}
          >
            <span className="prepped-word" aria-hidden="true">{mark.visible}</span>
          </span>
        ) : null}
        {reason ? (
          <span className="unplayable-word" tabIndex={0} ref={tooltipRef(unplayableTip(reason))}>
            {unplayableLabel(reason)}
          </span>
        ) : track.offline ? (
          <span className="offline-word">{t("track.offlineBadge")}</span>
        ) : track.missing ? (
          <span className="missing-word">{t("track.missingBadge")}</span>
        ) : null}
        {track.stems ? <span className="missing-word">{t("track.stemsBadge")}</span> : null}
        <PlayedTonightMark trackId={track.id} entry={track.entry === true} />
      </span>
    </span>
  );
}

function playCell(params: GridRenderCellParams<Track>, handlers: TrackListColumnHandlers) {
  if (params.row.entry) return null;
  const name = params.row.name || playerStrings.untitled;
  function onPlayClick(event: MouseEvent<HTMLButtonElement>): void {
    event.stopPropagation();
    void handlers.selectTrack(params.row.id);
    handlers.onFocusList();
  }
  return (
    <PlayButton
      variant="row"
      trackId={params.row.id}
      name={name}
      onClickExtra={onPlayClick}
    />
  );
}

function textOf(track: Track, field: TrackColumnField): string {
  switch (field) {
    case "artist":
      return track.artist ?? "";
    case "bpm":
      return track.bpm == null
        ? ""
        : formatNumber(Math.round(Number(track.bpm) * 100) / 100, { maximumFractionDigits: 2 });
    case "key":
      return track.key ?? "";
    case "energy": {
      const value = trackEnergy(track);
      return value == null ? "" : formatNumber(value);
    }
    case "genre":
      return track.genre ?? "";
    case "time_added":
      return dateLabel(track.time_added);
    case "last_played":
      return dateLabel(track.last_played);
    case "play_count":
      return track.play_count == null ? "" : formatNumber(Number(track.play_count));
    case "length_ms":
      return lengthLabel(track.length_ms);
    case "deck":
      return track.deck || "";
    case "played":
      return track.played || "";
    case "start":
      return clockLabel(track.start);
    default:
      return "";
  }
}

function headerTip(field: TrackColumnField, label: string): TipSpec {
  if (field === "play") return tips.playColumn;
  return sortTip(field, label);
}

function dataColumn(field: DataColumnField): GridColDef<Track> {
  const label = t(COLUMN_LABEL[field]);
  const numeric = NUMERIC.has(field);
  const grow = field === "name" || field === "artist" || field === "genre";
  const minWidth =
    field === "name" ? 140 : field === "artist" ? 100 : field === "played" ? HISTORY_PLAYED_WIDTH : 56;
  const column: GridColDef<Track> = {
    field,
    headerName: label,
    description: t(headerTip(field, label).key, headerTip(field, label).params),
    minWidth,
    align: numeric ? "right" : "left",
    headerAlign: "left",
    sortable: true,
    filterable: false,
    renderCell: (params) =>
      field === "name" ? (
        <TrackTitleCell track={params.row} />
      ) : (
        <Cell text={textOf(params.row, field)} numeric={numeric} />
      ),
  };
  if (grow) {
    column.flex = 1;
    return column;
  }
  column.width = field === "played" ? HISTORY_PLAYED_WIDTH : 88;
  return column;
}

/**
 * Column set for one list pane.
 *
 * History hides Play and swaps the crate fields for deck, played, and
 * start. The crate list puts a waveform preview after the title (#541). Callers pass the current locale through `t()` by calling this
 * on each render.
 *
 * @param history True when the History view is open.
 * @param handlers Play click and list focus.
 * @returns Community Data Grid column defs.
 */
export function trackListColumns(
  history: boolean,
  handlers: TrackListColumnHandlers,
): GridColDef<Track>[] {
  const playLabel = t("column.play");
  const play: GridColDef<Track> = {
    field: "play",
    headerName: "",
    description: t("tooltip.playColumn"),
    width: 44,
    minWidth: 44,
    maxWidth: 44,
    sortable: false,
    filterable: false,
    hideable: false,
    resizable: false,
    disableColumnMenu: true,
    align: "center",
    headerAlign: "center",
    renderHeader: () => <span className="visually-hidden">{playLabel}</span>,
    renderCell: (params) => playCell(params, handlers),
  };
  const fields = history ? HISTORY_COLUMN_FIELDS : TRACK_COLUMN_FIELDS;
  if (history) return [play, ...fields.map(dataColumn)];
  const previewLabel = t("column.preview");
  const preview: GridColDef<Track> = {
    field: "preview",
    headerName: previewLabel,
    description: t("tooltip.previewColumn"),
    width: 96,
    minWidth: 72,
    sortable: false,
    filterable: false,
    disableColumnMenu: true,
    renderCell: (params) =>
      params.row.entry ? null : (
        <WavePreview
          trackId={params.row.id}
          name={params.row.name || playerStrings.untitled}
          space={state.space}
          lengthMs={params.row.length_ms == null ? null : Number(params.row.length_ms)}
        />
      ),
  };
  const [name, ...others] = fields.map(dataColumn);
  return [play, name!, preview, ...others];
}

/**
 * Visible header labels, Play omitted, for tests and locale checks.
 *
 * @param history True when the History view is open.
 * @returns Translated header names in paint order.
 */
export function trackListHeaderLabels(history: boolean): string[] {
  if (history) return HISTORY_COLUMN_FIELDS.map((field) => t(COLUMN_LABEL[field]));
  const [first, ...rest] = TRACK_COLUMN_FIELDS.map((field) => t(COLUMN_LABEL[field]));
  return [first!, t("column.preview"), ...rest];
}
