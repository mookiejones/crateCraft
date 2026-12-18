/**
 * Story-size DJ Wrapped cards drawn in the browser.
 *
 * The report is already loaded. Save and copy use the canvas.
 * Nothing is posted.
 */

import { useEffect, useMemo, useState } from "react";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import type { WrappedReport } from "../lib/api-types";
import {
  cardFileName,
  paintCard,
  wrappedCards,
  type WrappedCard,
} from "../lib/history/wrapped-cards";
import { getLocale, onLocaleChange, t } from "../lib/i18n";
import { tips } from "../lib/ui/tooltip-strings";
import { tooltipRef } from "./tooltip-ref";

const BUTTON_SX = { textTransform: "none" as const, minHeight: 44 };

export type WrappedDialogProps = {
  report: WrappedReport;
  onClose: () => void;
};

function useLocaleTick(): string {
  const [locale, setLocale] = useState(getLocale);
  useEffect(() => onLocaleChange(setLocale), []);
  return locale;
}

function pngHref(canvas: HTMLCanvasElement): string | null {
  try {
    const href = canvas.toDataURL("image/png");
    return href.startsWith("data:image/png") ? href : null;
  } catch {
    return null;
  }
}

/**
 * Show the year cards. Backdrop click stays open. Escape closes.
 */
export function WrappedDialog({ report, onClose }: WrappedDialogProps) {
  const locale = useLocaleTick();
  const cards = useMemo(() => wrappedCards(report), [report, locale]);
  const [status, setStatus] = useState("");

  useEffect(() => {
    const nodes = document.querySelectorAll<HTMLCanvasElement>("[data-wrapped='card'] canvas");
    cards.forEach((card, index) => {
      const canvas = nodes.item(index);
      if (canvas) paintCard(canvas, card);
    });
  }, [cards]);

  function canvasOf(event: React.MouseEvent<HTMLButtonElement>): HTMLCanvasElement | null {
    const canvas = event.currentTarget.closest("figure")?.querySelector("canvas");
    return canvas instanceof HTMLCanvasElement ? canvas : null;
  }

  function saveCard(event: React.MouseEvent<HTMLButtonElement>, card: WrappedCard): void {
    const canvas = canvasOf(event);
    const href = canvas ? pngHref(canvas) : null;
    if (!href) {
      setStatus(t("wrapped.saveFailed"));
      return;
    }
    const link = document.createElement("a");
    link.href = href;
    link.download = cardFileName(report.year, card.id);
    link.click();
    setStatus(t("wrapped.saved"));
  }

  async function copyCard(event: React.MouseEvent<HTMLButtonElement>): Promise<void> {
    const canvas = canvasOf(event);
    const clipboard = navigator.clipboard;
    if (!canvas || !clipboard || typeof ClipboardItem === "undefined" || !clipboard.write) {
      setStatus(t("wrapped.copyFailed"));
      return;
    }
    try {
      const blob = await new Promise<Blob | null>((resolve) => {
        canvas.toBlob((value) => {
          resolve(value);
        }, "image/png");
      });
      if (!blob) {
        setStatus(t("wrapped.copyFailed"));
        return;
      }
      await clipboard.write([new ClipboardItem({ "image/png": blob })]);
      setStatus(t("wrapped.copied"));
    } catch {
      setStatus(t("wrapped.copyFailed"));
    }
  }

  return (
    <Dialog
      open
      onClose={(_event, reason) => {
        if (reason === "backdropClick") return;
        onClose();
      }}
      transitionDuration={0}
      fullWidth
      maxWidth="md"
      aria-labelledby="wrapped-title"
    >
      <DialogTitle id="wrapped-title">{t("wrapped.title", { year: String(report.year) })}</DialogTitle>
      <DialogContent>
        <DialogContentText>{t("wrapped.local")}</DialogContentText>
        <p role="status" aria-live="polite">{status}</p>
        {cards.map((card) => (
          <figure key={card.id} data-wrapped="card" style={{ margin: "16px 0" }}>
            <canvas
              width={1080}
              height={1920}
              aria-hidden="true"
              style={{ width: "270px", height: "auto", maxWidth: "100%" }}
            />
            <figcaption className="visually-hidden" style={{ whiteSpace: "pre-line" }}>
              {`${card.heading}\n${card.lines.join("\n")}`}
            </figcaption>
            <div>
              <Button
                type="button"
                sx={BUTTON_SX}
                ref={tooltipRef(tips.wrappedSave)}
                onClick={(event) => {
                  saveCard(event, card);
                }}
              >
                {t("wrapped.save")}
              </Button>
              <Button
                type="button"
                sx={BUTTON_SX}
                ref={tooltipRef(tips.wrappedCopy)}
                onClick={(event) => {
                  void copyCard(event);
                }}
              >
                {t("wrapped.copy")}
              </Button>
            </div>
          </figure>
        ))}
      </DialogContent>
      <DialogActions>
        <Button
          type="button"
          sx={BUTTON_SX}
          ref={tooltipRef(tips.wrappedClose)}
          onClick={onClose}
        >
          {t("wrapped.close")}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
