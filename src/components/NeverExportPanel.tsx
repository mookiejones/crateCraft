/**
 * Settings editor for the global Never export list (#651).
 *
 * Add and remove write only never-export.json beside settings. The
 * library and the DJ's crates stay as they are.
 */

import { useEffect, useState } from "react";
import Button from "@mui/material/Button";
import FormControl from "@mui/material/FormControl";
import InputLabel from "@mui/material/InputLabel";
import MenuItem from "@mui/material/MenuItem";
import Select from "@mui/material/Select";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { failureOf, postJSON } from "../lib/api";
import { t } from "../lib/i18n";
import {
  neverExportLines,
  neverExportRuleLabel,
  type NeverExportReply,
  type NeverExportRule,
} from "../lib/never-export";
import { state } from "../lib/state";
import { setTooltip } from "../lib/ui/tooltip";
import { tips, type TipSpec } from "../lib/ui/tooltip-strings";

function tooltipRef(spec: TipSpec) {
  return (element: HTMLElement | null) => {
    if (element) setTooltip(element, spec);
  };
}

/**
 * Load, add, and remove Never export rules on Settings.
 */
export function NeverExportPanel() {
  const [rules, setRules] = useState<NeverExportRule[]>([]);
  const [staleLines, setStaleLines] = useState<string[]>([]);
  const [kind, setKind] = useState<"crate" | "folder" | "tag">("crate");
  const [crateId, setCrateId] = useState("");
  const [folder, setFolder] = useState("");
  const [field, setField] = useState("genre");
  const [value, setValue] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  function apply(body: NeverExportReply): void {
    setRules(Array.isArray(body.rules) ? body.rules : []);
    setStaleLines(neverExportLines({ stale: body.stale ?? [] }));
  }

  useEffect(() => {
    let cancel = false;
    void fetch(`/api/never-export?space=${encodeURIComponent(state.space)}`)
      .then((response) => response.json() as Promise<NeverExportReply>)
      .then((body) => {
        if (!cancel) apply(body);
      })
      .catch(() => {
        if (!cancel) setStatus(t("neverExport.loadFailed"));
      });
    return () => {
      cancel = true;
    };
  }, []);

  async function addRule(): Promise<void> {
    setBusy(true);
    setStatus("");
    try {
      const crate = state.crates.find((row) => String(row.id) === crateId);
      const body = kind === "crate"
        ? {
          action: "add",
          space: state.space,
          kind,
          crate_id: Number(crateId),
          added: crate?.added ?? null,
          name: crate?.name ?? "",
        }
        : kind === "folder"
          ? { action: "add", space: state.space, kind, path: folder }
          : { action: "add", space: state.space, kind, field, value };
      apply(await postJSON<NeverExportReply>("/api/never-export", body));
      setStatus(t("neverExport.saved"));
      setFolder("");
      setValue("");
    } catch (error: unknown) {
      setStatus(failureOf(error).message);
    } finally {
      setBusy(false);
    }
  }

  async function removeRule(id: string): Promise<void> {
    setBusy(true);
    setStatus("");
    try {
      apply(await postJSON<NeverExportReply>("/api/never-export", {
        action: "remove",
        space: state.space,
        id,
      }));
      setStatus(t("neverExport.removed"));
    } catch (error: unknown) {
      setStatus(failureOf(error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Stack spacing={1} data-never-export="true">
      <Typography id="never-export-title" variant="h6" component="h3">{t("neverExport.title")}</Typography>
      <Typography id="never-export-intro" className="dialog-note" component="p">{t("neverExport.intro")}</Typography>
      {rules.length === 0 ? (
        <Typography id="never-export-empty" component="p">{t("neverExport.empty")}</Typography>
      ) : (
        <Stack id="never-export-list" component="ul" spacing={0.5} sx={{ pl: 2 }}>
          {rules.map((rule) => (
            <Stack key={rule.id} component="li" direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Typography component="span">{neverExportRuleLabel(rule)}</Typography>
              <Button
                id={`never-export-remove-${rule.id}`}
                type="button"
                size="small"
                ref={tooltipRef(tips.neverExportRemove)}
                disabled={busy}
                onClick={() => {
                  void removeRule(rule.id);
                }}
              >
                {t("neverExport.remove")}
              </Button>
            </Stack>
          ))}
        </Stack>
      )}
      {staleLines.map((line) => (
        <Typography key={line} className="dialog-note" component="p">{line}</Typography>
      ))}
      <FormControl size="small" fullWidth>
        <InputLabel htmlFor="never-export-kind" shrink>{t("neverExport.kind")}</InputLabel>
        <Select
          native
          id="never-export-kind"
          label={t("neverExport.kind")}
          inputRef={tooltipRef(tips.neverExportKind)}
          value={kind}
          onChange={(event) => {
            const next = event.target.value;
            if (next === "crate" || next === "folder" || next === "tag") setKind(next);
          }}
        >
          <option value="crate">{t("neverExport.kindCrate")}</option>
          <option value="folder">{t("neverExport.kindFolder")}</option>
          <option value="tag">{t("neverExport.kindTag")}</option>
        </Select>
      </FormControl>
      {kind === "crate" ? (
        <FormControl size="small" fullWidth>
          <InputLabel htmlFor="never-export-crate" shrink>{t("neverExport.crate")}</InputLabel>
          <Select
            native
            id="never-export-crate"
            label={t("neverExport.crate")}
            inputRef={tooltipRef(tips.neverExportCrate)}
            value={crateId}
            onChange={(event) => setCrateId(event.target.value)}
          >
            <option value="">{t("neverExport.pickCrate")}</option>
            {state.crates.map((crate) => (
              <option key={crate.id} value={String(crate.id)}>{crate.name}</option>
            ))}
          </Select>
        </FormControl>
      ) : null}
      {kind === "folder" ? (
        <TextField
          id="never-export-folder"
          size="small"
          fullWidth
          label={t("neverExport.folder")}
          helperText={t("neverExport.folderHelp")}
          value={folder}
          inputRef={tooltipRef(tips.neverExportFolder)}
          onChange={(event) => setFolder(event.target.value)}
        />
      ) : null}
      {kind === "tag" ? (
        <>
          <FormControl size="small" fullWidth>
            <InputLabel htmlFor="never-export-field" shrink>{t("neverExport.field")}</InputLabel>
            <Select
              native
              id="never-export-field"
              label={t("neverExport.field")}
              inputRef={tooltipRef(tips.neverExportField)}
              value={field}
              onChange={(event) => setField(event.target.value)}
            >
              <option value="genre">{t("neverExport.fieldGenre")}</option>
              <option value="grouping">{t("neverExport.fieldGrouping")}</option>
              <option value="comments">{t("neverExport.fieldComments")}</option>
            </Select>
          </FormControl>
          <TextField
            id="never-export-value"
            size="small"
            fullWidth
            label={t("neverExport.value")}
            value={value}
            inputRef={tooltipRef(tips.neverExportValue)}
            onChange={(event) => setValue(event.target.value)}
          />
        </>
      ) : null}
      <Button
        id="never-export-add"
        type="button"
        variant="outlined"
        size="small"
        ref={tooltipRef(tips.neverExportAdd)}
        disabled={busy}
        onClick={() => {
          void addRule();
        }}
      >
        {t("neverExport.add")}
      </Button>
      <Typography id="never-export-status" className="dialog-status" component="p" role="status" aria-live="polite">
        {status}
      </Typography>
    </Stack>
  );
}
