/**
 * Rename, move, replace, and trash review dialog painted by React.
 *
 * Confirm posts only after a preview that can be saved. The crate
 * Rename from tags control opens this same dialog. Host stays
 * `#files-dialog`; the modal is MUI Dialog.
 */

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import TextField from "@mui/material/TextField";
import { useFiles } from "../containers/FilesContext";
import { stemsLines } from "../lib/files/stems-view";
import { t } from "../lib/i18n";
import { sampleSentence } from "../lib/sample-run";
import { setTooltip } from "../lib/ui/tooltip";
import { tips, type TipSpec } from "../lib/ui/tooltip-strings";

function tooltipRef(spec: TipSpec) {
  return (element: HTMLElement | null) => {
    if (element) setTooltip(element, spec);
  };
}

/**
 * Review dialog for one file action.
 */
export function FilesDialog() {
  const files = useFiles();
  const action = files.dialogAction;
  const preview = files.dialogPreview;
  const receipt = preview?.sample === true;
  const sampleRequired = Boolean(preview?.sample_required) && !receipt;
  const ready = Boolean(preview?.ok && files.writable && preview.needs_confirm) && !receipt;
  const reviewHidden = action === "delete"
    || action === "move"
    || action === "move_folder"
    || action === "rename_from_tags";
  const status = !files.writable
    ? (document.getElementById("status")?.textContent ?? files.dialogStatus)
    : files.dialogStatus;
  const confirmLabel = action === "delete"
    ? t("files.moveToTrash")
    : sampleRequired
      ? t("files.sampleRun")
      : t("common.confirm");
  const confirmTip = action === "delete"
    ? tips.filesMoveTrash
    : sampleRequired
      ? tips.filesSampleRun
      : tips.filesConfirm;
  const summary = sampleSentence(preview?.summary);

  return (
    <Dialog
      open={files.dialogOpen}
      onClose={(_event, reason) => {
        if (reason === "backdropClick") return;
        files.closeDialog();
      }}
      aria-labelledby="files-dialog-title"
      disableAutoFocus
      disableScrollLock
      keepMounted
      fullWidth
      maxWidth="sm"
      sx={{ "& .MuiDialog-paper": { maxWidth: "42rem" } }}
    >
      <DialogTitle id="files-dialog-title" component="h2">
        {receipt ? t("files.sampleTitle") : t("files.reviewTitle")}
      </DialogTitle>
      <DialogContent>
        <DialogContentText id="files-summary" component="p">
          {summary}
        </DialogContentText>
        <DialogContentText className="dialog-note" component="p">
          {receipt ? t("files.sampleCancelNote") : t("files.nothingUntilConfirm")}
        </DialogContentText>
        <Box
          id="files-name-label"
          className="files-field"
          hidden={action !== "rename"}
          sx={action !== "rename" ? { display: "none" } : undefined}
        >
          <TextField
            id="files-name"
            label={t("files.newName")}
            fullWidth
            autoComplete="off"
            value={files.dialogName}
            inputRef={tooltipRef(tips.filesName)}
            onInput={(event) => files.setDialogName((event.target as HTMLInputElement).value)}
          />
        </Box>
        <Box
          id="files-replace-label"
          className="files-field"
          hidden={action !== "replace"}
          sx={action !== "replace" ? { display: "none" } : undefined}
        >
          <TextField
            id="files-replacement"
            label={t("files.newFile")}
            fullWidth
            autoComplete="off"
            value={files.dialogReplacement}
            inputRef={tooltipRef(tips.filesReplacement)}
            slotProps={{ htmlInput: { spellCheck: false } }}
            onInput={(event) => files.setDialogReplacement((event.target as HTMLInputElement).value)}
          />
        </Box>
        <ul id="files-changes">
          {(preview?.changes || []).map((change, index) => {
            const crates = Array.isArray(change.crates) && change.crates.length
              ? ` ${t("files.changeCrates", { crates: change.crates.join(", ") })}`
              : "";
            const effect = change.effect === "trash" ? t("files.trash") : change.to;
            return (
              <li key={`change-${index}`}>{`${change.from} → ${effect}${crates}`}</li>
            );
          })}
          {(preview?.skipped || []).map((skip, index) => (
            <li key={`skip-${index}`}>{skip}</li>
          ))}
          {(preview?.left_alone || []).map((row, index) => {
            const name = row.file || row.from || "";
            const reason = sampleSentence(row.reason);
            return (
              <li key={`left-${index}`}>{name ? `${name}: ${reason}` : reason}</li>
            );
          })}
          {(preview?.remaining_count ?? 0) > 0
            ? <li key="remaining">{t("files.sampleRemaining", { count: Number(preview?.remaining_count) })}</li>
            : null}
          {preview?.more
            ? <li key="more">{t("files.andMore", { count: Number(preview.more) })}</li>
            : null}
        </ul>
        {stemsLines(preview?.stems, preview?.changes?.some((change) => change.effect === "trash") ?? false).map((line, index) => (
          <p key={`stems-${index}`} className="dialog-note files-stems">{line}</p>
        ))}
        <p id="files-warning" className="dialog-note">{preview?.warning || ""}</p>
        <p id="files-dialog-status" className="dialog-status" role="status" aria-live="polite">{status}</p>
      </DialogContent>
      <DialogActions className="dialog-actions">
        <Button
          id="files-cancel"
          type="button"
          ref={tooltipRef(tips.filesCancel)}
          onClick={() => files.closeDialog()}
        >
          {t("common.cancel")}
        </Button>
        <Button
          id="files-review"
          type="button"
          ref={tooltipRef(tips.filesReview)}
          hidden={reviewHidden}
          sx={reviewHidden ? { display: "none" } : undefined}
          onClick={() => {
            void files.review();
          }}
        >
          {t("files.review")}
        </Button>
        <Button
          id="files-confirm"
          type="button"
          ref={tooltipRef(confirmTip)}
          hidden={receipt}
          sx={receipt ? { display: "none" } : undefined}
          className={action === "delete" ? "danger" : undefined}
          color={action === "delete" ? "error" : "primary"}
          variant="contained"
          disabled={!ready}
          onClick={() => {
            void files.confirm();
          }}
        >
          {confirmLabel}
        </Button>
        <Button
          id="files-sample-accept"
          type="button"
          ref={tooltipRef(tips.filesSampleAccept)}
          hidden={!receipt}
          sx={!receipt ? { display: "none" } : undefined}
          variant="contained"
          disabled={!receipt || !files.writable || !preview?.sample_id}
          onClick={() => {
            void files.acceptSample();
          }}
        >
          {t("files.sampleAccept")}
        </Button>
        <Button
          id="files-sample-restore"
          type="button"
          ref={tooltipRef(tips.filesSampleRestore)}
          hidden={!receipt}
          sx={!receipt ? { display: "none" } : undefined}
          disabled={!receipt || !preview?.sample_id}
          onClick={() => {
            void files.restoreSample();
          }}
        >
          {t("files.sampleRestore")}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
