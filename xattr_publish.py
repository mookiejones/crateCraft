"""Copy extended attributes onto a temp file before ``os.replace``.

``os.replace`` swaps the inode, so attributes on the destination are lost.
This module copies them onto the temporary file first. A failed copy is
named and the destination is left in place. A volume that cannot store
extended attributes still replaces the file.

macOS has no ``os.listxattr`` in this interpreter. The Darwin backend calls
libc. Linux uses ``os`` when those functions exist. Any other platform
copies nothing. Attribute bytes may contain NUL, so the Darwin calls pass
a pointer and a length.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

# Darwin xattr(2) option. Do not follow a shortcut.
_XATTR_NOFOLLOW = 0x0001
# The kernel adds this on new files. A remove that fails must not block a write
# to a file that never had it.
_KEEP_IF_STUCK = frozenset({"com.apple.provenance"})


class XattrCopyError(OSError):
    """One or more extended attributes could not be copied.

    The destination file is unchanged. ``str(exc)`` is the sentence a caller
    shows. It names every attribute that failed.

    Attributes:
        failed: Attribute names that could not be copied or removed.
        message: The same sentence as ``str(exc)``.
    """

    def __init__(self, failed: Sequence[str]) -> None:
        """Store the names and the sentence.

        Args:
            failed: Attribute names, in the order they failed.
        """
        self.failed = list(failed)
        message = (
            "Could not copy extended attributes: "
            + ", ".join(self.failed)
            + ". The file was left unchanged."
        )
        super().__init__(message)
        self.message = message


class _Backend(Protocol):
    """List, read, write, and remove extended attributes without following links."""

    def list_names(self, path: Path) -> list[str]:
        """Return attribute names on ``path``."""

    def get(self, path: Path, name: str) -> bytes:
        """Return the bytes stored for ``name``."""

    def set(self, path: Path, name: str, value: bytes) -> None:
        """Store ``value`` under ``name``, replacing a previous value."""

    def remove(self, path: Path, name: str) -> None:
        """Remove ``name`` from ``path``."""


def failure_sentence(error: XattrCopyError) -> str:
    """Return the sentence that names every failed attribute.

    Args:
        error: The refused copy.

    Returns:
        The sentence stored on ``error``.
    """
    return error.message


def copy_xattrs(src: str | Path, dst: str | Path, *, backend: _Backend | None = None) -> list[str]:
    """Copy every attribute from ``src`` onto ``dst``.

    A failure on one name does not stop the rest. ENOTSUP or EOPNOTSUPP
    from the list call means the volume has no attributes to copy.

    Args:
        src: File whose attributes are read.
        dst: File that receives them.
        backend: Attribute calls. The process default is used when omitted.

    Returns:
        Names that could not be read or written, in list order. Empty when
        every name was copied or the volume does not support attributes.

    Raises:
        OSError: The list call failed for a reason other than missing support.
    """
    source = Path(src)
    target = Path(dst)
    chosen = backend if backend is not None else default_backend()
    try:
        names = chosen.list_names(source)
    except OSError as exc:
        if _unsupported(exc):
            return []
        raise
    failed: list[str] = []
    for name in names:
        try:
            value = chosen.get(source, name)
        except OSError:
            failed.append(name)
            continue
        try:
            chosen.set(target, name, value)
        except OSError:
            failed.append(name)
    return failed


def replace_keeping_xattrs(
    temporary: str | Path,
    dest: str | Path,
    *,
    backend: _Backend | None = None,
) -> None:
    """Replace ``dest`` with ``temporary`` after copying ``dest`` attributes.

    A missing destination is replaced as it is. A shortcut is refused.
    When any named copy or removal fails, the destination stays and
    ``temporary`` stays. ``com.apple.provenance`` that cannot be removed
    from the temporary file does not refuse the replace.

    Args:
        temporary: File that becomes ``dest``.
        dest: File being replaced.
        backend: Attribute calls. The process default is used when omitted.

    Raises:
        OSError: ``dest`` or ``temporary`` is a shortcut, or the attribute
            list failed for a reason other than missing support. Errno is
            ELOOP for a shortcut.
        XattrCopyError: At least one attribute could not be copied or
            removed. ``dest`` was not replaced.
    """
    source = Path(temporary)
    target = Path(dest)
    if source.is_symlink() or target.is_symlink():
        raise OSError(errno.ELOOP, "Refusing to replace a shortcut", str(target))
    if not target.exists():
        os.replace(source, target)
        return
    chosen = backend if backend is not None else default_backend()
    try:
        names = chosen.list_names(target)
    except OSError as exc:
        if _unsupported(exc):
            os.replace(source, target)
            return
        raise
    failed = copy_xattrs(target, source, backend=chosen)
    try:
        present = chosen.list_names(source)
    except OSError as exc:
        if _unsupported(exc):
            present = []
        else:
            raise
    wanted = set(names)
    for extra in present:
        if extra in wanted:
            continue
        try:
            chosen.remove(source, extra)
        except OSError:
            if extra in _KEEP_IF_STUCK:
                continue
            failed.append(extra)
    if failed:
        raise XattrCopyError(failed)
    os.replace(source, target)


def default_backend() -> _Backend:
    """Return the attribute backend for this process.

    Darwin loads libc on first use. A failed load is raised. It is not
    replaced with a backend that would drop attributes.

    Returns:
        The cached backend.

    Raises:
        OSError: This is macOS and libc could not be loaded.
    """
    global _CACHED
    if _CACHED is None:
        if sys.platform == "darwin":
            _CACHED = _DarwinBackend()
        elif _os_xattr_available():
            _CACHED = _OsBackend()
        else:
            _CACHED = _EmptyBackend()
    return _CACHED


def _unsupported(exc: OSError) -> bool:
    """Return whether ``exc`` means this volume has no extended attributes.

    Args:
        exc: Error from a list call.

    Returns:
        True for ENOTSUP or EOPNOTSUPP.
    """
    err = exc.errno
    if err is None:
        return False
    codes: set[int] = set()
    for name in ("ENOTSUP", "EOPNOTSUPP"):
        value = getattr(errno, name, None)
        if isinstance(value, int):
            codes.add(value)
    return err in codes


def _os_xattr_available() -> bool:
    """Return whether ``os`` can list, read, write, and remove attributes.

    Returns:
        True when all four functions exist.
    """
    return all(hasattr(os, name) for name in ("listxattr", "getxattr", "setxattr", "removexattr"))


class _EmptyBackend:
    """Platform with no extended-attribute calls. List is empty."""

    def list_names(self, path: Path) -> list[str]:
        """Return no names.

        Args:
            path: Ignored.

        Returns:
            An empty list.
        """
        del path
        return []

    def get(self, path: Path, name: str) -> bytes:
        """Refuse a read. List never returns a name.

        Args:
            path: File.
            name: Attribute name.

        Raises:
            OSError: Always.
        """
        raise OSError(errno.EINVAL, "extended attributes are not available", str(path) + name)

    def set(self, path: Path, name: str, value: bytes) -> None:
        """Refuse a write. Nothing is listed to copy.

        Args:
            path: File.
            name: Attribute name.
            value: Ignored.

        Raises:
            OSError: Always.
        """
        del value
        raise OSError(errno.EINVAL, "extended attributes are not available", str(path) + name)

    def remove(self, path: Path, name: str) -> None:
        """Refuse a remove. Nothing is listed to drop.

        Args:
            path: File.
            name: Attribute name.

        Raises:
            OSError: Always.
        """
        raise OSError(errno.EINVAL, "extended attributes are not available", str(path) + name)


class _OsBackend:
    """``os`` attribute calls with ``follow_symlinks`` false.

    Used on Linux, where those functions exist. Not used on Darwin.
    """

    def list_names(self, path: Path) -> list[str]:
        """Return names from ``os.listxattr``.

        Args:
            path: File.

        Returns:
            Attribute names.
        """
        listed = os.listxattr(path, follow_symlinks=False)
        return [str(name) for name in listed]

    def get(self, path: Path, name: str) -> bytes:
        """Return bytes from ``os.getxattr``.

        Args:
            path: File.
            name: Attribute name.

        Returns:
            Attribute bytes.
        """
        value = os.getxattr(path, name, follow_symlinks=False)
        return bytes(value)

    def set(self, path: Path, name: str, value: bytes) -> None:
        """Store bytes with ``os.setxattr``.

        Args:
            path: File.
            name: Attribute name.
            value: Attribute bytes.
        """
        os.setxattr(path, name, value, follow_symlinks=False)

    def remove(self, path: Path, name: str) -> None:
        """Remove one name with ``os.removexattr``.

        Args:
            path: File.
            name: Attribute name.
        """
        os.removexattr(path, name, follow_symlinks=False)


class _DarwinBackend:
    """libc ``listxattr`` / ``getxattr`` / ``setxattr`` / ``removexattr``.

    Darwin takes a position argument that Linux does not. Values are passed
    as a pointer plus a length so a NUL inside FinderInfo is kept.
    """

    def __init__(self) -> None:
        """Load libc and bind the four calls.

        Raises:
            OSError: libc could not be loaded.
        """
        libname = ctypes.util.find_library("c")
        if not libname:
            raise OSError(errno.ENOENT, "libc is not available")
        self._lib = ctypes.CDLL(libname, use_errno=True)
        lib = self._lib
        lib.listxattr.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
        lib.listxattr.restype = ctypes.c_ssize_t
        lib.getxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        lib.getxattr.restype = ctypes.c_ssize_t
        lib.setxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        lib.setxattr.restype = ctypes.c_int
        lib.removexattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        lib.removexattr.restype = ctypes.c_int

    def list_names(self, path: Path) -> list[str]:
        """Return NUL-separated names from ``listxattr``.

        Args:
            path: File. A shortcut is not followed.

        Returns:
            Attribute names.

        Raises:
            OSError: The call failed.
        """
        encoded = os.fsencode(path)
        size = self._call_size(self._lib.listxattr, encoded, None, 0, _XATTR_NOFOLLOW, str(path))
        if size == 0:
            return []
        buf = ctypes.create_string_buffer(size)
        got = self._call_size(
            self._lib.listxattr,
            encoded,
            ctypes.cast(buf, ctypes.c_void_p),
            size,
            _XATTR_NOFOLLOW,
            str(path),
        )
        names: list[str] = []
        for part in buf.raw[:got].split(b"\x00"):
            if part:
                names.append(part.decode("utf-8", "surrogateescape"))
        return names

    def get(self, path: Path, name: str) -> bytes:
        """Return one attribute value.

        Args:
            path: File. A shortcut is not followed.
            name: Attribute name.

        Returns:
            The stored bytes, including any interior NUL.

        Raises:
            OSError: The call failed.
        """
        encoded = os.fsencode(path)
        named = name.encode("utf-8", "surrogateescape")
        size = self._call_size(
            self._lib.getxattr, encoded, named, None, 0, 0, _XATTR_NOFOLLOW, name
        )
        if size == 0:
            return b""
        buf = ctypes.create_string_buffer(size)
        got = self._call_size(
            self._lib.getxattr,
            encoded,
            named,
            ctypes.cast(buf, ctypes.c_void_p),
            size,
            0,
            _XATTR_NOFOLLOW,
            name,
        )
        return buf.raw[:got]

    def set(self, path: Path, name: str, value: bytes) -> None:
        """Store one attribute value, replacing a previous value.

        Args:
            path: File. A shortcut is not followed.
            name: Attribute name.
            value: Attribute bytes.

        Raises:
            OSError: The call failed.
        """
        encoded = os.fsencode(path)
        named = name.encode("utf-8", "surrogateescape")
        if value:
            blob = (ctypes.c_char * len(value)).from_buffer_copy(value)
            pointer: ctypes.c_void_p | None = ctypes.cast(blob, ctypes.c_void_p)
        else:
            blob = None
            pointer = None
        ctypes.set_errno(0)
        rc = self._lib.setxattr(encoded, named, pointer, len(value), 0, _XATTR_NOFOLLOW)
        del blob
        if rc != 0:
            _raise_errno(name)

    def remove(self, path: Path, name: str) -> None:
        """Remove one attribute.

        Args:
            path: File. A shortcut is not followed.
            name: Attribute name.

        Raises:
            OSError: The call failed.
        """
        encoded = os.fsencode(path)
        named = name.encode("utf-8", "surrogateescape")
        ctypes.set_errno(0)
        rc = self._lib.removexattr(encoded, named, _XATTR_NOFOLLOW)
        if rc != 0:
            _raise_errno(name)

    def _call_size(self, func: object, *args: object) -> int:
        """Call a size-returning libc function and raise on failure.

        Args:
            func: ``listxattr`` or ``getxattr``.
            *args: Arguments, with the path or name for the error last.

        Returns:
            The non-negative size.

        Raises:
            OSError: The call returned a negative size.
        """
        label = str(args[-1])
        ctypes.set_errno(0)
        size = func(*args[:-1])  # type: ignore[operator]
        if size < 0:
            _raise_errno(label)
        return int(size)


def _raise_errno(label: str) -> None:
    """Raise ``OSError`` from the current errno.

    Args:
        label: Path or attribute name.

    Raises:
        OSError: Always.
    """
    err = ctypes.get_errno()
    if not err:
        err = errno.EIO
    raise OSError(err, os.strerror(err), label)


_CACHED: _Backend | None = None
