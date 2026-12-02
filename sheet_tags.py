#!/usr/bin/env python3
"""Export and import track tags through a CSV or XLSX sheet (#515).

The sheet is keyed by a relative path and a track id. Import is a per-cell
diff. A cell that is not accepted is not written. A row whose file changed
since the export is skipped. Writes go through ``library.save_track`` after
a content snapshot, with Serato closed. Audio files and GEOB frames are
not touched.
"""

from __future__ import annotations

import csv
import io
import os
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

import gig_check
import library
import related
import snapshots
import volumes

COLUMNS = (
    "path",
    "track_id",
    "artist",
    "title",
    "album",
    "mix",
    "year",
    "genre",
    "label",
    "key",
    "camelot",
    "bpm",
    "comment",
    "grouping",
    "file_size",
    "file_mtime",
)

# Sheet column → asset column. Camelot is derived and writes ``key``.
_ASSET = {
    "artist": "artist",
    "title": "name",
    "album": "album",
    "mix": "remixer",
    "year": "year",
    "genre": "genre",
    "label": "label",
    "key": "key",
    "comment": "comments",
    "grouping": "grouping",
    "bpm": "bpm",
}

WRITABLE = frozenset(_ASSET) | {"camelot"}
_FORMULA = "=+-@\t\r"
_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"

_SELECT = """
    SELECT a.id, a.name, a.artist, a.album, a.genre, a.year, a.remixer,
           a.label, a.grouping, a.comments, a.key, a.bpm, a.portable_id
    FROM asset a
    JOIN space_asset sa ON sa.asset_id = a.id
    JOIN space s ON s.id = sa.space_id
"""


def escape_cell(value: object) -> str:
    """Prefix a formula-like cell so a spreadsheet does not run it.

    Args:
        value: Cell value. None is an empty cell.

    Returns:
        Text safe to put in a CSV or XLSX cell. A leading ``=``, ``+``,
        ``-``, ``@``, tab, or carriage return gains one apostrophe.
    """
    if value is None:
        return ""
    text = str(value)
    # An empty string is a substring of every string, so test the first
    # character only when the cell has one.
    if text and text[0] in _FORMULA:
        return "'" + text
    return text


def unescape_cell(value: object) -> str:
    """Undo one formula apostrophe added by :func:`escape_cell`.

    Args:
        value: Cell text from a sheet.

    Returns:
        The stored tag. One leading apostrophe is removed only when the
        next character is formula-like.
    """
    text = "" if value is None else str(value)
    if len(text) >= 2 and text[0] == "'" and text[1] in _FORMULA:
        return text[1:]
    return text


def relative_path(portable_id: str) -> str:
    """Return a sheet path with no drive and no leading slash.

    Args:
        portable_id: Path stored on the asset.

    Returns:
        A relative path using forward slashes. An absolute path is made
        relative to its volume root. A path that is already relative is
        returned with slashes normalized. A macOS or Linux volume prefix
        is removed even when this computer is Windows. ``volume_of`` skips
        those prefixes there.
    """
    text = portable_id.replace("\\", "/")
    if not text:
        return ""
    if not _absolute(text):
        return text[2:] if text.startswith("./") else text
    volume = volumes.volume_of(portable_id)
    if volume is None:
        volume = volumes.posix_volume(text)
    if volume is not None and volume.kind == "letter":
        name = volume.name
        if text.upper().startswith(name.upper()):
            return text[len(name):].lstrip("/")
    if volume is not None:
        root = volume.root.replace("\\", "/").rstrip("/")
        if text.startswith(root):
            return text[len(root):].lstrip("/")
    if len(text) >= 2 and text[1] == ":":
        return text[2:].lstrip("/")
    return text.lstrip("/")


