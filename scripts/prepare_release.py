#!/usr/bin/env python3
"""Draft the next release version and notes. Do not publish.

Reads git tags and commit subjects. Writes a markdown draft, or prints
it. Does not create a git tag or a GitHub Release. Publish stays the
human step that pushes ``vMAJOR.MINOR.PATCH`` and runs release.yml.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ISSUE_TITLE = "Next release"
FINAL_TAG_RE = re.compile(r"^v([0-9]+)\.([0-9]+)\.([0-9]+)$")


@dataclass(frozen=True)
class PreparePlan:
    """The next final tag and the commit subjects since the last one."""

    base_tag: str
    next_tag: str
    subjects: tuple[str, ...]
    changed_paths: tuple[str, ...] | None = ()


def parse_final_tag(tag: str) -> tuple[int, int, int] | None:
    """Return the version triple of a final ``vMAJOR.MINOR.PATCH`` tag.

    Args:
        tag: Git tag text, possibly with a trailing newline.

    Returns:
        ``(major, minor, patch)`` for a final tag. ``None`` for a
        prerelease, an empty string, or any other shape.
    """
    match = FINAL_TAG_RE.fullmatch(tag.strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def latest_final_tag(tags: list[str]) -> str | None:
    """Return the highest final tag from ``tags``.

    Compares numeric triples so ``v1.10.0`` sorts after ``v1.9.0``.
    Prerelease tags such as ``v1.2.3-rc1`` are ignored.

    Args:
        tags: Tag names from ``git tag --list``.

    Returns:
        The latest final tag, or ``None`` when none of the names is a
        final version.
    """
    ranked: list[tuple[tuple[int, int, int], str]] = []
    for tag in tags:
        parsed = parse_final_tag(tag)
        if parsed is not None:
            ranked.append((parsed, f"v{parsed[0]}.{parsed[1]}.{parsed[2]}"))
    if not ranked:
        return None
    ranked.sort()
    return ranked[-1][1]


def next_patch_tag(tag: str) -> str:
    """Return the next patch tag after a final version.

    Args:
        tag: A final ``vMAJOR.MINOR.PATCH`` tag.

    Returns:
        ``vMAJOR.MINOR.(PATCH+1)``.

    Raises:
        ValueError: If ``tag`` is not a final version tag.
    """
    parsed = parse_final_tag(tag)
    if parsed is None:
        raise ValueError(f"not a final vMAJOR.MINOR.PATCH tag: {tag!r}")
    major, minor, patch = parsed
    return f"v{major}.{minor}.{patch + 1}"


def _run_git(args: list[str], cwd: Path) -> str:
    """Run a read-only git command and return stdout.

    Args:
        args: Git arguments after ``git``. Must start with ``tag`` or
            ``log``.
        cwd: Repository directory.

    Returns:
        Standard output with trailing whitespace stripped.

    Raises:
        SystemExit: If ``args`` is not a read of tags or log, or git
            exits non-zero.
    """
    if not args or args[0] not in ("tag", "log"):
        raise SystemExit(f"prepare_release only reads git tag or git log, got {args!r}")
    if args[0] == "tag" and args[1:] != ["--list", "v*"]:
        raise SystemExit(f"prepare_release only lists tags, got {args!r}")
    if args[0] == "log" and (len(args) < 2 or args[1].startswith("-")):
        raise SystemExit(f"prepare_release git log needs a revision range, got {args!r}")
    completed = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if completed.returncode != 0:
        err = completed.stderr.strip() or completed.stdout.strip() or "git failed"
        raise SystemExit(err)
    return completed.stdout.strip()


def git_tags(cwd: Path) -> list[str]:
    """List ``v*`` tags in ``cwd``.

    Args:
        cwd: Git repository root.

    Returns:
        Tag names, one per line. An empty repository yields ``[]``.

    Raises:
        SystemExit: If git cannot list tags.
    """
    output = _run_git(["tag", "--list", "v*"], cwd)
    if not output:
        return []
    return [line.strip() for line in output.splitlines() if line.strip()]


def git_subjects(cwd: Path, since_tag: str) -> list[str]:
    """Return non-merge commit subjects after ``since_tag``.

    Args:
        cwd: Git repository root.
        since_tag: Exclusive starting tag.

    Returns:
        Subject lines in git log order, empty lines dropped.

    Raises:
        SystemExit: If git cannot read the log.
    """
    output = _run_git(
        ["log", f"{since_tag}..HEAD", "--no-merges", "--format=%s"],
        cwd,
    )
    if not output:
        return []
    return [line.strip() for line in output.splitlines() if line.strip()]


# Writers that can change crates or audio. Settings JSON, temp probes, and
# caches are not in this list. Order is the order of the safety line.
# Each path is the repo-relative module named in write_policy.py.
CRATE_AUDIO_CHANGES: tuple[tuple[str, str], ...] = (
    ("library.py", "the Serato library database"),
    ("files.py", "audio file names and locations"),
    ("tags.py", "tags, covers, and cue data inside audio files"),
    ("snapshot_frames.py", "cues and beatgrids inside audio files"),
    ("drive_crates.py", "crates on a removable drive"),
    ("portable_smart.py", "smart crates on a stick"),
    ("stems.py", "the Stems crate"),
    ("stick_masters.py", "lossless audio copies on a stick"),
    ("music_mirror.py", "copied audio files"),
    ("laptop_sync.py", "copied audio files on the backup"),
    ("lan_stage.py", "staged audio files"),
    ("stick_backup.py", "a stick backup"),
    ("drive_roles.py", "files copied onto a gig or backup drive"),
)
NOTHING_CHANGES = "Nothing in this build changes your crates or audio."
UNCHECKED_CHANGES = (
    "This build could not list changed files, so it does not claim "
    "your crates and audio are unchanged."
)


def final_tags_ascending(tags: list[str]) -> list[str]:
    """Return final version tags from lowest to highest.

    Args:
        tags: Tag names from ``git tag --list``.

    Returns:
        Final ``vMAJOR.MINOR.PATCH`` names. Prerelease tags are dropped.
        A repeated triple is kept once.
    """
    ranked: dict[tuple[int, int, int], str] = {}
    for tag in tags:
        parsed = parse_final_tag(tag)
        if parsed is not None:
            ranked[parsed] = f"v{parsed[0]}.{parsed[1]}.{parsed[2]}"
    return [ranked[key] for key in sorted(ranked)]


def decoration_has_tag(decoration: str, tag: str) -> bool:
    """Return whether ``decoration`` names ``tag`` as a git tag.

    Args:
        decoration: ``git log -1 --format=%D`` text for HEAD.
        tag: A final version tag, such as ``v1.2.0``.

    Returns:
        True when a comma-separated piece is exactly ``tag: v1.2.0``.
    """
    needle = f"tag: {tag}"
    return any(part.strip() == needle for part in decoration.split(","))


def safety_since_tag(tags: list[str], head_decoration: str) -> str | None:
    """Return the exclusive base tag for the data-safety line.

    Prepare time on ``main`` uses the latest final tag, because HEAD is
    not that tag. Publish time checks out the new tag, so HEAD is the
    latest final tag and the previous final tag is the base. A range of
    ``latest..HEAD`` is empty on the tag that was just created.

    Args:
        tags: Tag names from the repository.
        head_decoration: Decoration line for HEAD.

    Returns:
        The tag that starts the range, or ``None`` when no final tag
        exists or HEAD is the only final tag. ``None`` must not become
        a claim that nothing changed.
    """
    finals = final_tags_ascending(tags)
    if not finals:
        return None
    latest = finals[-1]
    if decoration_has_tag(head_decoration, latest):
        if len(finals) < 2:
            return None
        return finals[-2]
    return latest


def data_safety_line(paths: tuple[str, ...] | None) -> str:
    """Return the one-line data-safety statement for ``paths``.

    Args:
        paths: Repo-relative files changed in the release range. ``None``
            means the range could not be listed. An empty tuple means
            the range was listed and no crate or audio writer changed.

    Returns:
        ``NOTHING_CHANGES`` when the listed paths miss
        :data:`CRATE_AUDIO_CHANGES`. One sentence naming those writers
        when any of them changed. :data:`UNCHECKED_CHANGES` when
        ``paths`` is ``None``.
    """
    if paths is None:
        return UNCHECKED_CHANGES
    normalized = {path.replace("\\", "/") for path in paths}
    phrases: list[str] = []
    seen: set[str] = set()
    for module, phrase in CRATE_AUDIO_CHANGES:
        if module in normalized and phrase not in seen:
            seen.add(phrase)
            phrases.append(phrase)
    if not phrases:
        return NOTHING_CHANGES
    return "This build changes " + "; ".join(phrases) + "."


def git_changed_paths(cwd: Path, since_tag: str) -> tuple[str, ...]:
    """Return files changed after ``since_tag``, in first-seen order.

    Args:
        cwd: Git repository root.
        since_tag: Exclusive starting tag.

    Returns:
        Repo-relative paths. A path is listed once. An empty range
        returns an empty tuple, which is a completed check.

    Raises:
        SystemExit: If git cannot read the log.
    """
    output = _run_git(
        ["log", f"{since_tag}..HEAD", "--name-only", "--pretty=format:"],
        cwd,
    )
    seen: list[str] = []
    found: set[str] = set()
    for line in output.splitlines():
        path = line.strip().replace("\\", "/")
        if path and path not in found:
            found.add(path)
            seen.append(path)
    return tuple(seen)


def head_decoration(cwd: Path) -> str:
    """Return the decoration line for HEAD.

    Args:
        cwd: Git repository root.

    Returns:
        ``git log HEAD -1 --format=%D`` text. The revision comes before
        the format flag so the read-only git guard accepts it.

    Raises:
        SystemExit: If git cannot read HEAD.
    """
    return _run_git(["log", "HEAD", "-1", "--format=%D"], cwd)


def safety_line_for(cwd: Path) -> str:
    """Return the data-safety line for the checkout at ``cwd``.

    Args:
        cwd: Git repository root.

    Returns:
        The one line for this HEAD. A missing base tag returns the
        unchecked sentence.

    Raises:
        SystemExit: If a git read fails.
    """
    since = safety_since_tag(git_tags(cwd), head_decoration(cwd))
    if since is None:
        return data_safety_line(None)
    return data_safety_line(git_changed_paths(cwd, since))


def plan_release(tags: list[str], subjects: list[str]) -> PreparePlan | None:
    """Build a prepare plan, or skip when there is nothing to ship.

    Args:
        tags: Tag names from the repository.
        subjects: Commit subjects after the latest final tag.

    Returns:
        A plan with the next patch tag when a final tag exists and
        ``subjects`` is not empty. ``None`` when there is no final tag
        (no historical backfill) or nothing has landed since that tag.
    """
    base = latest_final_tag(tags)
    if base is None:
        return None
    if not subjects:
        return None
    return PreparePlan(
        base_tag=base,
        next_tag=next_patch_tag(base),
        subjects=tuple(subjects),
    )


def render_notes(plan: PreparePlan) -> str:
    """Return markdown notes for ``plan``.

    Args:
        plan: Next tag and the subjects to list.

    Returns:
        A draft that names the next tag, lists the subjects, and says
        publish is a human tag push. The text is not a git command.
    """
    changes = "\n".join(f"- {subject}" for subject in plan.subjects)
    return (
        f"# {ISSUE_TITLE}: {plan.next_tag}\n"
        "\n"
        f"Prepared from `{plan.base_tag}`. This draft does not create a "
        "tag or a GitHub Release.\n"
        "\n"
        "## Changes\n"
        "\n"
        f"{changes}\n"
        "\n"
        "## Publish\n"
        "\n"
        f"When Charles (@mookiejones) is ready, create and push tag "
        f"`{plan.next_tag}` from `main`. That is the only publish step. "
        "It runs `.github/workflows/release.yml` (macOS arm64, macOS x64, "
        "Windows zip and installer). `workflow_dispatch` on Release still "
        "builds artifacts only. A push to `main` does not publish.\n"
        "\n"
        "GitHub does not run workflows from tags created by `GITHUB_TOKEN` "
        "in another workflow. Preparation never creates that tag.\n"
        "\n"
        f"{data_safety_line(plan.changed_paths)}\n"
    )


def prepare(cwd: Path) -> PreparePlan | None:
    """Read git in ``cwd`` and return a plan when a release can be drafted.

    Args:
        cwd: Git repository root.

    Returns:
        A :class:`PreparePlan`, or ``None`` to skip.

    Raises:
        SystemExit: If a git read fails.
    """
    tags = git_tags(cwd)
    base = latest_final_tag(tags)
    if base is None:
        return None
    plan = plan_release(tags, git_subjects(cwd, base))
    if plan is None:
        return None
    return replace(plan, changed_paths=git_changed_paths(cwd, plan.base_tag))


def write_notes(path: Path, text: str) -> None:
    """Write ``text`` to ``path``.

    Args:
        path: Destination file. Parent directories must already exist.
        text: Markdown notes.

    Returns:
        None.

    Raises:
        OSError: If the file cannot be written.
    """
    path.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """Draft notes to stdout or ``--write``.

    Args:
        argv: Command arguments without the program name. ``None`` reads
            ``sys.argv[1:]``.

    Returns:
        ``0``. A skip prints a reason and does not write a file.

    Raises:
        SystemExit: If git fails or ``--write`` cannot be created.
    """
    parser = argparse.ArgumentParser(
        description="Draft the next release notes. Does not publish.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="Git repository root (default: this repository).",
    )
    parser.add_argument(
        "--write",
        type=Path,
        default=None,
        help="Write the draft to this path. Skip leaves the path unwritten.",
    )
    parser.add_argument(
        "--safety-line",
        action="store_true",
        help="Print the one data-safety line for HEAD and exit.",
    )
    args = parser.parse_args(argv)
    if args.safety_line:
        print(safety_line_for(args.root))
        return 0
    tags = git_tags(args.root)
    base = latest_final_tag(tags)
    plan = prepare(args.root)
    if plan is None:
        if base is None:
            print("No final release tag; not preparing (no historical backfill).")
        else:
            print(f"No commits since {base}; not preparing.")
        return 0
    notes = render_notes(plan)
    if args.write is not None:
        write_notes(args.write, notes)
    print(notes, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
