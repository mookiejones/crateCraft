"""Gig checklist (#430).

The list reads saved stick, health, and prep results. It does not run
those checks again, and it does not write a Serato library or a stick.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import app_config
import drive_roles
import error_codes
import gig_checklist
import library
import server
import snapshots
import stick_backup
import stick_health


def _item(body: dict[str, object], item_id: str) -> dict[str, object]:
    phases = body["phases"]
    assert isinstance(phases, list)
    for phase in phases:
        assert isinstance(phase, dict)
        items = phase["items"]
        assert isinstance(items, list)
        for row in items:
            assert isinstance(row, dict)
            if row["id"] == item_id:
                return row
    raise AssertionError(item_id)


def _write(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


class ChecklistTests(unittest.TestCase):
    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: self._config.name})
        self._env.start()
        self.stick = Path(self._config.name) / "GIG"
        self.second = Path(self._config.name) / "SPARE"
        self.stick.mkdir()
        self.second.mkdir()

    def tearDown(self) -> None:
        self._env.stop()
        self._config.cleanup()

    def test_nothing_checked_stays_open(self) -> None:
        body = gig_checklist.report(str(self.stick), str(self.second))
        self.assertFalse(body["writes"])
        self.assertTrue(body["offline"])
        self.assertEqual(body["ready"], 0)
        self.assertEqual(body["total"], 7)
        self.assertEqual(body["percent"], 0)
        self.assertEqual([phase["id"] for phase in body["phases"]], ["week", "day", "tonight"])
        for item_id in ("backup", "export", "read_back", "second", "prep", "decks", "spare"):
            row = _item(body, item_id)
            self.assertEqual(row["status"], "open", item_id)
            self.assertNotEqual(row["status"], "done", item_id)
        self.assertEqual(body["next"]["id"], "backup")
        self.assertFalse((self.stick / "master.sqlite").exists())

    def test_not_checked_coverage_does_not_pass(self) -> None:
        _write(
            Path(self._config.name) / gig_checklist.STALE_NAME,
            {
                "reports": [
                    {
                        "checked_at": "2026-12-01T18:00:00Z",
                        "stick": str(self.stick),
                        "missing_count": 0,
                        "coverage": {
                            "export_pdb": "not_checked",
                            "onelibrary": "not_checked",
                            "serato": "not_checked",
                        },
                    }
                ]
            },
        )
        row = _item(gig_checklist.report(str(self.stick)), "export")
        self.assertEqual(row["status"], "open")
        self.assertEqual(row["reason"], "unchecked")
        self.assertEqual(
            [item["state"] for item in row["coverage"]],
            ["not_checked", "not_checked", "not_checked"],
        )

    def test_export_ticks_only_when_a_format_was_checked_and_nothing_is_missing(self) -> None:
        _write(
            Path(self._config.name) / gig_checklist.STALE_NAME,
            {
                "reports": [
                    {
                        "checked_at": "2026-12-02T12:00:00Z",
                        "stick": str(self.stick) + os.sep,
                        "missing_count": 0,
                        "coverage": {
                            "export_pdb": "checked",
                            "onelibrary": "not_checked",
                            "serato": "passed",
                        },
                    }
                ]
            },
        )
        row = _item(gig_checklist.report(str(self.stick)), "export")
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["reason"], "current")
        states = {item["id"]: item["state"] for item in row["coverage"]}
        self.assertEqual(states["export_pdb"], "checked")
        self.assertEqual(states["onelibrary"], "not_checked")
        self.assertEqual(states["serato"], "not_checked")
        _write(
            Path(self._config.name) / gig_checklist.STALE_NAME,
            {
                "reports": [
                    {
                        "checked_at": "2026-12-02T12:00:00Z",
                        "stick": str(self.stick),
                        "missing_count": 2,
                        "coverage": {"export_pdb": "checked"},
                    }
                ]
            },
        )
        missing = _item(gig_checklist.report(str(self.stick)), "export")
        self.assertEqual(missing["status"], "attention")
        self.assertEqual(missing["missing_count"], 2)
        self.assertNotEqual(missing["status"], "done")

    def test_a_saved_pass_flag_cannot_tick_an_automatic_step(self) -> None:
        manual = Path(self._config.name) / gig_checklist.STORE_NAME
        _write(manual, {"ticks": {"export": True, "decks": True}, "notes": {}})
        body = gig_checklist.report(str(self.stick))
        self.assertEqual(_item(body, "export")["status"], "open")
        self.assertEqual(_item(body, "decks")["status"], "done")

    def test_second_stick_matches_only_when_both_exports_are_current(self) -> None:
        def save(count: int, other: int) -> None:
            _write(
                Path(self._config.name) / gig_checklist.STALE_NAME,
                {
                    "reports": [
                        {
                            "checked_at": "2026-12-02T12:00:00Z",
                            "stick": str(self.second),
                            "missing_count": other,
                            "coverage": {"serato": "checked"},
                        },
                        {
                            "checked_at": "2026-12-02T11:00:00Z",
                            "stick": str(self.stick),
                            "missing_count": count,
                            "coverage": {"export_pdb": "checked"},
                        },
                    ]
                },
            )

        save(0, 0)
        matched = _item(gig_checklist.report(str(self.stick), str(self.second)), "second")
        self.assertEqual(matched["status"], "done")
        save(0, 3)
        differed = _item(gig_checklist.report(str(self.stick), str(self.second)), "second")
        self.assertEqual(differed["status"], "attention")
        self.assertNotEqual(differed["status"], "done")
        same = _item(gig_checklist.report(str(self.stick), str(self.stick)), "second")
        self.assertEqual(same["status"], "open")
        self.assertEqual(same["reason"], "same")
        missing = _item(gig_checklist.report(str(self.stick), ""), "second")
        self.assertEqual(missing["status"], "open")

    def test_read_back_requires_a_passed_sample(self) -> None:
        health = Path(self._config.name) / gig_checklist.HEALTH_NAME
        _write(
            health,
            {
                "reports": [
                    {
                        "checked_at": "2026-12-02T12:00:00Z",
                        "drive": str(self.stick),
                        "status": "ok",
                        "passed": True,
                        "read_errors": 0,
                        "sample_count": 1,
                        "read_back": False,
                        "missing_drive": False,
                    }
                ]
            },
        )
        refused = _item(gig_checklist.report(str(self.stick)), "read_back")
        self.assertNotEqual(refused["status"], "done")
        _write(
            health,
            {
                "reports": [
                    {
                        "checked_at": "2026-12-02T12:00:00Z",
                        "drive": str(self.stick),
                        "status": "ok",
                        "passed": True,
                        "read_errors": 0,
                        "sample_count": 1,
                        "read_back": True,
                        "missing_drive": False,
                    }
                ]
            },
        )
        passed = _item(gig_checklist.report(str(self.stick)), "read_back")
        self.assertEqual(passed["status"], "done")
        _write(
            health,
            {
                "reports": [
                    {
                        "checked_at": "2026-12-02T12:00:00Z",
                        "drive": str(self.stick),
                        "status": "no_sample",
                        "passed": False,
                        "read_errors": 0,
                        "sample_count": 0,
                        "read_back": False,
                        "missing_drive": False,
                    }
                ]
            },
        )
        empty = _item(gig_checklist.report(str(self.stick)), "read_back")
        self.assertEqual(empty["reason"], "no_sample")
        self.assertNotEqual(empty["status"], "done")

    def test_stick_check_result_is_reused(self) -> None:
        audio = self.stick / "Music" / "one.mp3"
        audio.parent.mkdir()
        audio.write_bytes(b"one-track")
        before = audio.read_bytes()
        report = stick_health.check_stick(
            self.stick,
            probe_partition=False,
            filesystem="exFAT",
            usage=(4_000_000_000, 8_000_000_000),
            partition_map="guid",
        )
        self.assertTrue(report.passed)
        saved = Path(self._config.name) / stick_health.HEALTH_NAME
        self.assertTrue(str(saved.resolve()).startswith(str(Path(self._config.name).resolve())))
        self.assertFalse(str(saved.resolve()).startswith(str(self.stick.resolve())))
        row = _item(gig_checklist.report(str(self.stick)), "read_back")
        self.assertEqual(row["status"], "done")
        self.assertEqual(audio.read_bytes(), before)
        (self.second / "Music").mkdir()
        (self.second / "Music" / "slow.mp3").write_bytes(b"x" * 64)
        state = {"t": 0.0}

        def clock() -> float:
            state["t"] += 3.0
            return state["t"]

        stick_health.check_stick(
            self.second,
            clock=clock,
            probe_partition=False,
            filesystem="exFAT",
            usage=(4_000_000_000, 8_000_000_000),
            partition_map="guid",
        )
        slow = _item(gig_checklist.report(str(self.second)), "read_back")
        self.assertNotEqual(slow["status"], "done")
        saved_row = json.loads(saved.read_text(encoding="utf-8"))["reports"][0]
        self.assertIn("asked", saved_row)

    def test_read_back_matches_the_path_that_was_asked_for(self) -> None:
        _write(
            Path(self._config.name) / gig_checklist.HEALTH_NAME,
            {
                "reports": [
                    {
                        "checked_at": "2026-12-02T12:00:00Z",
                        "drive": str(self.second),
                        "asked": str(self.stick) + os.sep,
                        "status": "ok",
                        "passed": True,
                        "read_errors": 0,
                        "sample_count": 1,
                        "read_back": True,
                        "missing_drive": False,
                    }
                ]
            },
        )
        row = _item(gig_checklist.report(str(self.stick)), "read_back")
        self.assertEqual(row["status"], "done")
        other = _item(gig_checklist.report(str(self.second)), "read_back")
        self.assertEqual(other["status"], "done")

    def test_prep_result_is_reused_and_a_stopped_prep_does_not_tick(self) -> None:
        source = Path(self._config.name) / "source"
        source.mkdir()
        (source / "a.txt").write_text("fresh", encoding="utf-8")
        drive_roles.prep(
            source,
            self.stick,
            "gig",
            take=lambda: "snap-1",
            check=lambda _dest: "",
            eject=lambda _path: None,
            serato_running=lambda: False,
        )
        done = _item(gig_checklist.report(str(self.stick)), "prep")
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["reason"], "ejected")
        drive_roles.prep(
            source,
            self.second,
            "backup",
            take=lambda: "snap-2",
            check=lambda _dest: "The stick check did not pass.",
            eject=lambda _path: None,
            serato_running=lambda: False,
        )
        stopped = _item(gig_checklist.report(str(self.second)), "prep")
        self.assertEqual(stopped["status"], "attention")
        self.assertNotEqual(stopped["status"], "done")
        _write(
            Path(self._config.name) / gig_checklist.PREP_NAME,
            {
                "runs": [
                    {
                        "checked_at": "2026-12-02T12:00:00Z",
                        "source": str(source),
                        "dest": str(self.stick),
                        "ok": True,
                        "step": "sync",
                    }
                ]
            },
        )
        partial = _item(gig_checklist.report(str(self.stick)), "prep")
        self.assertNotEqual(partial["status"], "done")

    def test_a_failed_snapshot_does_not_become_a_prep_tick(self) -> None:
        source = Path(self._config.name) / "source"
        source.mkdir()
        with self.assertRaises(library.LibraryError):
            drive_roles.prep(
                source,
                self.stick,
                "gig",
                take=mock.Mock(side_effect=snapshots.SnapshotError("disk full", 500)),
                check=lambda _dest: "",
                eject=lambda _path: None,
                serato_running=lambda: False,
            )
        self.assertFalse((Path(self._config.name) / gig_checklist.PREP_NAME).exists())
        row = _item(gig_checklist.report(str(self.stick)), "prep")
        self.assertEqual(row["status"], "open")

    def test_verified_backup_ticks_and_an_unverified_file_does_not(self) -> None:
        dest = Path(self._config.name) / "copies"
        dest.mkdir()
        stick_backup.remember_backup(self.stick, dest)
        row = _item(gig_checklist.report(str(self.stick)), "backup")
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["dest_name"], "copies")
        stick_backup.remember_backup(self.second, dest)
        path = Path(self._config.name) / stick_backup.BACKUPS_NAME
        payload = json.loads(path.read_text(encoding="utf-8"))
        for saved in payload["volumes"].values():
            saved["verified"] = False
        path.write_text(json.dumps(payload), encoding="utf-8")
        other = _item(gig_checklist.report(str(self.second)), "backup")
        self.assertNotEqual(other["status"], "done")

    def test_manual_tick_and_note_do_not_touch_the_stick(self) -> None:
        before = list(self.stick.iterdir())
        body = gig_checklist.update({
            "action": "tick",
            "id": "decks",
            "done": True,
            "stick": str(self.stick),
            "second": str(self.second),
        })
        self.assertEqual(_item(body, "decks")["status"], "done")
        noted = gig_checklist.update({
            "action": "note",
            "id": "export",
            "note": "Friday room",
            "stick": str(self.stick),
            "second": "",
        })
        self.assertEqual(_item(noted, "export")["note"], "Friday room")
        self.assertEqual(_item(noted, "export")["status"], "open")
        self.assertEqual(list(self.stick.iterdir()), before)
        saved = json.loads((Path(self._config.name) / gig_checklist.STORE_NAME).read_text(encoding="utf-8"))
        self.assertNotIn("export", saved["ticks"])
        with self.assertRaises(library.LibraryError) as caught:
            gig_checklist.update({"action": "tick", "id": "export", "done": True})
        self.assertEqual(caught.exception.message, gig_checklist.AUTO)
        self.assertEqual(_item(gig_checklist.report(str(self.stick)), "export")["status"], "open")
        cleared = gig_checklist.update({"action": "tick", "id": "decks", "done": False})
        self.assertEqual(_item(cleared, "decks")["status"], "open")

    def test_refuses_a_long_note_and_a_bad_tick_before_writing(self) -> None:
        with self.assertRaises(library.LibraryError):
            gig_checklist.update({"action": "note", "id": "spare", "note": "x" * (gig_checklist.NOTE_LIMIT + 1)})
        with self.assertRaises(library.LibraryError):
            gig_checklist.update({"action": "tick", "id": "spare", "done": "true"})
        with self.assertRaises(library.LibraryError):
            gig_checklist.update({"action": "tick", "id": "nope", "done": True})
        self.assertFalse((Path(self._config.name) / gig_checklist.STORE_NAME).exists())

    def test_corrupt_result_files_stay_open(self) -> None:
        for name in (gig_checklist.STALE_NAME, gig_checklist.HEALTH_NAME, gig_checklist.PREP_NAME, gig_checklist.STORE_NAME):
            (Path(self._config.name) / name).write_text("{", encoding="utf-8")
        body = gig_checklist.report(str(self.stick), str(self.second))
        self.assertEqual(body["ready"], 0)
        self.assertEqual(_item(body, "export")["status"], "open")

    def test_a_saved_link_path_matches_that_spelling_and_is_not_followed(self) -> None:
        link = Path(self._config.name) / "link"
        try:
            link.symlink_to(self.stick, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks are not available")
        _write(
            Path(self._config.name) / gig_checklist.STALE_NAME,
            {
                "reports": [
                    {
                        "checked_at": "2026-12-02T12:00:00Z",
                        "stick": str(link),
                        "missing_count": 0,
                        "coverage": {"serato": "checked"},
                    }
                ]
            },
        )
        same = _item(gig_checklist.report(str(link)), "export")
        self.assertEqual(same["status"], "done")
        other = _item(gig_checklist.report(str(self.stick)), "export")
        self.assertEqual(other["status"], "open")

    def test_source_does_not_rerun_checks_or_call_the_network(self) -> None:
        text = Path(gig_checklist.__file__).read_text(encoding="utf-8")
        self.assertNotIn("import stale_stick", text)
        self.assertNotIn("stale_stick.", text)
        self.assertNotIn("check_stick", text)
        self.assertNotIn("drive_roles", text)
        self.assertNotIn("urllib", text)
        self.assertNotIn("socket", text)
        self.assertNotIn("safe_write", text)
        self.assertNotIn("diskutil", text)
        self.assertNotIn("spectral", text)
        self.assertNotIn("numpy", text)
        self.assertNotIn("realpath", text)
        self.assertNotIn("lexists", text)
        for sentence in (gig_checklist.AUTO, gig_checklist.UNKNOWN, gig_checklist.NOTE, gig_checklist.SAVE):
            self.assertIn(sentence, error_codes.ERROR_CODES)


class RouteTests(unittest.TestCase):
    def test_routes_do_not_create_a_library(self) -> None:
        config = tempfile.TemporaryDirectory()
        env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config.name})
        env.start()
        missing = Path(config.name) / "missing.sqlite"
        old = library.MASTER
        library.MASTER = str(missing)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        host, port = httpd.server_address[:2]
        base = f"http://{host}:{port}"
        try:
            with urllib.request.urlopen(f"{base}/api/gig-checklist", timeout=10) as response:
                body = json.loads(response.read().decode("utf-8"))
            request = urllib.request.Request(
                f"{base}/api/gig-checklist",
                data=json.dumps({"action": "tick", "id": "export", "done": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(request, timeout=10)
            saved = json.loads(refused.exception.read().decode("utf-8"))
            manual = urllib.request.Request(
                f"{base}/api/gig-checklist",
                data=json.dumps({"action": "tick", "id": "spare", "done": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(manual, timeout=10) as response:
                ticked = json.loads(response.read().decode("utf-8"))
        finally:
            httpd.shutdown()
            httpd.server_close()
            library.MASTER = old
            env.stop()
            config.cleanup()
        self.assertEqual(body["ready"], 0)
        self.assertFalse(body["writes"])
        self.assertEqual(refused.exception.code, 400)
        self.assertEqual(saved["error"], gig_checklist.AUTO)
        self.assertEqual(saved["code"], "checklist_auto")
        self.assertEqual(_item(ticked, "spare")["status"], "done")
        self.assertFalse(missing.exists())

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        text = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        self.assertIn("`/api/gig-checklist`", text)
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`gig_checklist.py`", agents)
        self.assertIn("`/api/gig-checklist`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))
