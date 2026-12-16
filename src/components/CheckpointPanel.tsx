/**
 * Manual checkpoint before another DJ tool, and put-back for the crates it changed.
 */

import { useState } from "react";
import Button from "@mui/material/Button";
import { failureOf } from "../lib/api";
import { t } from "../lib/i18n";
import {
  CHECKPOINT_TOOLS,
  checkpointChanges,
  putBackCheckpoint,
  takeCheckpoint,
  type CheckpointChanges,
  type CheckpointTool,
} from "../lib/snapshots/checkpoint";
import { loadSnapshots } from "../lib/snapshots/restore";
import { tooltipRef } from "./tooltip-ref";
import { tips } from "../lib/ui/tooltip-strings";

function putBackPaths(changes: CheckpointChanges): { path: string; name: string }[] {
  const seen = new Set<string>();
  const rows: { path: string; name: string }[] = [];
  for (const crate of changes.emptied) {
    if (seen.has(crate.path)) continue;
    seen.add(crate.path);
    rows.push({ path: crate.path, name: crate.name });
  }
  for (const move of changes.moved) {
    if (seen.has(move.from_path)) continue;
    seen.add(move.from_path);
    rows.push({ path: move.from_path, name: move.from_name });
  }
  return rows;
}

/**
 * Tool choice, checkpoint, the read-only changes list, and put-back.
 */
export function CheckpointPanel() {
  const [tool, setTool] = useState<CheckpointTool>("Lexicon");
  const [snapshotId, setSnapshotId] = useState("");
  const [changes, setChanges] = useState<CheckpointChanges | null>(null);
  const [action, setAction] = useState<"" | "save" | "put">("");
  const [status, setStatus] = useState("");

  async function refresh(id: string): Promise<void> {
    setChanges(await checkpointChanges(id));
  }

  return (
    <section id="checkpoint-panel" aria-label={t("snapshots.changesHeading")}>
      <p id="checkpoint-automatic" className="notice" ref={tooltipRef(tips.checkpointAutomatic)}>
        {t("snapshots.checkpointAutomatic")}
      </p>
      <div className="browser-bar">
        <label htmlFor="checkpoint-tool">{t("snapshots.checkpointTool")}</label>
        <select
          id="checkpoint-tool"
          aria-label={t("snapshots.checkpointTool")}
          ref={tooltipRef(tips.checkpointTool)}
          value={tool}
          disabled={action !== ""}
          onChange={(event) => {
            const next = CHECKPOINT_TOOLS.find((item) => item === event.target.value);
            if (next) setTool(next);
          }}
        >
          {CHECKPOINT_TOOLS.map((item) => (
            <option key={item} value={item}>{item}</option>
          ))}
        </select>
        <Button
          id="checkpoint-take"
          type="button"
          ref={tooltipRef(tips.checkpoint)}
          disabled={action !== ""}
          onClick={() => {
            setAction("save");
            setStatus("");
            takeCheckpoint(tool)
              .then(async (saved) => {
                setSnapshotId(saved.snapshot.id);
                await refresh(saved.snapshot.id);
                await loadSnapshots();
                setStatus(t("snapshots.checkpointSaved"));
              })
              .catch((error: unknown) => setStatus(failureOf(error).message))
              .finally(() => setAction(""));
          }}
        >
          {action === "save" ? t("snapshots.checkpointSaving") : t("snapshots.checkpoint")}
        </Button>
      </div>
      <div id="checkpoint-changes" ref={tooltipRef(tips.checkpointChanges)}>
        <p className="files-path">{t("snapshots.changesHeading")}</p>
        {changes == null ? null : changes.renamed.length + changes.emptied.length + changes.moved.length + changes.added.length === 0 ? (
          <p className="empty-list">{t("snapshots.changesEmpty")}</p>
        ) : (
          <ul>
            {changes.renamed.map((row) => (
              <li key={`${row.from_path}-${row.to_path}`}>
                {t("snapshots.changeRenamed", { from_name: row.from_name, to_name: row.to_name })}
              </li>
            ))}
            {changes.emptied.map((row) => (
              <li key={row.path}>{t("snapshots.changeEmptied", { name: row.name })}</li>
            ))}
            {changes.moved.map((row) => (
              <li key={`${row.from_path}-${row.track}`}>
                {t("snapshots.changeMoved", {
                  track: row.track,
                  from_name: row.from_name,
                  to_name: row.to_name,
                })}
              </li>
            ))}
            {changes.added.map((row) => (
              <li key={row.path}>{t("snapshots.changeAdded", { name: row.name })}</li>
            ))}
          </ul>
        )}
      </div>
      {changes == null ? null : putBackPaths(changes).map((row, index) => (
        <Button
          key={row.path}
          id={`checkpoint-put-${index}`}
          type="button"
          ref={tooltipRef(tips.putBackCrate)}
          disabled={action !== "" || !snapshotId}
          aria-label={t("snapshots.putBackCrateNamed", { name: row.name })}
          onClick={() => {
            setAction("put");
            setStatus("");
            putBackCheckpoint(snapshotId, row.path)
              .then(async () => {
                await refresh(snapshotId);
                await loadSnapshots();
                setStatus(t("snapshots.checkpointPut"));
              })
              .catch((error: unknown) => setStatus(failureOf(error).message))
              .finally(() => setAction(""));
          }}
        >
          {t("snapshots.putBackCrate")}
        </Button>
      ))}
      <Button
        id="checkpoint-put-all"
        type="button"
        ref={tooltipRef(tips.putBackAll)}
        disabled={action !== "" || !snapshotId}
        onClick={() => {
          setAction("put");
          setStatus("");
          putBackCheckpoint(snapshotId)
            .then(async () => {
              await refresh(snapshotId);
              await loadSnapshots();
              setStatus(t("snapshots.checkpointPut"));
            })
            .catch((error: unknown) => setStatus(failureOf(error).message))
            .finally(() => setAction(""));
        }}
      >
        {action === "put" ? t("snapshots.checkpointPutting") : t("snapshots.putBackAll")}
      </Button>
      <p id="checkpoint-status" className="notice" role="status" aria-live="polite">{status}</p>
    </section>
  );
}
