/**
 * Files view painted by React: roots, folder list, and file actions.
 *
 * Check drive on a removable Serato root is in this tree. The review
 * dialog is FilesDialog. Folder load stays in files.ts.
 */

import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode, type UIEvent } from "react";
import { flushSync } from "react-dom";
import Box from "@mui/material/Box";
import Breadcrumbs from "@mui/material/Breadcrumbs";
import Button from "@mui/material/Button";
import TextField from "@mui/material/TextField";
import Toolbar from "@mui/material/Toolbar";
import Typography from "@mui/material/Typography";
import { failureOf } from "../lib/api";
import type { FileEntry } from "../lib/api-types";
import { bridge } from "../lib/bridge";
import { setNotice } from "../lib/ui/notice-store";
import {
  folderIsLeftAlone,
  loadSampleStatus,
  setFolderLeftAlone,
} from "../lib/sample-run";
import { UnfinishedWrites } from "../components/UnfinishedWrites";
import { useFiles } from "../containers/FilesContext";
import { t } from "../lib/i18n";
import { openPortableCheck } from "../lib/gig/portable";
import { setTooltip } from "../lib/ui/tooltip";
import {
  fileShortcut,
  missingDrive,
  openCrumb,
  openFile,
  portableCheck,
  selectFile,
  tips,
  type TipSpec,
} from "../lib/ui/tooltip-strings";

function tooltipRef(spec: TipSpec) {
  return (element: HTMLElement | null) => {
    if (element) setTooltip(element, spec);
  };
}

function FileIcon({ kind }: { kind: "folder" | "drive" }) {
  const d = kind === "drive"
    ? "M5 8.5h14v8H5z M8 14.5h.01 M12 14.5h4"
    : "M4 8.5h6l2 2h8v7.5H4z";
  return (
    <svg
      viewBox="0 0 24 24"
      width="20"
      height="20"
      aria-hidden="true"
      className={`files-icon ${kind === "drive" ? "files-icon-drive" : "files-icon-folder"}`}
    >
      <path fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" d={d} />
    </svg>
  );
}

function FilesToolbar() {
  const files = useFiles();
  const crumbs = files.breadcrumb.length
    ? files.breadcrumb
    : files.atRoots || !files.path
      ? [{ name: t("files.roots"), path: "" }]
      : [{ name: files.path, path: files.path }];
  return (
    <Toolbar
      className="browser-bar"
      disableGutters
      variant="dense"
      aria-label={t("files.toolbar")}
      sx={{ minHeight: 0, flexWrap: "wrap", gap: 1 }}
    >
      <Button
        id="files-up"
        type="button"
        ref={tooltipRef(tips.filesUp)}
        disabled={!files.parent || files.loading}
        onClick={() => files.goUp()}
      >
        {t("common.up")}
      </Button>
      <Breadcrumbs
        id="files-path"
        className="files-path"
        aria-label={t("files.path")}
        separator="/"
        sx={{
          flex: "1 1 8rem",
          minWidth: 0,
          "& .MuiBreadcrumbs-ol": { flexWrap: "nowrap" },
        }}
      >
        {crumbs.map((crumb, index) => {
          const last = index === crumbs.length - 1;
          if (!last && crumb.path) {
            return (
              <Button
                key={`${crumb.path}:${crumb.name}:${index}`}
                type="button"
                ref={tooltipRef(openCrumb(crumb.name))}
                className="files-crumb"
                onClick={() => files.openCrumb(crumb.path)}
              >
                {crumb.name}
              </Button>
            );
          }
          return (
            <Typography
              key={`${crumb.path}:${crumb.name}:${index}`}
              className="files-crumb"
              component="span"
              aria-current="page"
            >
              {crumb.name}
            </Typography>
          );
        })}
      </Breadcrumbs>
      <TextField
        id="files-search"
        className="search files-search"
        size="small"
        type="search"
        placeholder={t("files.searchPlaceholder")}
        autoComplete="off"
        defaultValue={files.query}
        inputRef={tooltipRef(tips.filesSearch)}
        aria-label={t("files.searchLabel")}
        slotProps={{ htmlInput: { spellCheck: false } }}
        onInput={(event) => files.onSearchInput((event.target as HTMLInputElement).value)}
      />
      <Button id="files-refresh" type="button" ref={tooltipRef(tips.filesRefresh)} onClick={() => files.refresh()}>
        {t("common.refresh")}
      </Button>
      <Button
        id="files-elsewhere"
        className="files-elsewhere"
        type="button"
        ref={tooltipRef(files.elsewhere ? tips.filesMusicFolders : tips.filesElsewhere)}
        onClick={() => files.toggleElsewhere()}
      >
        {files.elsewhere ? t("files.roots") : t("files.browseElsewhere")}
      </Button>
    </Toolbar>
  );
}

