"""Timed stick-health check (#398).

Fixtures are tiny files in a temporary directory. Nothing here is a real
Serato library or a real gig drive. The check must not write the stick.
A read-back copy is a temp file and is removed before the call returns.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote, urlencode

import library
import stick_health
from stick_health import CoverageItem


def _quiet(**kwargs: object) -> dict[str, object]:
    """Defaults that keep a unit test off the host disk's partition table.

    Args:
        kwargs: Overrides for :func:`stick_health.check_stick`.

    Returns:
        Keyword arguments.
    """
    base: dict[str, object] = {
        "probe_partition": False,
        "filesystem": "exFAT",
        "usage": (4_000_000_000, 8_000_000_000),
        "partition_map": "guid",
    }
    base.update(kwargs)
    return base


def _tree(root: Path) -> dict[str, bytes]:
    """Read every file under ``root``.

    Args:
        root: Directory to snapshot.

    Returns:
        Relative path to contents.
    """
    found: dict[str, bytes] = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = Path(dirpath) / name
            found[str(path.relative_to(root))] = path.read_bytes()
    return found


class StickHealthTests(unittest.TestCase):
    """Healthy, slow, and read-error sticks, without writing the drive."""

    def setUp(self) -> None:
        """Create an empty temporary stick.

        Returns:
            None.
        """
        self._tmp = tempfile.TemporaryDirectory()
        self.stick = Path(self._tmp.name) / "GIGDRIVE"
        self.stick.mkdir()

    def tearDown(self) -> None:
        """Remove the temporary stick.

        Returns:
            None.
        """
        self._tmp.cleanup()

    def _audio(self, name: str, payload: bytes = b"audio-bytes") -> Path:
        """Write one tiny audio file on the stick.

        Args:
            name: File name, including a folder when it has a slash.
            payload: File bytes.

        Returns:
            The file path.
        """
        path = self.stick / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return path

    def test_healthy_sample_matches_readback_and_writes_nothing(self) -> None:
        """A fast matching read is ok, and the stick bytes stay put.

        The read-back copy is created under the temp directory and removed.

        Returns:
            None.
        """
        self._audio("Music/one.mp3", b"one-track")
        (self.stick / "_Serato_").mkdir()
        before = _tree(self.stick)
        created: list[str] = []
        real_mkstemp = tempfile.mkstemp

        def spy_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
            fd, name = real_mkstemp(*args, **kwargs)  # type: ignore[arg-type]
            created.append(name)
            self.assertTrue(str(name).startswith(tempfile.gettempdir()))
            self.assertFalse(Path(name).is_relative_to(self.stick))
            return fd, name

        opens: list[int] = []
        real_open = os.open
        stick_real = os.path.normcase(os.path.realpath(self.stick))

        def spy_open(path: object, flags: int, *args: object) -> int:
            text = os.path.normcase(os.path.realpath(os.fspath(path)))  # type: ignore[arg-type]
            if text == stick_real or text.startswith(stick_real + os.sep):
                opens.append(flags)
                accmode = getattr(os, "O_ACCMODE", os.O_RDONLY | os.O_WRONLY | os.O_RDWR)
                self.assertEqual(flags & accmode, os.O_RDONLY)
            return real_open(path, flags, *args)  # type: ignore[arg-type]

        with patch("stick_health.tempfile.mkstemp", spy_mkstemp), patch("stick_health.os.open", spy_open):
            report = stick_health.check_stick(self.stick, **_quiet())
        self.assertEqual(report.status, "ok")
        self.assertTrue(report.passed)
        self.assertFalse(report.dying)
        self.assertFalse(report.slow)
        self.assertEqual(report.read_errors, 0)
        self.assertEqual(report.warning, "")
        self.assertEqual(len(report.samples), 1)
        self.assertTrue(report.samples[0].read_back)
        self.assertEqual(report.samples[0].error, "")
        self.assertTrue(created)
        for name in created:
            self.assertFalse(os.path.exists(name))
        self.assertTrue(report.temp_cleaned)
        self.assertFalse(report.writes)
        self.assertFalse(report.format_offered)
        self.assertEqual(_tree(self.stick), before)
        self.assertTrue(opens)

    def test_slow_fixture_is_dying(self) -> None:
        """A read that takes too long is a dying-stick warning.

        Returns:
            None.
        """
        self._audio("Music/slow.mp3", b"x" * 64)
        state = {"t": 0.0}

        def clock() -> float:
            state["t"] += 3.0
            return state["t"]

        report = stick_health.check_stick(self.stick, clock=clock, **_quiet())
        self.assertEqual(report.status, "dying")
        self.assertTrue(report.dying)
        self.assertTrue(report.slow)
        self.assertFalse(report.passed)
        self.assertEqual(report.warning, stick_health.DYING_WARNING)
        self.assertIn("dying", report.warning)
        self.assertFalse(report.format_offered)

    def test_read_error_fixture_is_dying(self) -> None:
        """A second read that fails is a read error and a dying stick.

        Returns:
            None.
        """
        self._audio("Music/bad.mp3")

        def reader(path: Path, attempt: int, size: int) -> bytes:
            del path, size
            if attempt == 2:
                raise OSError("bad sector")
            return b"first-pass"

        before = _tree(self.stick)
        report = stick_health.check_stick(self.stick, reader=reader, **_quiet())
        self.assertEqual(report.status, "dying")
        self.assertEqual(report.read_errors, 1)
        self.assertEqual(report.samples[0].error, "read")
        self.assertFalse(report.samples[0].read_back)
        self.assertFalse(report.passed)
        self.assertEqual(_tree(self.stick), before)
        self.assertTrue(report.temp_cleaned)

    def test_mismatched_readback_is_a_read_error(self) -> None:
        """Bytes that change between reads are a read error.

        Returns:
            None.
        """
        self._audio("Music/flip.mp3")

        def reader(path: Path, attempt: int, size: int) -> bytes:
            del path, size
            return b"aaaa" if attempt == 1 else b"bbbb"

        report = stick_health.check_stick(self.stick, reader=reader, **_quiet())
        self.assertEqual(report.samples[0].error, "mismatch")
        self.assertTrue(report.dying)
        self.assertGreaterEqual(report.read_errors, 1)

    def test_missing_drive_is_unchecked_and_not_passed(self) -> None:
        """A missing path does not look checked, and nothing is passed.

        Returns:
            None.
        """
        missing = self.stick / "gone"
        report = stick_health.check_stick(missing, **_quiet())
        self.assertTrue(report.missing_drive)
        self.assertEqual(report.status, "unavailable")
        self.assertFalse(report.passed)
        self.assertFalse(report.dying)
        self.assertEqual(len(report.coverage), 3)
        for item in report.coverage:
            self.assertEqual(item.state, "unchecked")
            self.assertFalse(item.to_dict()["passed"])
            self.assertEqual(item.to_dict()["detail"], "unchecked")

    def test_unchecked_payload_cannot_say_passed(self) -> None:
        """A coverage item that was not checked stays not passed in JSON.

        Returns:
            None.
        """
        item = CoverageItem("export_pdb", "unchecked", None, True, "present")
        body = item.to_dict()
        self.assertFalse(body["passed"])
        self.assertEqual(body["detail"], "unchecked")

    def test_no_audio_is_not_a_pass_and_not_dying(self) -> None:
        """An empty stick is not marked healthy and is not called dying.

        Returns:
            None.
        """
        report = stick_health.check_stick(self.stick, **_quiet())
        self.assertEqual(report.status, "no_sample")
        self.assertFalse(report.passed)
        self.assertFalse(report.dying)
        self.assertEqual(report.samples, ())

    def test_sample_is_a_subset(self) -> None:
        """More tracks than the sample limit are not all read.

        Returns:
            None.
        """
        for index in range(10):
            self._audio(f"Music/track-{index}.mp3", f"t{index}".encode())
        seen: list[Path] = []

        def reader(path: Path, attempt: int, size: int) -> bytes:
            if attempt == 1:
                seen.append(path)
            self.assertLessEqual(size, stick_health.SAMPLE_BYTES)
            return b"x"

        report = stick_health.check_stick(
            self.stick,
            reader=reader,
            sample_limit=3,
            **_quiet(),
        )
        self.assertEqual(len(report.samples), 3)
        self.assertLess(len(seen), 10)

    def test_symlink_outside_the_stick_is_not_read(self) -> None:
        """A shortcut to another folder is not part of the sample.

        Returns:
            None.
        """
        outside = Path(self._tmp.name) / "elsewhere.mp3"
        outside.write_bytes(b"secret")
        link = self.stick / "Music"
        link.parent.mkdir(exist_ok=True)
        link.mkdir()
        alias = link / "alias.mp3"
        alias.symlink_to(outside)
        seen: list[str] = []

        def reader(path: Path, attempt: int, size: int) -> bytes:
            del attempt, size
            seen.append(str(path))
            return b"x"

        stick_health.check_stick(self.stick, reader=reader, **_quiet())
        self.assertNotIn(str(alias), seen)
        self.assertNotIn(str(outside), seen)

    def test_partition_filesystem_and_free_space(self) -> None:
        """MBR, GUID, and unknown boot records stay distinct.

        Returns:
            None.
        """
        mbr = bytearray(512)
        mbr[510:512] = b"\x55\xaa"
        mbr[450] = 0x07
        guid = bytearray(mbr)
        guid[450] = 0xEE
        self.assertEqual(stick_health.classify_partition(bytes(mbr)), "mbr")
        self.assertEqual(stick_health.classify_partition(bytes(guid)), "guid")
        self.assertEqual(stick_health.classify_partition(b""), "unknown")
        efi = bytearray(520)
        efi[512:520] = b"EFI PART"
        self.assertEqual(stick_health.classify_partition(bytes(efi)), "guid")
        report = stick_health.check_stick(
            self.stick,
            **_quiet(partition_map=None, partition_blob=bytes(mbr), filesystem="vfat"),
        )
        self.assertEqual(report.partition_map, "mbr")
        self.assertEqual(report.filesystem, "vfat")
        self.assertEqual(report.free_bytes, 4_000_000_000)
        self.assertEqual(report.total_bytes, 8_000_000_000)

    def test_coverage_line_and_onelibrary_players(self) -> None:
        """Present, absent, and readable artifacts are named, not invented.

        Returns:
            None.
        """
        (self.stick / "_Serato_").mkdir()
        (self.stick / "OneLibrary").mkdir()
        export = self.stick / "PIONEER" / "rekordbox" / "export.pdb"
        export.parent.mkdir(parents=True)
        export.write_bytes(b"pdb")
        report = stick_health.check_stick(self.stick, **_quiet())
        by_id = {item.id: item for item in report.coverage}
        self.assertEqual(set(by_id), {"export_pdb", "onelibrary", "serato"})
        self.assertTrue(by_id["export_pdb"].passed)
        self.assertEqual(by_id["export_pdb"].detail, "present")
        self.assertTrue(by_id["onelibrary"].present)
        self.assertTrue(by_id["serato"].passed)
        self.assertEqual(
            report.onelibrary_players,
            ("CDJ-3000X", "CDJ-1500X", "XDJ-AZ", "XDJ-AN", "OPUS-QUAD", "OMNIS-DUO"),
        )
        self.assertFalse(report.format_offered)

    def test_unreadable_export_is_dying_and_not_passed(self) -> None:
        """A coverage file that cannot be read is not a pass.

        Returns:
            None.
        """
        export = self.stick / "PIONEER" / "rekordbox" / "export.pdb"
        export.parent.mkdir(parents=True)
        export.write_bytes(b"pdb")

        def reader(path: Path, attempt: int, size: int) -> bytes:
            del path, attempt, size
            raise OSError("unreadable")

        report = stick_health.check_stick(self.stick, reader=reader, **_quiet())
        export_item = next(item for item in report.coverage if item.id == "export_pdb")
        self.assertEqual(export_item.detail, "unreadable")
        self.assertFalse(export_item.passed)
        self.assertTrue(report.dying)

    def test_time_machine_and_serato_are_never_offered_format(self) -> None:
        """Formatting stays off for a backup disk and for a Serato stick.

        Returns:
            None.
        """
        (self.stick / "Backups.backupdb").mkdir()
        backup = stick_health.check_stick(self.stick, **_quiet())
        self.assertTrue(backup.time_machine)
        self.assertEqual(backup.format_blocked, "time_machine")
        self.assertFalse(backup.format_offered)
        (self.stick / "Backups.backupdb").rmdir()
        (self.stick / "_Serato_").mkdir()
        serato = stick_health.check_stick(self.stick, **_quiet())
        self.assertFalse(serato.time_machine)
        self.assertEqual(serato.format_blocked, "serato")
        self.assertFalse(serato.format_offered)
        plain = Path(self._tmp.name) / "plain"
        plain.mkdir()
        neither = stick_health.check_stick(plain, **_quiet())
        self.assertEqual(neither.format_blocked, "never")
        self.assertFalse(neither.format_offered)
        self.assertFalse(hasattr(stick_health, "format_drive"))

    def test_serato_folder_argument_uses_the_drive_root(self) -> None:
        """Passing ``_Serato_`` checks the drive above it.

        Returns:
            None.
        """
        marker = self.stick / "_Serato_"
        marker.mkdir()
        self._audio("Music/a.mp3")
        report = stick_health.check_stick(marker, **_quiet())
        self.assertEqual(Path(report.drive).resolve(), self.stick.resolve())
        self.assertFalse(report.missing_drive)

    def test_dotdot_and_a_null_do_not_escape(self) -> None:
        """``..`` is resolved, and a null byte is not opened.

        Returns:
            None.
        """
        self._audio("Music/one.mp3", b"kept")
        nested = self.stick / "Music" / ".."
        report = stick_health.check_stick(nested, **_quiet())
        self.assertEqual(Path(report.drive).resolve(), self.stick.resolve())
        self.assertEqual(report.status, "ok")
        refused = stick_health.check_stick(str(self.stick) + "\x00", **_quiet())
        self.assertTrue(refused.missing_drive)
        self.assertEqual(stick_health.drive_kind(self.stick / "Music" / "one.mp3"), "file")

    def test_mount_list_skips_the_system_root(self) -> None:
        """A removable mount is listed. ``/`` is not.

        Returns:
            None.
        """
        text = "\n".join([
            "/dev/sda1 / ext4 rw 0 0",
            "/dev/sdb1 /media/usb vfat rw 0 0",
            "/dev/sdc1 /Volumes/GIG\\040DRIVE exfat rw 0 0",
        ])
        rows = stick_health.drives_from_mounts(text)
        paths = [row["path"] for row in rows]
        self.assertNotIn("/", paths)
        self.assertIn("/media/usb", paths)
        self.assertIn("/Volumes/GIG DRIVE", paths)
        listed = stick_health.list_drives(volumes=[str(self.stick)])
        self.assertEqual(listed[0]["path"], str(self.stick))

    def test_command_prints_json(self) -> None:
        """The command prints the report and does not write the stick.

        Returns:
            None.
        """
        self._audio("Music/one.mp3")
        before = _tree(self.stick)
        stdout = __import__("io").StringIO()
        with redirect_stdout(stdout):
            code = stick_health.main([str(self.stick)])
        self.assertEqual(code, 0)
        body = json.loads(stdout.getvalue())
        self.assertEqual(body["status"] in {"ok", "dying", "no_sample"}, True)
        self.assertFalse(body["format_offered"])
        self.assertFalse(body["writes"])
        self.assertEqual(_tree(self.stick), before)
        missing = Path(self._tmp.name) / "absent"
        stdout = __import__("io").StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(stick_health.main([str(missing)]), 2)

    def test_http_report_does_not_open_the_library(self) -> None:
        """GET /api/stick-health reads the drive and not master.sqlite.

        Returns:
            None.
        """
        import server

        self._audio("Music/one.mp3", b"http-bytes")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        host, port = httpd.server_address[:2]
        old = library.MASTER
        library.MASTER = Path(self._tmp.name) / "absent.sqlite"
        try:
            query = urlencode({"drive": str(self.stick)}, quote_via=quote)
            with urllib.request.urlopen(
                f"http://{host}:{port}/api/stick-health?{query}",
                timeout=10,
            ) as response:
                self.assertEqual(response.status, 200)
                body = json.loads(response.read().decode("utf-8"))
            with urllib.request.urlopen(
                f"http://{host}:{port}/api/stick-health",
                timeout=10,
            ) as response:
                listed = json.loads(response.read().decode("utf-8"))
            self.assertIn(body["status"], {"ok", "dying", "no_sample"})
            self.assertFalse(body["writes"])
            self.assertFalse(body["format_offered"])
            self.assertIn("drives", listed)
            self.assertFalse(listed["format_offered"])
            file_query = urlencode({"drive": str(self.stick / "Music" / "one.mp3")}, quote_via=quote)
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(
                    f"http://{host}:{port}/api/stick-health?{file_query}",
                    timeout=10,
                )
            self.assertEqual(caught.exception.code, 400)
            self.assertIn(b"Choose a drive folder.", caught.exception.read())
        finally:
            library.MASTER = old
            httpd.shutdown()
            httpd.server_close()

    def test_docs_name_the_route(self) -> None:
        """The code reference and the agent notes name Stick check.

        Returns:
            None.
        """
        root = Path(__file__).resolve().parents[1]
        text = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        self.assertIn("`/api/stick-health`", text)
        self.assertIn("Stick check", text)
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`stick_health.py`", agents)
        self.assertIn("`/api/stick-health`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))


class StickWriteProbeTests(unittest.TestCase):
    """macOS and Windows partition and read-only probes, mocked."""

    def test_darwin_partition_and_readonly_read_diskutil(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)

        def fake_run(argv: list[str], **_kwargs: object) -> object:
            text = "   Part of Whole:           disk4\n"
            if argv[-1].endswith("disk4"):
                text = "   Content:                 GUID_partition_scheme\n"
            if "Read-Only" in text:
                text = text
            completed = unittest.mock.Mock()
            completed.returncode = 0
            if argv[-1] == os.fspath(root):
                completed.stdout = (
                    "   Part of Whole:           disk4\n"
                    "   Read-Only Volume:        Yes\n"
                )
            else:
                completed.stdout = "   Content:                 GUID_partition_scheme\n"
            return completed

        with patch("stick_health._host_os", return_value="darwin"), patch(
            "stick_health.subprocess.run", side_effect=fake_run
        ):
            self.assertEqual(stick_health.partition_map_of(root), "guid")
            self.assertTrue(stick_health.volume_readonly(root))

        def media_readonly(argv: list[str], **_kwargs: object) -> object:
            completed = unittest.mock.Mock()
            completed.returncode = 0
            completed.stdout = (
                "   Read-Only Volume:        No\n"
                "   Read-Only Media:         Yes\n"
            )
            return completed

        with patch("stick_health._host_os", return_value="darwin"), patch(
            "stick_health.subprocess.run", side_effect=media_readonly
        ):
            self.assertTrue(stick_health.volume_readonly(root))

        with patch("stick_health._host_os", return_value="linux"), patch(
            "stick_health.subprocess.run", side_effect=fake_run
        ) as diskutil:
            self.assertFalse(stick_health.volume_readonly(root))
            diskutil.assert_not_called()

    def test_windows_partition_and_readonly_use_volume_calls(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)

        def volume_info(path, *_args):
            flags = _args[4]
            flags._obj.value = 0x00080000
            return 1

        kernel = unittest.mock.Mock()
        kernel.GetVolumeInformationW.side_effect = volume_info
        kernel.CreateFileW.return_value = 7
        kernel.CloseHandle.return_value = 1

        def ioctl(_handle, _code, _in, _in_len, buf, _out_len, _returned, _overlap):
            buf.raw = (1).to_bytes(4, "little") + bytes(140)
            return 1

        kernel.DeviceIoControl.side_effect = ioctl
        with patch("stick_health._host_os", return_value="windows"), patch(
            "stick_health.ctypes.WinDLL", return_value=kernel, create=True
        ):
            self.assertTrue(stick_health.volume_readonly(root))
            self.assertEqual(stick_health.partition_map_of(root), "guid")
            kernel.CreateFileW.assert_called()
            self.assertEqual(kernel.CreateFileW.call_args[0][1], 0)

        kernel.CreateFileW.side_effect = OSError("access denied")
        with patch("stick_health._host_os", return_value="windows"), patch(
            "stick_health.ctypes.WinDLL", return_value=kernel, create=True
        ):
            self.assertEqual(stick_health.partition_map_of(root), "unknown")
