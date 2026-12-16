/**
 * Launch warning when the library looks empty, unreadable, or unplugged.
 *
 * The dialog does not fetch. Restore and Use this folder call the parent
 * only after the second click. Dismiss and Retry write nothing.
 */

import { useEffect, useState } from "react";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import { tooltipRef } from "./tooltip-ref";
import type { LibraryGuardReport } from "../lib/library-guard";
import { t } from "../lib/i18n";
import { tips } from "../lib/ui/tooltip-strings";

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

export type LibraryGuardDialogProps = {
  report: LibraryGuardReport;
  error?: string;
  onRestore: (snapshotId: string) => void;
  onRecreate: () => void;
  onUseFolder: (path: string) => void;
  onRetry: () => void;
  onDismiss: () => void;
};

/**
 * Heading for the three launch states.
 */
function heading(report: LibraryGuardReport): string {
  if (report.status === "offline") {
    return t("libraryGuard.offline", { name: report.live.offline_drive ?? "" });
  }
  if (report.status === "unreadable") return t("libraryGuard.unreadable");
  return t("libraryGuard.title");
}

/**
 * Warn on launch and confirm a restore or a remembered folder.
 */
export function LibraryGuardDialog({
  report,
  error = "",
  onRestore,
  onRecreate,
  onUseFolder,
  onRetry,
  onDismiss,
}: LibraryGuardDialogProps) {
  const [armed, setArmed] = useState<null | "restore" | "recreate" | number>(null);
  const snapshot = report.snapshot;
  const showRestore = report.status === "empty" && snapshot !== null;
  const stubs = report.orphans?.stubs ?? [];
  const showRecreate = stubs.length > 0;

  useEffect(() => {
    setArmed(null);
  }, [report]);

  return (
    <Dialog
      open
      onClose={(_event, reason) => {
        if (reason === "backdropClick") return;
        onDismiss();
      }}
      aria-labelledby="library-guard-title"
      fullWidth
      maxWidth="sm"
    >
      <DialogTitle id="library-guard-title">{heading(report)}</DialogTitle>
      <DialogContent>
        {showRestore && snapshot ? (
          <DialogContentText>{t("libraryGuard.snapshot", { label: snapshot.label })}</DialogContentText>
        ) : null}
        {armed !== null ? <DialogContentText>{t("libraryGuard.preview")}</DialogContentText> : null}
        {error ? (
          <DialogContentText id="library-guard-error" role="alert">
            {error}
          </DialogContentText>
        ) : null}
        {showRecreate ? (
          <ul id="library-guard-orphans" aria-label={t("libraryGuard.orphans")}>
            {(report.orphans?.orphans ?? []).map((row) => (
              <li key={row.path}>{t("libraryGuard.orphanRow", { name: row.name })}</li>
            ))}
          </ul>
        ) : null}
        {report.status === "empty" ? (
          report.hits.length ? (
            <ul aria-label={t("libraryGuard.hits")}>
              {report.hits.map((hit, index) => (
                <li key={hit.path}>
                  <span>{hit.path}</span>
                  {hit.different_library ? (
                    <span>{t("libraryGuard.different")}</span>
                  ) : (
                    <>
                      <Button
                        id={`library-guard-use-${index}`}
                        type="button"
                        sx={BUTTON_SX}
                        aria-label={t("libraryGuard.useFolder")}
                        ref={tooltipRef(tips.libraryGuardUseFolder)}
                        onClick={() => setArmed(index)}
                      >
                        {t("libraryGuard.useFolder")}
                      </Button>
                      {armed === index ? (
                        <Button
                          id={`library-guard-confirm-${index}`}
                          type="button"
                          variant="contained"
                          sx={BUTTON_SX}
                          aria-label={t("libraryGuard.confirmFolder")}
                          ref={tooltipRef(tips.libraryGuardConfirmFolder)}
                          onClick={() => onUseFolder(hit.path)}
                        >
                          {t("libraryGuard.confirmFolder")}
                        </Button>
                      ) : null}
                    </>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <DialogContentText>{t("libraryGuard.noneFound")}</DialogContentText>
          )
        ) : null}
      </DialogContent>
      <DialogActions>
        {showRecreate ? (
          armed === "recreate" ? (
            <Button
              id="library-guard-confirm-recreate"
              type="button"
              variant="contained"
              sx={BUTTON_SX}
              aria-label={t("libraryGuard.confirmRecreate")}
              ref={tooltipRef(tips.libraryGuardConfirmRecreate)}
              onClick={onRecreate}
            >
              {t("libraryGuard.confirmRecreate")}
            </Button>
          ) : (
            <Button
              id="library-guard-recreate"
              type="button"
              sx={BUTTON_SX}
              aria-label={t("libraryGuard.recreate")}
              ref={tooltipRef(tips.libraryGuardRecreate)}
              onClick={() => setArmed("recreate")}
            >
              {t("libraryGuard.recreate")}
            </Button>
          )
        ) : null}
        {showRestore && snapshot ? (
          armed === "restore" ? (
            <Button
              id="library-guard-confirm-restore"
              type="button"
              variant="contained"
              sx={BUTTON_SX}
              aria-label={t("libraryGuard.confirmRestore")}
              ref={tooltipRef(tips.libraryGuardConfirmRestore)}
              onClick={() => onRestore(snapshot.id)}
            >
              {t("libraryGuard.confirmRestore")}
            </Button>
          ) : (
            <Button
              id="library-guard-restore"
              type="button"
              sx={BUTTON_SX}
              aria-label={t("libraryGuard.restore")}
              ref={tooltipRef(tips.libraryGuardRestore)}
              onClick={() => setArmed("restore")}
            >
              {t("libraryGuard.restore")}
            </Button>
          )
        ) : null}
        <Button
          id="library-guard-retry"
          type="button"
          sx={BUTTON_SX}
          aria-label={t("libraryGuard.retry")}
          ref={tooltipRef(tips.libraryGuardRetry)}
          onClick={onRetry}
        >
          {t("libraryGuard.retry")}
        </Button>
        <Button
          id="library-guard-dismiss"
          type="button"
          sx={BUTTON_SX}
          aria-label={t("libraryGuard.dismiss")}
          ref={tooltipRef(tips.libraryGuardDismiss)}
          onClick={onDismiss}
        >
          {t("libraryGuard.dismiss")}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