function folderPathAbsolute(path: string): boolean {
  return path.startsWith("/") || /^[A-Za-z]:[\\/]/.test(path);
}

function FilesActions() {
  const files = useFiles();
  const selected = files.selectedEntries;
  const locked = files.locked;
  const [leftFolder, setLeftFolder] = useState<boolean | null>(null);
  const [leavingFolder, setLeavingFolder] = useState(false);
  useEffect(() => {
    setLeftFolder(null);
  }, [files.path]);

  async function toggleLeaveFolder(): Promise<void> {
    if (leavingFolder || !files.path || !folderPathAbsolute(files.path)) return;
    setLeavingFolder(true);
    try {
      const status = await loadSampleStatus();
      const on = folderIsLeftAlone(status, files.path);
      const next = await setFolderLeftAlone(files.path, !on);
      const now = folderIsLeftAlone(next, files.path);
      setLeftFolder(now);
      setNotice(t(now ? "files.leftFolderOn" : "files.leftFolderOff"));
    } catch (error) {
      setNotice(failureOf(error).message, "error");
    } finally {
      setLeavingFolder(false);
    }
  }

  return (
    <Box className="files-actions" aria-label={t("files.actionsLabel")}>
      <Button
        id="files-rename"
        type="button"
        ref={tooltipRef(tips.filesRename)}
        disabled={locked || selected.length !== 1}
        onClick={(event) => files.startRename(event.currentTarget)}
      >
        {t("crates.rename")}
      </Button>
      <Button
        id="files-rename-from-tags"
        type="button"
        ref={tooltipRef(tips.filesRenameFromTags)}
        aria-haspopup="dialog"
        disabled={locked || !selected.length}
        onClick={(event) => files.startRenameFromTags(event.currentTarget)}
      >
        {t("files.renameFromTags")}
      </Button>
      <Button
        id="files-leave-folder"
        type="button"
        ref={tooltipRef(tips.filesLeaveFolder)}
        aria-pressed={leftFolder === true}
        disabled={locked || !files.path || !folderPathAbsolute(files.path) || leavingFolder}
        onClick={() => {
          void toggleLeaveFolder();
        }}
      >
        {t("files.leaveFolder")}
      </Button>
      <Button
        id="files-move"
        type="button"
        ref={tooltipRef(tips.filesMove)}
        disabled={locked || !selected.length || Boolean(files.pick)}
        onClick={() => files.startMove()}
      >
        {t("files.moveToFolder")}
      </Button>
      <Button
        id="files-move-folder"
        type="button"
        ref={tooltipRef(tips.filesMoveFolder)}
        disabled={locked || !files.path || Boolean(files.pick)}
        onClick={() => files.startMoveFolder()}
      >
        {t("files.moveFolder")}
      </Button>
      <Button
        id="files-replace"
        type="button"
        ref={tooltipRef(tips.filesReplace)}
        disabled={locked || selected.length !== 1}
        onClick={(event) => files.startReplace(event.currentTarget)}
      >
        {t("files.replaceFile")}
      </Button>
      <Button
        id="files-delete"
        type="button"
        ref={tooltipRef(tips.filesDelete)}
        disabled={locked || !selected.length}
        onClick={(event) => files.startDelete(event.currentTarget)}
      >
        {t("common.delete")}
      </Button>
      <Button
        id="files-move-here"
        type="button"
        ref={tooltipRef(tips.filesMoveHere)}
        hidden={!files.pick}
        disabled={locked}
        sx={!files.pick ? { display: "none" } : undefined}
        onClick={(event) => files.confirmMoveHere(event.currentTarget)}
      >
        {t("files.moveHere")}
      </Button>
      <Button
        id="files-pick-cancel"
        type="button"
        ref={tooltipRef(tips.filesPickCancel)}
        hidden={!files.pick}
        sx={!files.pick ? { display: "none" } : undefined}
        onClick={() => files.cancelPick()}
      >
        {t("common.cancel")}
      </Button>
    </Box>
  );
}

