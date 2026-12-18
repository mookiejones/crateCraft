/**
 * Story cards for a DJ Wrapped year.
 *
 * The text comes from GET /api/wrapped. A path-shaped title, artist,
 * genre, or key is left off the card. The canvas is 1080 by 1920.
 * Saving and copying stay in the browser.
 */

import type {
  WrappedOldest,
  WrappedReport,
} from "../api-types";
import { t } from "../i18n";

export const CARD_WIDTH = 1080;
export const CARD_HEIGHT = 1920;

const YEAR_MIN = 1970;
const YEAR_MAX = 2100;
const AUDIO_EXT = /(?:^|[/\\])[^/\\\s]+\.(?:mp3|wav|aiff|aif|flac|m4a|mp4|ogg|aac|alac)\b/i;

export interface WrappedCard {
  id: string;
  heading: string;
  lines: readonly string[];
}

/**
 * Return whether `text` is an absolute path or a path-shaped name.
 *
 * A middle slash in a title such as "Club / Remix" stays. A drive
 * letter, a home folder, or a slash plus an audio extension does not.
 */
export function isWrappedPath(text: string): boolean {
  if (text.includes("\\") || text.startsWith("/") || text.startsWith("~")) return true;
  if (text.length >= 2 && /[A-Za-z]/.test(text[0] ?? "") && text[1] === ":") return true;
  const folded = text.toLowerCase();
  if (folded.includes("/users/") || folded.includes("/volumes/") || folded.includes("/home/")) {
    return true;
  }
  return AUDIO_EXT.test(text);
}

/**
 * Return shareable text, or empty when the value is a path.
 */
export function shareText(value: unknown): string {
  const text = String(value ?? "").trim();
  if (!text || isWrappedPath(text)) return "";
  return text;
}

/**
 * Parse the year box. Four digits from 1970 through 2100.
 *
 * @returns The year, or null when the box is not that shape.
 */
export function parseWrappedYear(raw: string): number | null {
  if (!/^\d{4}$/.test(raw)) return null;
  const year = Number(raw);
  if (year < YEAR_MIN || year > YEAR_MAX) return null;
  return year;
}

/**
 * PNG name with no path separators.
 */
export function cardFileName(year: number, id: string): string {
  const digits = String(year).replace(/\D/g, "") || "0";
  const slug = id.toLowerCase().replace(/[^a-z0-9-]/g, "") || "card";
  return `dj-wrapped-${digits}-${slug}.png`;
}

function counted(label: string, count: number): string | null {
  const safe = shareText(label);
  if (!safe) return null;
  const line = t("wrapped.line", { label: safe, count });
  return shareText(line) || null;
}

function person(title: string, artist: string): string | null {
  const safeTitle = shareText(title);
  const safeArtist = shareText(artist);
  if (safeTitle && safeArtist) {
    const line = t("wrapped.trackLine", { title: safeTitle, artist: safeArtist });
    return shareText(line) || null;
  }
  return safeTitle || safeArtist || null;
}

function playedTime(report: WrappedReport): string | null {
  if (report.plays === 0) return null;
  if (report.played_time_known === 0) return t("wrapped.playedTimeUnknown");
  const seconds = Math.max(0, Math.floor(report.played_seconds));
  if (seconds < 60) return t("wrapped.playedTimeSeconds", { seconds });
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (hours === 0) return t("wrapped.playedTimeMinutes", { minutes });
  return t("wrapped.playedTime", { hours, minutes });
}

function oldestLine(oldest: WrappedOldest | null): string | null {
  if (!oldest) return null;
  if (oldest.field !== "year" && oldest.field !== "time_added") return null;
  const title = shareText(oldest.title) || shareText(oldest.artist);
  const value = shareText(oldest.value);
  if (!title || !value) return null;
  const field = oldest.field === "year" ? t("wrapped.field.year") : t("wrapped.field.timeAdded");
  const line = t("wrapped.oldestLine", { title, field, value });
  return shareText(line) || null;
}

function pushCard(cards: WrappedCard[], id: string, heading: string, lines: string[]): void {
  if (lines.length === 0) return;
  cards.push({ id, heading, lines });
}

/**
 * Build the year, tracks, artists, sound, and firsts cards.
 *
 * A year with no plays and no gigs is one card that names the year.
 * Adds still appear when the library stored them.
 */