def export_rows(space: str = library.LIBRARY_SPACE, crate_id: int | None = None) -> list[dict[str, str]]:
    """Read one space, or one crate, into sheet rows.

    Args:
        space: Space name.
        crate_id: Crate to limit to. None exports the whole space.

    Returns:
        One dict per track. Keys are :data:`COLUMNS`. ``path`` is relative.
        ``camelot`` is derived from ``key``. Size and mtime are empty when
        the file is not on disk.

    Raises:
        library.LibraryError: The space or crate is not in this library.
    """
    _check_space(space)
    with closing(gig_check.open_read_only(Path(library.MASTER))) as conn:
        _require_crate(conn, space, crate_id)
        rows = conn.execute(_query(crate_id), _args(space, crate_id)).fetchall()
    return [_row(row) for row in rows]


def csv_bytes(space: str = library.LIBRARY_SPACE, crate_id: int | None = None) -> bytes:
    """Build a UTF-8 CSV with a BOM.

    Args:
        space: Space name.
        crate_id: Crate to limit to, or None.

    Returns:
        CSV bytes a spreadsheet can open.
    """
    return csv_text(export_rows(space, crate_id)).encode("utf-8-sig")


def csv_text(rows: list[dict[str, str]]) -> str:
    """Serialize rows to CSV text without a BOM.

    Args:
        rows: Rows from :func:`export_rows`.

    Returns:
        CSV text. Formula-like cells are escaped.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow([escape_cell(row.get(column, "")) for column in COLUMNS])
    return buffer.getvalue()


def xlsx_bytes(space: str = library.LIBRARY_SPACE, crate_id: int | None = None) -> bytes:
    """Build an XLSX workbook with the stdlib only.

    Args:
        space: Space name.
        crate_id: Crate to limit to, or None.

    Returns:
        XLSX bytes. Every cell is an inline string.
    """
    return _xlsx(export_rows(space, crate_id))


def action(payload: dict[str, object]) -> dict[str, object]:
    """Preview or apply an uploaded sheet.

    Args:
        payload: ``action`` is ``preview`` or ``apply``. ``body`` is CSV
            text, or ``xlsx_base64`` is the workbook. ``accept`` is the
            cells to write. ``space`` selects the library.

    Returns:
        The preview diff, or the apply result.

    Raises:
        library.LibraryError: The action, the sheet, or a cell is not valid.
    """
    act = payload.get("action")
    if act == "preview":
        return preview(payload)
    if act == "apply":
        return apply(payload)
    raise library.LibraryError("That request is not valid.", 400)


def preview(payload: dict[str, object]) -> dict[str, object]:
    """Diff an uploaded sheet against the library. Writes nothing.

    Args:
        payload: See :func:`action`.

    Returns:
        ``changes`` (one dict per cell that differs) and ``stale`` track
        ids. A stale change is listed and marked ``stale`` true.
    """
    space = _space_of(payload)
    parsed = _parse_payload(payload)
    current = {row["track_id"]: row for row in export_rows(space, _crate_of(payload))}
    changes: list[dict[str, object]] = []
    stale: list[int] = []
    for sheet in parsed:
        track_id = sheet["track_id"]
        live = current.get(track_id)
        if live is None:
            continue
        skipped = _stale(sheet, live)
        if skipped and int(track_id) not in stale:
            stale.append(int(track_id))
        for column in WRITABLE:
            before = live.get(column, "")
            after = sheet.get(column, "")
            if before == after:
                continue
            changes.append({
                "track_id": int(track_id),
                "column": column,
                "before": before,
                "after": after,
                "stale": skipped,
            })
    return {"changes": changes, "stale": stale, "written": False}


def apply(payload: dict[str, object]) -> dict[str, object]:
    """Write accepted cells. Stale rows and other cells stay as they are.

    Args:
        payload: See :func:`action`. ``accept`` lists ``track_id`` and
            ``column``.

    Returns:
        ``written``, ``stale``, ``changes``, and ``snapshot_id``. An empty
        accept list, or a list that is entirely stale, does not write and
        has ``snapshot_id`` None.

    Raises:
        library.LibraryError: The sheet is not valid, or the snapshot
            cannot be taken. A failed snapshot writes nothing.
        snapshots.SeratoOpen: Serato still has the library open.
    """
    space = _space_of(payload)
    accepted = _accept_list(payload.get("accept"))
    if not accepted:
        return {"written": 0, "stale": [], "changes": [], "snapshot_id": None}
    plan = preview(payload)
    wanted = {(item[0], item[1]) for item in accepted}
    stale_ids = {int(item) for item in plan["stale"] if isinstance(item, int)}
    chosen = [
        change for change in plan["changes"]
        if isinstance(change, dict)
        and (int(change["track_id"]), str(change["column"])) in wanted
        and change.get("stale") is not True
    ]
    if not chosen:
        return {
            "written": 0,
            "stale": sorted(stale_ids),
            "changes": [],
            "snapshot_id": None,
        }
    snapshot_id = _snapshot()
    by_track: dict[int, dict[str, object]] = {}
    for change in chosen:
        track_id = int(change["track_id"])
        column = str(change["column"])
        by_track.setdefault(track_id, {})
        _put(by_track[track_id], column, str(change["after"]), chosen, track_id)
    written = 0
    saved: list[dict[str, object]] = []
    for track_id, fields in by_track.items():
        if not fields:
            continue
        overwrite = [name for name in ("bpm", "key") if name in fields]
        library.save_track(track_id, fields, space=space, overwrite=overwrite)
        written += 1
        saved.extend(
            change for change in chosen
            if int(change["track_id"]) == track_id
        )
    return {
        "written": written,
        "stale": sorted(stale_ids),
        "changes": saved,
        "snapshot_id": snapshot_id,
    }


def _snapshot() -> str:
    """Take the content snapshot before the first ``save_track``.

    ``save_track`` runs inside ``safe_write``, which skips
    ``snapshot_before_write`` while a session holds. The snapshot has to
    exist first. A failed take writes nothing.

    Returns:
        The snapshot id.

    Raises:
        library.LibraryError: The snapshot could not be taken.
    """
    try:
        info = snapshots.current_store().take(
            "before-write",
            "Before applying spreadsheet tags.",
        )
    except snapshots.SnapshotError as exc:
        raise library.LibraryError(exc.message, exc.status) from exc
    return str(info["id"])


def _put(
    fields: dict[str, object],
    column: str,
    after: str,
    chosen: list[dict[str, object]],
    track_id: int,
) -> None:
    """Store one accepted cell on the save payload.

    Key wins when both key and camelot were accepted for this track.

    Args:
        fields: Asset columns for one ``save_track``.
        column: Sheet column.
        after: Unescaped cell text.
        chosen: Accepted changes for the whole apply.
        track_id: Track this cell belongs to.

    Returns:
        None.
    """
    if column == "camelot":
        key_accepted = any(
            int(item["track_id"]) == track_id and item["column"] == "key"
            for item in chosen
        )
        if key_accepted:
            return
        fields["key"] = after
        return
    asset = _ASSET[column]
    if asset == "bpm":
        fields["bpm"] = float(after) if after else None
        return
    fields[asset] = after


def _stale(sheet: dict[str, str], live: dict[str, str]) -> bool:
    """Return whether this row's file changed since the export.

    Args:
        sheet: Imported row, including the exported size and mtime.
        live: Current library row, including ``portable_id``.

    Returns:
        True when the file should be skipped.
    """
    had = sheet.get("file_size", "") != "" and sheet.get("file_mtime", "") != ""
    size, mtime = _stamp(live.get("portable_id", ""))
    now = size != "" and mtime != ""
    if had and not now:
        return True
    if had and (size != sheet.get("file_size", "") or mtime != sheet.get("file_mtime", "")):
        return True
    if not had and now:
        return True
    return False


def _stamp(portable_id: str) -> tuple[str, str]:
    """Return size and mtime text for a stored path.

    Args:
        portable_id: Asset path.

    Returns:
        Decimal size and unix mtime, or two empty strings when the file
        is missing.
    """
    if not portable_id:
        return "", ""
    resolved = library.resolved_path(portable_id)
    if not resolved:
        return "", ""
    try:
        info = os.stat(resolved)
    except OSError:
        return "", ""
    if not Path(resolved).is_file():
        return "", ""
    return str(info.st_size), str(int(info.st_mtime))


def _row(row: sqlite3.Row) -> dict[str, str]:
    """Map one asset row onto sheet columns.

    Args:
        row: Named asset columns.

    Returns:
        A sheet row. ``portable_id`` is kept for the stale check and is
        not a sheet column.
    """
    key = "" if row["key"] is None else str(row["key"])
    portable = "" if row["portable_id"] is None else str(row["portable_id"])
    size, mtime = _stamp(portable)
    sheet = {
        "path": relative_path(portable),
        "track_id": str(row["id"]),
        "artist": _text(row["artist"]),
        "title": _text(row["name"]),
        "album": _text(row["album"]),
        "mix": _text(row["remixer"]),
        "year": _text(row["year"]),
        "genre": _text(row["genre"]),
        "label": _text(row["label"]),
        "key": key,
        "camelot": _camelot(key),
        "bpm": _bpm(row["bpm"]),
        "comment": _text(row["comments"]),
        "grouping": _text(row["grouping"]),
        "file_size": size,
        "file_mtime": mtime,
        "portable_id": portable,
    }
    return sheet


def _camelot(key: str) -> str:
    """Return the Camelot code for a stored key.

    Args:
        key: Serato key text.

    Returns:
        ``1A`` through ``12B``, or an empty string.
    """
    if not key:
        return ""
    code = related.camelot_code(key)
    if code is None:
        return ""
    number, letter = code
    return f"{number}{letter}"


def _bpm(value: object) -> str:
    """Return BPM as compact text.

    Args:
        value: Stored BPM.

    Returns:
        An integer-looking number without a trailing ``.0``, or empty.
    """
    if value is None or value == "":
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return str(int(number))
    return str(number)


def _text(value: object) -> str:
    """Return a cell string. None is empty. The value is not split.

    Args:
        value: Database text.

    Returns:
        The whole string.
    """
    return "" if value is None else str(value)


def _parse_payload(payload: dict[str, object]) -> list[dict[str, str]]:
    """Parse CSV text or base64 XLSX from a request.

    Args:
        payload: Request body.

    Returns:
        Sheet rows. Cells are unescaped. ``portable_id`` is empty.

    Raises:
        library.LibraryError: The sheet is missing or the header differs.
    """
    encoded = payload.get("xlsx_base64")
    if isinstance(encoded, str) and encoded:
        import base64
        try:
            raw = base64.b64decode(encoded, validate=True)
        except ValueError as exc:
            raise library.LibraryError("That sheet is not a tag export.", 400) from exc
        return _parse_xlsx(raw)
    body = payload.get("body")
    if not isinstance(body, str):
        raise library.LibraryError("That sheet is not a tag export.", 400)
    return _parse_csv(body)


def _parse_csv(text: str) -> list[dict[str, str]]:
    """Parse CSV text into sheet rows.

    Args:
        text: CSV, with or without a BOM.

    Returns:
        Rows keyed by :data:`COLUMNS`.

    Raises:
        library.LibraryError: The header is not the export header, or a
            track id is not a whole number.
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    names = list(reader.fieldnames or [])
    if names != list(COLUMNS):
        raise library.LibraryError("That sheet is not a tag export.", 400)
    rows: list[dict[str, str]] = []
    for raw in reader:
        row = {column: unescape_cell(raw.get(column)) for column in COLUMNS}
        row["portable_id"] = ""
        _track_id(row["track_id"])
        rows.append(row)
    return rows