function FileRow({ entry, index }: { entry: FileEntry; index: number }) {
  const files = useFiles();
  const active = index === files.active;
  const openKind = entry.kind === "dir" || entry.kind === "folder" || entry.kind === "drive";
  const className = [
    "files-row",
    entry.detail && (entry.kind === "folder" || entry.kind === "drive") ? "is-root" : "",
    entry.missing ? "is-missing" : "",
    active ? "is-active" : "",
  ].filter(Boolean).join(" ");

  if (openKind) {
    return (
      <div className={className} role="listitem">
        <button
          type="button"
          ref={tooltipRef(entry.missing ? missingDrive(entry.name) : openFile(entry.name))}
          className="files-open"
          data-files-index={String(index)}
          id={`files-item-${index}`}
          tabIndex={active ? 0 : -1}
          aria-disabled={entry.missing ? "true" : undefined}
          aria-label={entry.missing ? t("files.driveMissingLabel", { name: entry.name }) : t("files.open", { name: entry.name })}
          onClick={() => {
            if (entry.missing) files.markActive(index);
            else files.openRow(entry, index);
          }}
        >
          {entry.kind === "drive" || entry.kind === "folder"
            ? <FileIcon kind={entry.kind === "drive" ? "drive" : "folder"} />
            : null}
          {entry.detail && (entry.kind === "folder" || entry.kind === "drive")
            ? (
              <span className="files-root-copy">
                <span className="files-root-label">{entry.name}</span>
                <span className="files-root-detail">{entry.detail}</span>
              </span>
            )
            : (
              <>
                <span>{entry.name}</span>
                {entry.detail ? <span className="files-match-detail">{entry.detail}</span> : null}
              </>
            )}
          {entry.missing ? <span className="files-badge">{t("files.driveMissing")}</span> : null}
        </button>
        {entry.removable && entry.serato
          ? (
            <button
              type="button"
              ref={tooltipRef(portableCheck(entry.name))}
              className="files-portable"
              data-portable-name={entry.name}
              aria-label={t("portable.checkLabel", { name: entry.name })}
              onClick={(event) => {
                event.stopPropagation();
                void openPortableCheck(entry.path, event.currentTarget);
              }}
            >
              {t("portable.check")}
            </button>
          )
          : null}
      </div>
    );
  }

  if (entry.kind !== "file") {
    return (
      <div className={className} role="listitem">
        <button
          type="button"
          ref={tooltipRef(fileShortcut(entry.name))}
          className="files-kind"
          data-files-index={String(index)}
          id={`files-item-${index}`}
          tabIndex={active ? 0 : -1}
          aria-label={t("files.shortcut", { name: entry.name })}
        >
          {t("files.shortcut", { name: entry.name })}
        </button>
      </div>
    );
  }

  return (
    <div className={className} role="listitem">
      <label className="files-file">
        <input
          ref={tooltipRef(selectFile(entry.name, entry.path))}
          type="checkbox"
          data-files-index={String(index)}
          id={`files-item-${index}`}
          tabIndex={active ? 0 : -1}
          checked={files.selected.has(entry.path)}
          aria-label={entry.name}
          onChange={(event) => files.toggleFile(entry, index, event.currentTarget.checked)}
        />
        <span className="files-name">{entry.name}</span>
        {entry.detail ? <span className="files-match-detail">{entry.detail}</span> : null}
        {entry.in_library ? <span className="files-badge">{t("files.inLibrary")}</span> : null}
      </label>
    </div>
  );
}

const FILE_OVERSCAN = 8;

function visibleWindow(rowCount: number, scrollTop: number, viewHeight: number, rowHeight: number): { start: number; end: number } {
  const view = viewHeight || 600;
  const maxScroll = Math.max(0, rowCount * rowHeight - view);
  const top = Math.min(Math.max(0, scrollTop), maxScroll);
  const start = Math.max(0, Math.floor(top / rowHeight) - FILE_OVERSCAN);
  const end = Math.min(rowCount, Math.ceil((top + view) / rowHeight) + FILE_OVERSCAN);
  return { start, end };
}

