/**
 * Checkpoint before Lexicon, rekordbox, or Engine DJ changes the library.
 *
 * The server writes only for checkpoint and for put-back with confirm true.
 */

import { postJSON } from "../api";

export const CHECKPOINT_TOOLS = ["Lexicon", "rekordbox", "Engine DJ"] as const;

export type CheckpointTool = (typeof CHECKPOINT_TOOLS)[number];

export interface CheckpointCrate {
  drive_id: string;
  path: string;
  name: string;
}

export interface CheckpointRename {
  drive_id: string;
  from_path: string;
  from_name: string;
  to_path: string;
  to_name: string;
}

export interface CheckpointMove {
  drive_id: string;
  track: string;
  from_path: string;
  from_name: string;
  to_path: string;
  to_name: string;
}

export interface CheckpointChanges {
  snapshot_id: string;
  wrote: boolean;
  preview?: boolean;
  renamed: CheckpointRename[];
  emptied: CheckpointCrate[];
  moved: CheckpointMove[];
  added: CheckpointCrate[];
}

export interface CheckpointSaved {
  ok: boolean;
  automatic: boolean;
  snapshot: { id: string; label: string };
}

/**
 * Save a manual checkpoint labelled with the tool. The library is not changed.
 *
 * @param tool Lexicon, rekordbox, or Engine DJ.
 * @returns The saved snapshot.
 */
export function takeCheckpoint(tool: CheckpointTool): Promise<CheckpointSaved> {
  return postJSON<CheckpointSaved>("/api/snapshots", { action: "checkpoint", tool });
}

/**
 * Read crate changes since a checkpoint. Nothing is written.
 *
 * @param id Checkpoint snapshot id.
 * @returns Renamed, emptied, moved, and added crates.
 */
export function checkpointChanges(id: string): Promise<CheckpointChanges> {
  return postJSON<CheckpointChanges>("/api/snapshots", { action: "checkpoint-changes", id });
}

/**
 * Put crates back. confirm true is sent only from the button click.
 *
 * @param id Checkpoint snapshot id.
 * @param path Crate path for one crate. Omit it to put the checkpoint back.
 * @returns The server result.
 */
export function putBackCheckpoint(id: string, path?: string): Promise<{ wrote?: boolean }> {
  const body: { action: string; id: string; confirm: true; path?: string } = {
    action: "checkpoint-put",
    id,
    confirm: true,
  };
  if (path) body.path = path;
  return postJSON("/api/snapshots", body);
}