def _parse_xlsx(raw: bytes) -> list[dict[str, str]]:
    """Parse the first worksheet of an XLSX file.

    Args:
        raw: Workbook bytes.

    Returns:
        Rows keyed by :data:`COLUMNS`.

    Raises:
        library.LibraryError: The file is not an XLSX tag export.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as book:
            xml = book.read("xl/worksheets/sheet1.xml")
    except (KeyError, zipfile.BadZipFile) as exc:
        raise library.LibraryError("That sheet is not a tag export.", 400) from exc
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise library.LibraryError("That sheet is not a tag export.", 400) from exc
    grid: dict[int, dict[int, str]] = {}
    for cell in root.iter(f"{{{_NS}}}c"):
        ref = cell.get("r") or ""
        grid.setdefault(_row_index(ref), {})[_col_index(ref)] = _inline(cell)
    if not grid:
        raise library.LibraryError("That sheet is not a tag export.", 400)
    header = [grid.get(1, {}).get(index, "") for index in range(len(COLUMNS))]
    if header != list(COLUMNS):
        raise library.LibraryError("That sheet is not a tag export.", 400)
    rows: list[dict[str, str]] = []
    for index in sorted(key for key in grid if key > 1):
        values = grid[index]
        row = {
            column: unescape_cell(values.get(offset, ""))
            for offset, column in enumerate(COLUMNS)
        }
        if not row["track_id"]:
            continue
        row["portable_id"] = ""
        _track_id(row["track_id"])
        rows.append(row)
    return rows


def _inline(cell: ElementTree.Element) -> str:
    """Return the text of one worksheet cell.

    Args:
        cell: A ``c`` element.

    Returns:
        Inline string text, or the value element, or empty.
    """
    node = cell.find(f"{{{_NS}}}is/{{{_NS}}}t")
    if node is not None and node.text:
        return node.text
    value = cell.find(f"{{{_NS}}}v")
    if value is not None and value.text:
        return value.text
    return ""


def _row_index(ref: str) -> int:
    """Return the 1-based row of a cell reference.

    Args:
        ref: A reference such as ``B2``.

    Returns:
        The row number. 0 when the reference has no digits.
    """
    digits = "".join(ch for ch in ref if ch.isdigit())
    return int(digits) if digits else 0


def _col_index(ref: str) -> int:
    """Return the 0-based column of a cell reference.

    Args:
        ref: A reference such as ``B2``.

    Returns:
        The column index.
    """
    number = 0
    for ch in ref:
        if not ch.isalpha():
            break
        number = number * 26 + (ord(ch.upper()) - 64)
    return number - 1


def _xlsx(rows: list[dict[str, str]]) -> bytes:
    """Pack rows into a minimal XLSX file.

    Args:
        rows: Sheet rows.

    Returns:
        Workbook bytes.
    """
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<worksheet xmlns="{_NS}"><sheetData>',
    ]
    lines.append(_xlsx_row(1, list(COLUMNS)))
    for offset, row in enumerate(rows, start=2):
        lines.append(_xlsx_row(offset, [escape_cell(row.get(column, "")) for column in COLUMNS]))
    lines.append("</sheetData></worksheet>")
    sheet = "".join(lines).encode("utf-8")
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Tags" sheetId="1" r:id="rId1"/></sheets></workbook>'
    ).encode("utf-8")
    types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    ).encode("utf-8")
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    ).encode("utf-8")
    book_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    ).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml", types)
        book.writestr("_rels/.rels", root_rels)
        book.writestr("xl/workbook.xml", workbook)
        book.writestr("xl/_rels/workbook.xml.rels", book_rels)
        book.writestr("xl/worksheets/sheet1.xml", sheet)
    return buffer.getvalue()


def _xlsx_row(index: int, values: list[str]) -> str:
    """Return one worksheet row of inline strings.

    Args:
        index: 1-based row number.
        values: Cell text, already escaped for formulas.

    Returns:
        An XML ``row`` element.
    """
    cells = []
    for offset, value in enumerate(values):
        ref = f"{_letter(offset)}{index}"
        cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>')
    return f'<row r="{index}">{"".join(cells)}</row>'


def _letter(index: int) -> str:
    """Return the spreadsheet column letter for a 0-based index.

    Args:
        index: Column index.

    Returns:
        ``A`` for 0, ``B`` for 1, and so on.
    """
    number = index + 1
    letters = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _accept_list(raw: object) -> list[tuple[int, str]]:
    """Validate the accepted-cell list.

    Args:
        raw: Request ``accept``.

    Returns:
        ``(track_id, column)`` pairs. Empty when ``raw`` is an empty list.

    Raises:
        library.LibraryError: The list is missing or a cell is not a
            writable column.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise library.LibraryError("That request is not valid.", 400)
    chosen: list[tuple[int, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise library.LibraryError("That request is not valid.", 400)
        track = item.get("track_id")
        column = item.get("column")
        if isinstance(track, bool) or not isinstance(track, int) or track <= 0:
            raise library.LibraryError("That request is not valid.", 400)
        if not isinstance(column, str) or column not in WRITABLE:
            raise library.LibraryError("That field cannot be edited.", 400)
        chosen.append((track, column))
    return chosen


def _track_id(value: str) -> int:
    """Return a track id from a sheet cell.

    Args:
        value: Cell text.

    Returns:
        The id.

    Raises:
        library.LibraryError: The cell is not a positive whole number.
    """
    if not value.isdigit():
        raise library.LibraryError("That sheet is not a tag export.", 400)
    number = int(value)
    if number <= 0:
        raise library.LibraryError("That sheet is not a tag export.", 400)
    return number


def _query(crate_id: int | None) -> str:
    """Return the export SELECT.

    Args:
        crate_id: Crate filter, or None.

    Returns:
        SQL text.
    """
    sql = _SELECT + " WHERE s.name = ?"
    if crate_id is not None:
        sql += " AND a.id IN (SELECT asset_id FROM container_asset WHERE container_id = ?)"
    return sql + " ORDER BY a.id"


def _args(space: str, crate_id: int | None) -> tuple[object, ...]:
    """Return the export parameters.

    Args:
        space: Space name.
        crate_id: Crate filter, or None.

    Returns:
        Bound parameters.
    """
    if crate_id is None:
        return (space,)
    return (space, crate_id)


def _require_crate(conn: sqlite3.Connection, space: str, crate_id: int | None) -> None:
    """Refuse a crate that is not in the space.

    Args:
        conn: Open read connection.
        space: Space name.
        crate_id: Crate id, or None when the whole space is exported.

    Returns:
        None.

    Raises:
        library.LibraryError: The crate is not in the space (404).
    """
    if crate_id is None:
        return
    row = conn.execute(
        """
        SELECT c.id FROM container c
        JOIN space s ON s.id = c.space_id
        WHERE c.id = ? AND s.name = ?
        """,
        (crate_id, space),
    ).fetchone()
    if row is None:
        raise library.LibraryError("That crate is not in this space.", 404)


def _check_space(space: str) -> None:
    """Refuse a space this app does not open.

    Args:
        space: Requested space.

    Returns:
        None.

    Raises:
        library.LibraryError: The space is not allowed (400).
    """
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.", 400)


def _space_of(payload: dict[str, object]) -> str:
    """Return the request space, or the default library space.

    Args:
        payload: Request body.

    Returns:
        A space name.

    Raises:
        library.LibraryError: The space is not text or not allowed.
    """
    raw = payload.get("space", library.LIBRARY_SPACE)
    if not isinstance(raw, str) or not raw.strip():
        raise library.LibraryError("That space is not available here.", 400)
    space = raw.strip()
    _check_space(space)
    return space


def _crate_of(payload: dict[str, object]) -> int | None:
    """Return an optional crate id from the request.

    Args:
        payload: Request body.

    Returns:
        The crate id, or None for the whole space.

    Raises:
        library.LibraryError: The crate id is present and not a whole number.
    """
    raw = payload.get("crate")
    if raw is None or raw == "" or raw == "all":
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise library.LibraryError("That crate is not in this space.", 400)
    return raw


def _absolute(text: str) -> bool:
    """Return whether a slash-normalized path is absolute.

    Args:
        text: Path using forward slashes.

    Returns:
        True for a leading slash or a drive letter.
    """
    if text.startswith("/"):
        return True
    return len(text) >= 2 and text[1] == ":" and text[0].isalpha()
