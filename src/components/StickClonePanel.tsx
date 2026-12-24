/**
 * Clone a gig USB to a second USB, or copy selected crates (#644).
 */

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import Button from "@mui/material/Button";
import Checkbox from "@mui/material/Checkbox";
import FormControlLabel from "@mui/material/FormControlLabel";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import type { StickCloneNameRow, StickCloneReport } from "../lib/api-types";
import { failureOf } from "../lib/api";
import { t } from "../lib/i18n";
import {
  fetchStickCloneListing,
  fetchStickClonePreview,
  postStickClone,
} from "../lib/gig/stick-clone";
import {
  hasStickCloneDest,
  stickCloneStatusText,
  type StickCloneMode,
} from "../lib/gig/stick-clone-view";
import { portableDriveRoot, portableSnapshot, subscribePortable } from "../lib/gig/portable";
import { tooltipRef } from "./tooltip-ref";
import { tips } from "../lib/ui/tooltip-strings";

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

function namesOf(rows: StickCloneNameRow[] | undefined): string[] {
  return (rows ?? []).map((row) => row.name ?? "").filter((name) => name.length > 0);
}

/**
 * Hash-checked stick clone. Never writes the source stick.
 */
export function StickClonePanel() {
  const live = useSyncExternalStore(subscribePortable, portableSnapshot, portableSnapshot);
  const source = portableDriveRoot(live.stickDrive || "");
  const [dest, setDest] = useState("");
  const [mode, setMode] = useState<StickCloneMode>("clone");
  const [crates, setCrates] = useState<string[]>([]);
  const [playlists, setPlaylists] = useState<string[]>([]);
  const [pickedCrates, setPickedCrates] = useState<string[]>([]);
  const [pickedPlaylists, setPickedPlaylists] = useState<string[]>([]);
  const [report, setReport] = useState<StickCloneReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const tokenRef = useRef(0);
  const ready = Boolean(source) && hasStickCloneDest(dest) && !busy;

  useEffect(() => {
    if (!source) {
      setReport(null);
      setCrates([]);
      setPlaylists([]);
      return;
    }
    const token = ++tokenRef.current;
    setError("");
    void fetchStickCloneListing(source)
      .then((payload) => {
        if (token !== tokenRef.current) return;
        setReport(payload);
        setCrates(namesOf(payload.crates));
        setPlaylists(namesOf(payload.playlists));
      })
      .catch((caught) => {
        if (token !== tokenRef.current) return;
        setError(failureOf(caught).message);
      });
  }, [source]);

  function toggle(list: string[], name: string, setList: (next: string[]) => void): void {
    setList(list.includes(name) ? list.filter((item) => item !== name) : [...list, name]);
  }

  async function run(confirm: boolean): Promise<void> {
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const payload = !confirm
        ? mode === "clone"
          ? await fetchStickClonePreview(source, dest)
          : await postStickClone({
              action: "preview",
              source,
              dest,
              mode,
              crates: pickedCrates,
              playlists: pickedPlaylists,
              confirm: false,
            })
        : await postStickClone({
            action: mode === "clone" ? "clone" : "copy",
            source,
            dest,
            crates: pickedCrates,
            playlists: pickedPlaylists,
            confirm: true,
            ...(report?.fingerprint ? { fingerprint: report.fingerprint } : {}),
          });
      if (token !== tokenRef.current) return;
      setReport(payload);
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  async function undo(): Promise<void> {
    const snapshot = report?.snapshot_id;
    if (!snapshot) return;
    const token = ++tokenRef.current;
    setBusy(true);
    setError("");
    try {
      const payload = await postStickClone({
        action: "undo",
        dest,
        confirm: true,
        snapshot_id: snapshot,
      });
      if (token !== tokenRef.current) return;
      setReport(payload);
    } catch (caught) {
      if (token !== tokenRef.current) return;
      setError(failureOf(caught).message);
    } finally {
      if (token === tokenRef.current) setBusy(false);
    }
  }

  return (
    <section id="stick-clone" className="operations" aria-labelledby="stick-clone-heading">
      <h2 id="stick-clone-heading" className="operations-heading">
        {t("stickClone.heading")}
      </h2>
      <p className="notice">{t("stickClone.intro")}</p>
      <TextField
        id="stick-clone-dest"
        label={t("stickClone.dest")}
        size="small"
        fullWidth
        value={dest}
        autoComplete="off"
        slotProps={{ htmlInput: { spellCheck: false } }}
        inputRef={tooltipRef(tips.stickCloneDest)}
        onChange={(event) => setDest(event.target.value)}
      />
      <label className="field" htmlFor="stick-clone-mode">
        <span className="field-label">{t("stickClone.mode")}</span>
        <select
          id="stick-clone-mode"
          value={mode}
          ref={tooltipRef(tips.stickCloneMode)}
          onChange={(event) => setMode(event.target.value as StickCloneMode)}
        >
          <option value="clone">{t("stickClone.modeClone")}</option>
          <option value="copy">{t("stickClone.modeCopy")}</option>
        </select>
      </label>
      {mode === "copy" ? (
        <Stack sx={{ mt: 1 }}>
          <p className="notice">{t("stickClone.crates")}</p>
          {crates.map((name) => (
            <FormControlLabel
              key={`crate-${name}`}
              control={
                <Checkbox
                  checked={pickedCrates.includes(name)}
                  onChange={() => toggle(pickedCrates, name, setPickedCrates)}
                  slotProps={{ input: { ref: tooltipRef(tips.stickCloneCrate) } }}
                />
              }
              label={name}
            />
          ))}
          <p className="notice">{t("stickClone.playlists")}</p>
          {playlists.map((name) => (
            <FormControlLabel
              key={`playlist-${name}`}
              control={
                <Checkbox
                  checked={pickedPlaylists.includes(name)}
                  onChange={() => toggle(pickedPlaylists, name, setPickedPlaylists)}
                  slotProps={{ input: { ref: tooltipRef(tips.stickClonePlaylist) } }}
                />
              }
              label={name}
            />
          ))}
        </Stack>
      ) : null}
      <Stack direction="row" spacing={1} sx={{ mt: 1, flexWrap: "wrap", gap: 1 }}>
        <Button
          id="stick-clone-preview"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!ready}
          ref={tooltipRef(tips.stickClonePreview)}
          onClick={() => {
            void run(false);
          }}
        >
          {t("stickClone.preview")}
        </Button>
        <Button
          id="stick-clone-write"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!ready}
          ref={tooltipRef(mode === "clone" ? tips.stickCloneClone : tips.stickCloneCopy)}
          onClick={() => {
            void run(true);
          }}
        >
          {mode === "clone" ? t("stickClone.clone") : t("stickClone.copy")}
        </Button>
        <Button
          id="stick-clone-undo"
          type="button"
          size="small"
          variant="outlined"
          sx={BUTTON_SX}
          disabled={!report?.snapshot_id || busy}
          ref={tooltipRef(tips.stickCloneUndo)}
          onClick={() => {
            void undo();
          }}
        >
          {t("stickClone.undo")}
        </Button>
      </Stack>
      <p id="stick-clone-status" className="notice" role="status" aria-live="polite">
        {error || stickCloneStatusText(report)}
      </p>
    </section>
  );
}