export function wrappedCards(report: WrappedReport): WrappedCard[] {
  const yearLines: string[] = [];
  if (report.plays === 0 && report.gigs === 0) {
    yearLines.push(t("wrapped.empty", { year: String(report.year) }));
  } else {
    yearLines.push(t("wrapped.plays", { count: report.plays }));
    yearLines.push(t("wrapped.gigs", { count: report.gigs }));
    const time = playedTime(report);
    if (time) yearLines.push(time);
  }
  if (report.new_adds > 0 || report.new_adds_played > 0) {
    yearLines.push(t("wrapped.addsLine", {
      added: report.new_adds,
      played: report.new_adds_played,
    }));
  }
  const cards: WrappedCard[] = [{
    id: "year",
    heading: t("wrapped.title", { year: String(report.year) }),
    lines: yearLines,
  }];

  const tracks: string[] = [];
  for (const row of report.top_tracks) {
    const who = person(row.title, row.artist);
    if (!who) continue;
    const line = t("wrapped.line", { label: who, count: row.plays });
    const safe = shareText(line);
    if (safe) tracks.push(safe);
  }
  pushCard(cards, "tracks", t("wrapped.tracks"), tracks);

  const artists: string[] = [];
  for (const row of report.top_artists) {
    const line = counted(row.artist, row.plays);
    if (line) artists.push(line);
  }
  pushCard(cards, "artists", t("wrapped.artists"), artists);

  const sound: string[] = [];
  for (const row of report.top_genres) {
    const line = counted(row.genre, row.plays);
    if (line) sound.push(line);
  }
  if (
    typeof report.usual_tempo === "number"
    && Number.isFinite(report.usual_tempo)
    && report.usual_tempo > 0
  ) {
    sound.push(t("wrapped.tempoValue", { bpm: report.usual_tempo }));
  }
  for (const row of report.usual_keys) {
    const line = counted(row.key, row.plays);
    if (line) sound.push(line);
  }
  pushCard(cards, "sound", t("wrapped.sound"), sound);

  const firsts: string[] = [];
  if (report.first_time_plays > 0) {
    firsts.push(t("wrapped.firstCount", { count: report.first_time_plays }));
  }
  for (const row of report.first_plays) {
    const line = person(row.title, row.artist);
    if (line) firsts.push(line);
  }
  const oldest = oldestLine(report.oldest);
  if (oldest) firsts.push(oldest);
  pushCard(cards, "firsts", t("wrapped.first"), firsts);

  return cards;
}

/**
 * Plain text of every card, for the page and for tests.
 */
export function cardPlainText(cards: readonly WrappedCard[]): string {
  return cards.map((card) => [card.heading, ...card.lines].join("\n")).join("\n");
}

function drawWrapped(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  lineHeight: number,
  maxWidth: number,
): number {
  const words = text.split(/\s+/).filter((word) => word.length > 0);
  let line = "";
  for (const word of words) {
    if (y > CARD_HEIGHT - 80) return y;
    const next = line ? `${line} ${word}` : word;
    if (line && ctx.measureText(next).width > maxWidth) {
      ctx.fillText(line, x, y);
      y += lineHeight;
      line = word;
    } else {
      line = next;
    }
  }
  if (line && y <= CARD_HEIGHT - 80) {
    ctx.fillText(line, x, y);
    y += lineHeight;
  }
  return y;
}

/**
 * Read one paint from the token sheet. Named colors cover a page
 * that has not loaded tokens.css.
 */
function tokenPaint(name: string, fallback: string): string {
  if (typeof document === "undefined") return fallback;
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

/**
 * Paint one card. A missing 2D context leaves the canvas blank.
 */
export function paintCard(canvas: HTMLCanvasElement, card: WrappedCard): void {
  canvas.width = CARD_WIDTH;
  canvas.height = CARD_HEIGHT;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.fillStyle = tokenPaint("--color-bg", "black");
  ctx.fillRect(0, 0, CARD_WIDTH, CARD_HEIGHT);
  ctx.fillStyle = tokenPaint("--color-primary", "orange");
  ctx.fillRect(72, 96, 120, 8);
  ctx.fillStyle = tokenPaint("--color-text", "white");
  ctx.font = "64px system-ui, sans-serif";
  let y = drawWrapped(ctx, card.heading, 72, 200, 76, CARD_WIDTH - 144);
  ctx.font = "40px system-ui, sans-serif";
  y += 16;
  for (const line of card.lines) {
    if (y > CARD_HEIGHT - 80) break;
    y = drawWrapped(ctx, line, 72, y, 56, CARD_WIDTH - 144);
  }
}