function FilesList() {
  const files = useFiles();
  const listRef = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewHeight, setViewHeight] = useState(600);

  useLayoutEffect(() => {
    const list = listRef.current;
    if (!list) return;
    setViewHeight(list.clientHeight || 600);
    setScrollTop(list.scrollTop);
    const onNativeScroll = () => {
      flushSync(() => {
        setScrollTop(list.scrollTop);
        setViewHeight(list.clientHeight || 600);
      });
    };
    list.addEventListener("scroll", onNativeScroll);
    return () => list.removeEventListener("scroll", onNativeScroll);
  }, [files.rows, files.loading, files.error, files.atRoots, files.searching, files.active]);

  const rows = files.rows;
  const { start, end } = visibleWindow(rows.length, scrollTop, viewHeight, files.rowHeight);
  const rowHeight = files.rowHeight;
  const notes: string[] = [];
  if (files.loading) notes.push(files.atRoots ? t("files.readingRootsNote") : t("files.readingFolderNote"));
  if (files.error) notes.push(files.error);
  if (files.message) notes.push(files.message);
  if (files.truncated) notes.push(files.searching ? t("files.searchTruncated") : t("files.truncated"));

  const ariaLabel = files.searching ? t("files.searchResults") : files.atRoots ? t("files.roots") : t("files.contents");
  const emptyLoading = files.loading && !rows.length;
  const emptyError = Boolean(files.error) && !rows.length;
  const emptyRoots = files.atRoots && !files.roots.length;
  const emptyFolder = !rows.length;

  let body: ReactNode;
  let tabIndex = 0;
  if (emptyLoading) {
    const reading = files.searching
      ? t("files.searching")
      : files.atRoots
        ? t("files.readingRootsNote")
        : t("files.readingFolderNote");
    body = <p className="files-empty">{reading}</p>;
  } else if (emptyError) {
    body = <p className="files-empty">{files.error}</p>;
  } else if (emptyRoots) {
    tabIndex = -1;
    body = (
      <div className="files-empty-state">
        <h2>{t("files.noRoots")}</h2>
        <p>{t("files.noRootsBody")}</p>
        <Button
          id="files-run-setup"
          type="button"
          ref={tooltipRef(tips.runSetup)}
          className="files-primary"
          variant="contained"
          onClick={() => bridge.openSetup()}
        >
          {t("files.runSetup")}
        </Button>
      </div>
    );
  } else if (emptyFolder) {
    const empty = files.searching ? t("files.noMatches", { query: files.query }) : t("files.empty");
    body = <p className="files-empty">{empty}</p>;
  } else {
    tabIndex = -1;
    const windowRows = [];
    for (let index = start; index < end; index += 1) {
      const entry = rows[index];
      if (entry) windowRows.push(<FileRow key={`${entry.path}:${index}`} entry={entry} index={index} />);
    }
    body = (
      <div className="files-spacer" style={{ height: `${rows.length * rowHeight}px` }}>
        <div className="files-window" style={{ transform: `translateY(${start * rowHeight}px)` }}>
          {windowRows}
        </div>
      </div>
    );
  }

  function onScroll(event: UIEvent<HTMLDivElement>): void {
    const node = event.currentTarget;
    flushSync(() => {
      setScrollTop(node.scrollTop);
      setViewHeight(node.clientHeight || 600);
    });
  }

  function onKey(event: KeyboardEvent<HTMLDivElement>): void {
    files.onListKey(event.nativeEvent);
  }

  return (
    <>
      <p id="files-pick" className="files-pick" hidden={!files.pick}>
        {t("files.chooseDestination")}
      </p>
      <p id="files-status" className="notice" role="status" aria-live="polite">{notes.join(" ")}</p>
      <div
        id="files-list"
        ref={listRef}
        className="files-list"
        role="group"
        aria-label={ariaLabel}
        aria-busy={files.loading}
        aria-activedescendant={
          !emptyLoading && !emptyError && !emptyRoots && !emptyFolder && files.active >= start && files.active < end
            ? `files-item-${files.active}`
            : undefined
        }
        tabIndex={tabIndex}
        onScroll={onScroll}
        onKeyDown={onKey}
      >
        {body}
      </div>
    </>
  );
}

/**
 * Files panel: toolbar, virtual list, and write actions.
 */
export function FilesPanel() {
  return (
    <>
      <UnfinishedWrites />
      <FilesToolbar />
      <FilesList />
      <FilesActions />
    </>
  );
}
