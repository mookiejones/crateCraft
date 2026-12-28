/**
 * Crate action buttons painted by React.
 *
 * New, Rename, and Delete stay on the row. Color, Preset, Tree, Sync folder,
 * Local copy, Auto cues, Cull, Swap streaming, Pin, Rename from tags, Leave crate alone, Refresh, and Queue crate sit under More. Ids stay the ones the
 * desktop menu and tests click. Tooltips use `tooltip.*` through
 * `setTooltip`. Outlined MUI Buttons, size small.
 */

import { useCallback, useEffect, useState } from "react";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import FormControlLabel from "@mui/material/FormControlLabel";
import Checkbox from "@mui/material/Checkbox";
import Typography from "@mui/material/Typography";
import { AutoCuesDialog } from "../components/AutoCuesDialog";
import { CullDialog } from "../components/CullDialog";
import { CrateRelinkDialog } from "../components/CrateRelinkDialog";
import { VenueRepeatDialog } from "../components/VenueRepeatDialog";
import { CrateOverflowMenu } from "../components/CrateOverflowMenu";
import { tooltipRef } from "../components/tooltip-ref";
import { useCrates } from "../containers/CrateContext";
import { failureOf, postJSON } from "../lib/api";
import { queueCrate } from "../lib/batch/batch-store";
import { activeCrateId, canQueueActiveCrate } from "../lib/crates/crate-store";
import {
  localMirrorBlocked,
  localMirrorDone,
  localMirrorSummary,
  type LocalMirrorReply,
} from "../lib/crates/local-mirror";
import { isQueuedWrite } from "../lib/crates/queue-notice";
import { t } from "../lib/i18n";
import { neverExportLines } from "../lib/never-export";
import {
  crateIsLeftAlone,
  loadSampleStatus,
  setCrateLeftAlone,
} from "../lib/sample-run";
import { copiesChipText } from "../lib/snapshots/copies-view";
import { state } from "../lib/state";
import { setNotice } from "../lib/ui/notice-store";
import { tips } from "../lib/ui/tooltip-strings";

const BUTTON_SX = { textTransform: "none" as const, minWidth: 0 };

/**
 * Preview and write a local-only copy of the open crate.
 *
 * Preview posts when the dialog opens. Create posts only after that plan
 * can be written. Streaming tracks stay in the original crate.
 */
function LocalMirrorDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [reply, setReply] = useState<LocalMirrorReply | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [skipNeverExport, setSkipNeverExport] = useState(false);

  useEffect(() => {
    if (!open) setSkipNeverExport(false);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const crate = state.activeCrate;
    if (typeof crate !== "number") {
      setReply(null);
      setError("");
      setLoading(false);
      return;
    }
    let cancel = false;
    setLoading(true);
    setError("");
    setReply(null);
    void postJSON<LocalMirrorReply>("/api/local-mirror", {
      action: "preview",
      space: state.space,
      crate,
      never_export: !skipNeverExport,
    }).then((body) => {
      if (cancel) return;
      setReply(body);
      setLoading(false);
    }).catch((err: unknown) => {
      if (cancel) return;
      const failure = failureOf(err);
      setError(failure.message);
      setLoading(false);
      if (failure.status === 409) {
        void import("../lib/ui/views").then((views) => {
          views.lockDown(failure);
          onClose();
        });
      }
    });
    return () => {
      cancel = true;
    };
  }, [open, onClose, skipNeverExport]);

  async function createCopy(): Promise<void> {
    const crate = state.activeCrate;
    if (typeof crate !== "number") return;
    setBusy(true);
    setError("");
    try {
      const body = await postJSON<LocalMirrorReply>("/api/local-mirror", {
        action: "create",
        confirm: true,
        space: state.space,
        crate,
        never_export: !skipNeverExport,
      });
      onClose();
      if (isQueuedWrite(body)) {
        setNotice(t("gigLock.queued"));
        return;
      }
      setNotice(localMirrorDone(body));
      const views = await import("../lib/ui/views");
      await views.loadLibrary();
    } catch (err: unknown) {
      const failure = failureOf(err);
      setError(failure.message);
      if (failure.status === 409) {
        const views = await import("../lib/ui/views");
        views.lockDown(failure);
        onClose();
      }
    } finally {
      setBusy(false);
    }
  }

  const blocked = localMirrorBlocked(reply);
  const summary = loading
    ? t("localMirror.counting")
    : error || (reply ? localMirrorSummary(reply) : "");

  return (
    <Dialog
      open={open}
      onClose={(_event, reason) => {
        if (reason === "backdropClick") return;
        onClose();
      }}
      aria-labelledby="local-mirror-title"
      fullWidth
      maxWidth="sm"
    >
      <DialogTitle id="local-mirror-title">{t("localMirror.title")}</DialogTitle>
      <DialogContent>
        <DialogContentText id="local-mirror-summary" aria-live="polite">
          {summary}
        </DialogContentText>
        {neverExportLines(reply?.never_export).map((line) => (
          <Typography key={line} className="dialog-note" component="p">{line}</Typography>
        ))}
        <FormControlLabel
          control={
            <Checkbox
              id="local-mirror-never-export-skip"
              checked={skipNeverExport}
              slotProps={{ input: { ref: tooltipRef(tips.neverExportLocalSkip) } }}
              onChange={(event) => setSkipNeverExport(event.target.checked)}
            />
          }
          label={t("neverExport.skip")}
        />
      </DialogContent>
      <DialogActions>
        <Button
          id="local-mirror-cancel"
          type="button"
          ref={tooltipRef(tips.localMirrorCancel)}
          onClick={onClose}
        >
          {t("common.cancel")}
        </Button>
        <Button
          id="local-mirror-create"
          type="button"
          variant="contained"
          ref={tooltipRef(tips.localMirrorCreate)}
          disabled={loading || busy || error !== "" || blocked || reply === null}
          onClick={() => {
            void createCopy();
          }}
        >
          {t("localMirror.create")}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/**
 * New, rename, delete, and a More menu for the rest.
 */
export function CrateActions() {
  const crates = useCrates();
  const [mirrorOpen, setMirrorOpen] = useState(false);
  const closeMirror = useCallback(() => setMirrorOpen(false), []);
  const [autoCuesOpen, setAutoCuesOpen] = useState(false);
  const closeAutoCues = useCallback(() => setAutoCuesOpen(false), []);
  const [cullOpen, setCullOpen] = useState(false);
  const closeCull = useCallback(() => setCullOpen(false), []);
  const [relinkOpen, setRelinkOpen] = useState(false);
  const closeRelink = useCallback(() => setRelinkOpen(false), []);
  const [venueOpen, setVenueOpen] = useState(false);
  const closeVenue = useCallback(() => setVenueOpen(false), []);
  const [leftAlone, setLeftAlone] = useState<boolean | null>(null);
  const [leaving, setLeaving] = useState(false);
  const crateId = activeCrateId();
  useEffect(() => {
    setLeftAlone(null);
  }, [crateId]);
  const copiesLabel = copiesChipText(crates.copies);

  async function toggleLeaveAlone(): Promise<void> {
    const id = activeCrateId();
    if (id === null || leaving) return;
    setLeaving(true);
    try {
      const status = await loadSampleStatus();
      const on = crateIsLeftAlone(status, id);
      const next = await setCrateLeftAlone(id, !on);
      const now = crateIsLeftAlone(next, id);
      setLeftAlone(now);
      setNotice(t(now ? "crates.leftAloneOn" : "crates.leftAloneOff"));
    } catch (error) {
      setNotice(failureOf(error).message, "error");
    } finally {
      setLeaving(false);
    }
  }
  return (
    <>
      {copiesLabel ? (
        <Chip
          id="library-copies"
          size="small"
          label={copiesLabel}
          ref={tooltipRef(tips.libraryCopies)}
        />
      ) : (
        <span id="library-copies" hidden />
      )}
      <Button
        id="crate-new"
        type="button"
        size="small"
        variant="outlined"
        sx={BUTTON_SX}
        ref={tooltipRef(tips.crateNew)}
        disabled={!crates.canCreate}
        onClick={() => crates.create()}
      >
        {t("crates.new")}
      </Button>
      <Button
        id="crate-rename"
        type="button"
        size="small"
        variant="outlined"
        sx={BUTTON_SX}
        ref={tooltipRef(tips.crateRename)}
        disabled={!crates.canRename}
        onClick={() => crates.rename()}
      >
        {t("crates.rename")}
      </Button>
      <Button
        id="crate-delete"
        type="button"
        size="small"
        variant="outlined"
        sx={BUTTON_SX}
        ref={tooltipRef(tips.crateDelete)}
        disabled={!crates.canDelete}
        onClick={() => crates.remove()}
      >
        {t("common.delete")}
      </Button>
      <CrateOverflowMenu
        buttonId="crate-actions-more"
        menuId="crate-actions-menu"
        moreLabel={t("crates.moreActions")}
        items={[
          {
            id: "crate-color",
            label: t("field.color"),
            tip: tips.crateColor,
            disabled: !crates.canColor,
            onClick: () => crates.color(),
          },
          {
            id: "crate-preset",
            label: t("presets.button"),
            tip: tips.cratePreset,
            ariaHasPopup: "dialog",
            disabled: !crates.canPreset,
            onClick: () => crates.preset(),
          },
          {
            id: "crate-tree",
            label: t("crateTree.button"),
            tip: tips.crateTree,
            ariaHasPopup: "dialog",
            disabled: !crates.canTree,
            onClick: () => crates.tree(),
          },
          {
            id: "crate-folder-sync",
            label: t("folderSync.button"),
            tip: tips.crateFolderSync,
            ariaHasPopup: "dialog",
            disabled: !crates.canFolderSync,
            onClick: () => crates.folderSync(),
          },
          {
            id: "crate-local-mirror",
            label: t("localMirror.button"),
            tip: tips.crateLocalMirror,
            ariaHasPopup: "dialog",
            disabled: !crates.writable || !crates.crateChosen,
            onClick: () => setMirrorOpen(true),
          },
          {
            id: "crate-auto-cues",
            label: t("autoCues.button"),
            tip: tips.crateAutoCues,
            ariaHasPopup: "dialog",
            disabled: !crates.writable || !crates.crateChosen,
            onClick: () => setAutoCuesOpen(true),
          },
          {
            id: "crate-cull",
            label: t("cull.button"),
            tip: tips.cull,
            ariaHasPopup: "dialog",
            disabled: !crates.writable || !crates.crateChosen,
            onClick: () => setCullOpen(true),
          },
          {
            id: "crate-relink",
            label: t("crateRelink.button"),
            tip: tips.crateRelink,
            ariaHasPopup: "dialog",
            disabled: !crates.crateChosen,
            onClick: () => setRelinkOpen(true),
          },
          {
            id: "crate-venue-repeat",
            label: t("venueRepeat.button"),
            tip: tips.crateVenueRepeat,
            ariaHasPopup: "dialog",
            disabled: !crates.crateChosen,
            onClick: () => setVenueOpen(true),
          },
          {
            id: "crate-pin",
            label: t(crates.activePinned ? "cratePins.unpin" : "cratePins.pin"),
            tip: crates.activePinned ? tips.crateUnpin : tips.cratePin,
            ariaPressed: crates.activePinned,
            disabled: !crates.crateChosen,
            onClick: () => {
              const id = activeCrateId();
              if (id !== null) crates.togglePin(id);
            },
          },
          {
            id: "crate-rename-from-tags",
            label: t("files.renameFromTags"),
            tip: tips.crateRenameFromTags,
            ariaHasPopup: "dialog",
            disabled: !crates.canRenameFromTags,
            onClick: (button) => crates.renameFromTags(button),
          },
          {
            id: "crate-leave-alone",
            label: t("crates.leaveAlone"),
            tip: tips.crateLeaveAlone,
            ariaPressed: leftAlone === true,
            disabled: !crates.crateChosen || leaving,
            onClick: () => {
              void toggleLeaveAlone();
            },
          },
          {
            id: "crate-refresh",
            label: t("presets.refresh"),
            tip: tips.crateRefresh,
            hidden: crates.refreshHidden,
            disabled: !crates.canRefresh,
            onClick: () => crates.refresh(),
          },
          {
            id: "crate-queue-batch",
            label: t("batch.queueCrate"),
            tip: tips.batchQueueCrate,
            disabled: !canQueueActiveCrate(),
            onClick: () => {
              const id = activeCrateId();
              if (id !== null) void queueCrate(id);
            },
          },
        ]}
      />
      <LocalMirrorDialog open={mirrorOpen} onClose={closeMirror} />
      <AutoCuesDialog
        open={autoCuesOpen}
        space={state.space}
        crate={activeCrateId()}
        onClose={closeAutoCues}
        onLocked={(error) => {
          void import("../lib/ui/views").then((views) => {
            views.lockDown(error);
          });
        }}
      />
      <CullDialog
        open={cullOpen}
        space={state.space}
        crate={activeCrateId()}
        onClose={closeCull}
        onLocked={(error) => {
          void import("../lib/ui/views").then((views) => {
            views.lockDown(error);
          });
        }}
      />
      <CrateRelinkDialog
        open={relinkOpen}
        space={state.space}
        crate={activeCrateId()}
        onClose={closeRelink}
        onLocked={(error) => {
          void import("../lib/ui/views").then((views) => {
            views.lockDown(error);
          });
        }}
      />
      <VenueRepeatDialog
        open={venueOpen}
        space={state.space}
        crate={activeCrateId()}
        onClose={closeVenue}
        onLocked={(error) => {
          void import("../lib/ui/views").then((views) => {
            views.lockDown(error);
          });
        }}
      />
    </>
  );
}
