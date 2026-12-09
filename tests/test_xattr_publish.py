"""Extended attributes survive a temp-file replace, or the replace is refused.

A failed copy names every attribute and leaves the destination bytes
alone. A volume that cannot store attributes still replaces the file.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import xattr_publish
from xattr_publish import XattrCopyError, copy_xattrs, failure_sentence, replace_keeping_xattrs


_ENOTSUP = getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)


class FakeBackend:
    """In-memory attributes keyed by path, not by inode.

    ``os.replace`` does not move these entries. A test reads the temp path
    after a refused replace, and the same key after a successful one.
    """

    def __init__(self) -> None:
        """Start with an empty store."""
        self.store: dict[str, dict[str, bytes]] = {}
        self.fail_set: set[str] = set()
        self.fail_remove: set[str] = set()
        self.list_error: OSError | None = None
        self.attempts: list[str] = []

    def list_names(self, path: Path) -> list[str]:
        """Return names stored for ``path``.

        Args:
            path: File whose names are listed.

        Returns:
            Names in insertion order.

        Raises:
            OSError: When ``list_error`` is set.
        """
        if self.list_error is not None:
            raise self.list_error
        return list(self.store.get(str(Path(path)), {}))

    def get(self, path: Path, name: str) -> bytes:
        """Return one stored value.

        Args:
            path: File that holds the attribute.
            name: Attribute name.

        Returns:
            The stored bytes.
        """
        return self.store[str(Path(path))][name]

    def set(self, path: Path, name: str, value: bytes) -> None:
        """Record an attempt, then store ``value`` unless this name fails.

        Args:
            path: File that receives the attribute.
            name: Attribute name.
            value: Attribute bytes.

        Raises:
            OSError: When ``name`` is in ``fail_set``. The attempt is still recorded.
        """
        self.attempts.append(name)
        if name in self.fail_set:
            raise OSError(errno.EIO, "set failed")
        self.store.setdefault(str(Path(path)), {})[name] = bytes(value)

    def remove(self, path: Path, name: str) -> None:
        """Drop one name unless this remove is set to fail.

        Args:
            path: File that holds the attribute.
            name: Attribute name.

        Raises:
            OSError: When ``name`` is in ``fail_remove``.
        """
        if name in self.fail_remove:
            raise OSError(errno.EIO, "remove failed")
        self.store.get(str(Path(path)), {}).pop(name, None)


class CopyXattrsTests(unittest.TestCase):
    """``copy_xattrs`` tries every name and reports each failure."""

    def test_one_failed_set_still_copies_the_others(self) -> None:
        """The second of three sets fails. All three are attempted.

        Returns:
            None. The test fails if a later name is skipped or a successful
            name is missing from the destination store.
        """
        backend = FakeBackend()
        source = Path("source")
        dest = Path("dest")
        backend.store[str(source)] = {
            "com.apple.quarantine": b"q",
            "com.apple.FinderInfo": b"f",
            "com.apple.metadata:kMDItemWhereFroms": b"m",
        }
        backend.fail_set.add("com.apple.FinderInfo")
        failed = copy_xattrs(source, dest, backend=backend)
        self.assertEqual(failed, ["com.apple.FinderInfo"])
        self.assertEqual(
            backend.attempts,
            [
                "com.apple.quarantine",
                "com.apple.FinderInfo",
                "com.apple.metadata:kMDItemWhereFroms",
            ],
        )
        self.assertEqual(backend.store[str(dest)]["com.apple.quarantine"], b"q")
        self.assertNotIn("com.apple.FinderInfo", backend.store[str(dest)])
        self.assertEqual(backend.store[str(dest)]["com.apple.metadata:kMDItemWhereFroms"], b"m")

    def test_unsupported_list_copies_nothing(self) -> None:
        """ENOTSUP on list is an empty copy, not a failure.

        Returns:
            None. The test fails if the call raises or reports a name.
        """
        backend = FakeBackend()
        backend.list_error = OSError(_ENOTSUP, "Operation not supported")
        self.assertEqual(copy_xattrs(Path("source"), Path("dest"), backend=backend), [])

    def test_list_io_error_is_not_an_empty_copy(self) -> None:
        """EIO on list raises. It is not treated as a file with no attributes.

        Returns:
            None. The test fails if the call returns a list.
        """
        backend = FakeBackend()
        backend.list_error = OSError(errno.EIO, "Input/output error")
        with self.assertRaises(OSError) as caught:
            copy_xattrs(Path("source"), Path("dest"), backend=backend)
        self.assertEqual(caught.exception.errno, errno.EIO)
        self.assertNotIsInstance(caught.exception, XattrCopyError)


class ReplaceKeepingXattrsTests(unittest.TestCase):
    """``replace_keeping_xattrs`` refuses the replace when a copy fails."""

    def test_failed_copy_leaves_the_destination(self) -> None:
        """A failed FinderInfo copy does not replace the file.

        Returns:
            None. The test fails if the destination bytes change, the temp
            disappears, or a later attribute is not attempted.
        """
        backend = FakeBackend()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dest = root / "track.mp3"
            temp = root / "track.mp3.tmp"
            dest.write_bytes(b"old-audio")
            temp.write_bytes(b"new-audio")
            backend.store[str(dest)] = {
                "com.apple.quarantine": b"q",
                "com.apple.FinderInfo": b"color",
                "com.apple.metadata:kMDItemWhereFroms": b"m",
            }
            backend.fail_set.add("com.apple.FinderInfo")
            with self.assertRaises(XattrCopyError) as caught:
                replace_keeping_xattrs(temp, dest, backend=backend)
            self.assertEqual(caught.exception.failed, ["com.apple.FinderInfo"])
            self.assertIn("com.apple.FinderInfo", str(caught.exception))
            self.assertEqual(str(caught.exception), failure_sentence(caught.exception))
            self.assertEqual(dest.read_bytes(), b"old-audio")
            self.assertTrue(temp.is_file())
            self.assertEqual(backend.store[str(temp)]["com.apple.quarantine"], b"q")
            self.assertEqual(backend.store[str(temp)]["com.apple.metadata:kMDItemWhereFroms"], b"m")

    def test_two_failed_names_are_both_reported(self) -> None:
        """Quarantine and FinderInfo both fail. The sentence names both.

        Returns:
            None. The test fails if either name is missing or the file is replaced.
        """
        backend = FakeBackend()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dest = root / "track.mp3"
            temp = root / "track.mp3.tmp"
            dest.write_bytes(b"old-audio")
            temp.write_bytes(b"new-audio")
            backend.store[str(dest)] = {
                "com.apple.quarantine": b"q",
                "com.apple.FinderInfo": b"color",
            }
            backend.fail_set.update({"com.apple.quarantine", "com.apple.FinderInfo"})
            with self.assertRaises(XattrCopyError) as caught:
                replace_keeping_xattrs(temp, dest, backend=backend)
            self.assertEqual(
                caught.exception.failed,
                ["com.apple.quarantine", "com.apple.FinderInfo"],
            )
            text = failure_sentence(caught.exception)
            self.assertIn("com.apple.quarantine", text)
            self.assertIn("com.apple.FinderInfo", text)
            self.assertEqual(dest.read_bytes(), b"old-audio")

    def test_unsupported_volume_still_replaces(self) -> None:
        """ENOTSUP on list still publishes the temp bytes.

        Returns:
            None. The test fails if the destination keeps the old bytes.
        """
        backend = FakeBackend()
        backend.list_error = OSError(_ENOTSUP, "Operation not supported")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dest = root / "track.mp3"
            temp = root / "track.mp3.tmp"
            dest.write_bytes(b"old-audio")
            temp.write_bytes(b"new-audio")
            replace_keeping_xattrs(temp, dest, backend=backend)
            self.assertEqual(dest.read_bytes(), b"new-audio")
            self.assertFalse(temp.exists())

    def test_list_io_error_does_not_replace(self) -> None:
        """EIO on list leaves the destination bytes alone.

        Returns:
            None. The test fails if the file is replaced or the error is a copy error.
        """
        backend = FakeBackend()
        backend.list_error = OSError(errno.EIO, "Input/output error")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dest = root / "track.mp3"
            temp = root / "track.mp3.tmp"
            dest.write_bytes(b"old-audio")
            temp.write_bytes(b"new-audio")
            with self.assertRaises(OSError) as caught:
                replace_keeping_xattrs(temp, dest, backend=backend)
            self.assertEqual(caught.exception.errno, errno.EIO)
            self.assertNotIsInstance(caught.exception, XattrCopyError)
            self.assertEqual(dest.read_bytes(), b"old-audio")
            self.assertTrue(temp.is_file())

    def test_symlink_destination_is_not_replaced(self) -> None:
        """A shortcut destination raises ELOOP and stays a shortcut.

        Returns:
            None. The test fails if the link becomes a regular file.
        """
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "real.mp3"
            link = root / "link.mp3"
            temp = root / "link.mp3.tmp"
            target.write_bytes(b"old-audio")
            temp.write_bytes(b"new-audio")
            try:
                link.symlink_to(target)
            except OSError:
                self.skipTest("this OS cannot make a symlink")
            backend = FakeBackend()
            backend.store[str(link)] = {"com.apple.quarantine": b"q"}
            with self.assertRaises(OSError) as caught:
                replace_keeping_xattrs(temp, link, backend=backend)
            self.assertEqual(caught.exception.errno, errno.ELOOP)
            self.assertTrue(link.is_symlink())
            self.assertEqual(target.read_bytes(), b"old-audio")
            self.assertEqual(temp.read_bytes(), b"new-audio")
            self.assertEqual(backend.attempts, [])

    def test_missing_destination_replaces(self) -> None:
        """A new file has no attributes to copy.

        Returns:
            None. The test fails if the temp remains or the bytes are not published.
        """
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dest = root / "new.mp3"
            temp = root / "new.mp3.tmp"
            temp.write_bytes(b"new-audio")
            replace_keeping_xattrs(temp, dest, backend=FakeBackend())
            self.assertEqual(dest.read_bytes(), b"new-audio")
            self.assertFalse(temp.exists())

    def test_healthy_replace_copies_every_name(self) -> None:
        """Every destination attribute is stored on the temp, then the bytes move.

        Returns:
            None. The test fails if a name is missing from the temp store.
        """
        backend = FakeBackend()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dest = root / "track.mp3"
            temp = root / "track.mp3.tmp"
            dest.write_bytes(b"old-audio")
            temp.write_bytes(b"new-audio")
            backend.store[str(dest)] = {
                "com.apple.quarantine": b"q",
                "com.apple.FinderInfo": bytes(32),
                "com.apple.metadata:kMDItemWhereFroms": b"from",
            }
            replace_keeping_xattrs(temp, dest, backend=backend)
            self.assertEqual(dest.read_bytes(), b"new-audio")
            self.assertFalse(temp.exists())
            copied = backend.store[str(temp)]
            self.assertEqual(copied["com.apple.quarantine"], b"q")
            self.assertEqual(copied["com.apple.FinderInfo"], bytes(32))
            self.assertEqual(copied["com.apple.metadata:kMDItemWhereFroms"], b"from")

    def test_stuck_provenance_does_not_block_the_replace(self) -> None:
        """A provenance attribute the system will not remove still allows the replace.

        Returns:
            None. The test fails if the destination bytes stay old.
        """
        backend = FakeBackend()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dest = root / "track.mp3"
            temp = root / "track.mp3.tmp"
            dest.write_bytes(b"old-audio")
            temp.write_bytes(b"new-audio")
            backend.store[str(dest)] = {"com.apple.quarantine": b"q"}
            backend.store[str(temp)] = {"com.apple.provenance": b"sys"}
            backend.fail_remove.add("com.apple.provenance")
            replace_keeping_xattrs(temp, dest, backend=backend)
            self.assertEqual(dest.read_bytes(), b"new-audio")
            self.assertEqual(backend.store[str(temp)]["com.apple.quarantine"], b"q")
            self.assertEqual(backend.store[str(temp)]["com.apple.provenance"], b"sys")

    def test_other_extra_that_cannot_be_removed_refuses_the_replace(self) -> None:
        """An extra other than provenance that cannot be removed blocks the replace.

        Returns:
            None. The test fails if the destination bytes change or the name is omitted.
        """
        backend = FakeBackend()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dest = root / "track.mp3"
            temp = root / "track.mp3.tmp"
            dest.write_bytes(b"old-audio")
            temp.write_bytes(b"new-audio")
            backend.store[str(dest)] = {"com.apple.quarantine": b"q"}
            backend.store[str(temp)] = {"com.apple.metadata:kMDItemWhereFroms": b"x"}
            backend.fail_remove.add("com.apple.metadata:kMDItemWhereFroms")
            with self.assertRaises(XattrCopyError) as caught:
                replace_keeping_xattrs(temp, dest, backend=backend)
            self.assertIn("com.apple.metadata:kMDItemWhereFroms", caught.exception.failed)
            self.assertEqual(dest.read_bytes(), b"old-audio")
            self.assertTrue(temp.is_file())


class WriterSentenceTests(unittest.TestCase):
    """Callers show the attribute names. A generic sentence hides the failure."""

    def test_write_text_fields_names_every_failed_attribute(self) -> None:
        """Tag text that cannot copy attributes names both and leaves the bytes.

        Returns:
            None. The test fails if the message is the generic tag failure
            or the file bytes change.
        """
        from tags import TAG_WRITE_FAILED, TagWriteError, write_text_fields
        from tests.test_tags import _mp3_with_geob

        error = XattrCopyError(["com.apple.quarantine", "com.apple.FinderInfo"])
        with tempfile.TemporaryDirectory() as folder:
            path = _mp3_with_geob(Path(folder) / "a.mp3")
            before = path.read_bytes()
            with mock.patch(
                "tags.xattr_publish.replace_keeping_xattrs",
                side_effect=error,
            ):
                with self.assertRaises(TagWriteError) as caught:
                    write_text_fields(path, {"genre": "Hip Hop"})
            self.assertEqual(caught.exception.message, failure_sentence(error))
            self.assertNotEqual(caught.exception.message, TAG_WRITE_FAILED)
            self.assertIn("com.apple.quarantine", caught.exception.message)
            self.assertIn("com.apple.FinderInfo", caught.exception.message)
            self.assertEqual(path.read_bytes(), before)

    def test_restore_frames_names_the_attribute_and_keeps_the_file(self) -> None:
        """A frame restore that cannot copy attributes names the attribute.

        Returns:
            None. The test fails if the file bytes change or the name is omitted.
        """
        import snapshot_frames
        from tests.test_tags import _mp3_with_geob

        error = XattrCopyError(["com.apple.quarantine"])
        with tempfile.TemporaryDirectory() as folder:
            path = _mp3_with_geob(Path(folder) / "a.mp3")
            before = path.read_bytes()
            with mock.patch(
                "snapshot_frames.xattr_publish.replace_keeping_xattrs",
                side_effect=error,
            ):
                with self.assertRaises(snapshot_frames.FrameRewriteError) as caught:
                    snapshot_frames.restore_stored_frames(path, {})
            self.assertIn("com.apple.quarantine", caught.exception.message)
            self.assertEqual(path.read_bytes(), before)

    def test_drive_crate_names_the_attribute_and_leaves_the_crate(self) -> None:
        """A drive crate replace that cannot copy attributes names the attribute.

        Returns:
            None. The test fails if the crate is published or the warning omits the name.
        """
        from drive_crates import sync_volume
        from tests.test_drive_crates import _volume

        error = XattrCopyError(["com.apple.FinderInfo"])
        with tempfile.TemporaryDirectory() as config, tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            serato = root / "_Serato_"
            serato.mkdir()
            database = serato / "database V2"
            original = b"vrsn-ok"
            database.write_bytes(original)
            with mock.patch.dict(os.environ, {"CRATECRAFT_CONFIG_DIR": config}):
                with mock.patch(
                    "drive_crates.xattr_publish.replace_keeping_xattrs",
                    side_effect=error,
                ):
                    result = sync_volume(
                        _volume(root),
                        [str(root / "Music" / "a.mp3")],
                        "House",
                        add=True,
                        overwrite=False,
                    )
            crate = serato / "Subcrates" / "House.crate"
            self.assertEqual(result.status, "failed")
            self.assertIn("com.apple.FinderInfo", result.detail)
            self.assertIn("could not be updated", result.detail)
            self.assertIn("left as it was", result.detail)
            self.assertFalse(crate.exists())
            self.assertEqual(database.read_bytes(), original)
            self.assertFalse((serato / "Subcrates" / "House.crate.cratecraft-tmp").exists())

    def test_stems_crate_names_the_attribute(self) -> None:
        """A Stems crate replace that cannot copy attributes names the attribute.

        Returns:
            None. The test fails if the crate bytes change or the temp file remains.
        """
        import stems
        from library import LibraryError

        error = XattrCopyError(["com.apple.quarantine"])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Stems.crate"
            path.write_bytes(b"old")
            edit = stems.CrateEdit(path, b"new")
            with mock.patch(
                "stems.xattr_publish.replace_keeping_xattrs",
                side_effect=error,
            ):
                with self.assertRaises(LibraryError) as caught:
                    stems.write_crate(edit)
            self.assertIn("com.apple.quarantine", caught.exception.message)
            self.assertEqual(path.read_bytes(), b"old")
            self.assertFalse(path.with_name(path.name + ".cratecraft-tmp").exists())

    def test_portable_smart_names_the_attribute(self) -> None:
        """A smart-crate file replace names the attribute instead of a generic sentence.

        Returns:
            None. The test fails if the message is the generic drive sentence
            or the file bytes change.
        """
        import portable_smart
        from library import LibraryError

        error = XattrCopyError(["com.apple.quarantine"])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "House.scrate"
            path.write_bytes(b"old")
            with mock.patch(
                "drive_crates.xattr_publish.replace_keeping_xattrs",
                side_effect=error,
            ):
                with self.assertRaises(LibraryError) as caught:
                    portable_smart._write_file(path, b"new", root, False)
            self.assertIn("com.apple.quarantine", caught.exception.message)
            self.assertNotEqual(caught.exception.message, portable_smart.DRIVE_NOT_WRITTEN)
            self.assertEqual(path.read_bytes(), b"old")
            self.assertFalse(path.with_suffix(path.suffix + ".cratecraft-tmp").exists())


@unittest.skipUnless(sys.platform == "darwin" and Path("/usr/bin/xattr").is_file(), "needs macOS xattr")
class DarwinRoundTripTests(unittest.TestCase):
    """``xattr -px`` matches after a real tag write on macOS."""

    def test_quarantine_color_and_metadata_survive_text_write(self) -> None:
        """Quarantine, a Finder color, and a metadata attribute match after the write.

        The audio payload at the end of the file stays the synthetic MP3 frames.

        Returns:
            None. The test fails if a required attribute value changes or the
            audio tail is rewritten.
        """
        from tags import write_text_fields
        from tests.test_tags import AUDIO, _mp3_with_geob

        with tempfile.TemporaryDirectory() as folder:
            path = _mp3_with_geob(Path(folder) / "a.mp3")
            subprocess.run(
                ["/usr/bin/xattr", "-w", "com.apple.quarantine", "0083;00000000;Safari;TEST", str(path)],
                check=True,
            )
            info = bytearray(32)
            info[9] = 0x0C
            subprocess.run(
                ["/usr/bin/xattr", "-wx", "com.apple.FinderInfo", info.hex(), str(path)],
                check=True,
            )
            subprocess.run(
                [
                    "/usr/bin/xattr",
                    "-wx",
                    "com.apple.metadata:kMDItemWhereFroms",
                    b"bplist00test".hex(),
                    str(path),
                ],
                check=True,
            )
            before = _xattr_dump(path)
            write_text_fields(path, {"genre": "Hip Hop"})
            after = _xattr_dump(path)
            required = {
                "com.apple.quarantine",
                "com.apple.FinderInfo",
                "com.apple.metadata:kMDItemWhereFroms",
            }
            self.assertTrue(required <= before.keys())
            for name in required:
                self.assertEqual(after[name], before[name])
            extra = set(after) - set(before)
            self.assertTrue(extra <= {"com.apple.provenance"})
            if "com.apple.provenance" in before and "com.apple.provenance" in after:
                self.assertEqual(after["com.apple.provenance"], before["com.apple.provenance"])
            self.assertTrue(path.read_bytes().endswith(AUDIO))


def _xattr_dump(path: Path) -> dict[str, str]:
    """Return each attribute as hex from ``xattr -px``, whitespace removed.

    Args:
        path: File to list.

    Returns:
        Attribute name to hex text.
    """
    listed = subprocess.run(
        ["/usr/bin/xattr", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    dump: dict[str, str] = {}
    for name in listed.stdout.splitlines():
        if not name:
            continue
        shown = subprocess.run(
            ["/usr/bin/xattr", "-px", name, str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
        dump[name] = "".join(shown.stdout.split())
    return dump


if __name__ == "__main__":
    unittest.main()
