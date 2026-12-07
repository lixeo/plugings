#!/usr/bin/env python3
"""Install generated DSH skills without overwriting or removing existing files.

Uses only Python's standard library. Run without --check to install missing
files, or with --check to verify content and executable permission bits.
Unrelated skills in the target root are left untouched. Do not run concurrently
with another writer: preflight is not a filesystem transaction.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import stat
import sys


class InstallError(Exception):
    """An unsafe path, conflicting installation, or verification failure."""


def safe_path(path: Path) -> Path:
    """Check every existing component without resolving away symlinks."""
    path = Path(os.path.abspath(path.expanduser()))
    for component in (*reversed(path.parents), path):
        try:
            mode = component.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise InstallError(f"symlink rejected: {component}")
    return path


def inventory(root: Path) -> dict[Path, bool]:
    """Return relative paths mapped to is-directory; reject special entries."""
    result: dict[Path, bool] = {}
    if not root.is_dir():
        raise InstallError(f"not a directory: {root}")
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(directory) / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise InstallError(f"symlink rejected: {path}")
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise InstallError(f"special file rejected: {path}")
            result[path.relative_to(root)] = stat.S_ISDIR(mode)
    return result


def identical(source: Path, target: Path) -> bool:
    return (
        source.read_bytes() == target.read_bytes()
        and (source.stat().st_mode & 0o111) == (target.stat().st_mode & 0o111)
    )


def install(source: Path, target: Path, *, check: bool = False) -> int:
    """Preflight the complete tree, then copy only missing entries.

    Returns the number of files copied (zero for successful verification).
    Raises InstallError before writing on any pre-existing conflict.
    """
    source, target = safe_path(source), safe_path(target)
    if source == target or source in target.parents or target in source.parents:
        raise InstallError("source and target must be disjoint directories")
    wanted = inventory(source)
    if not wanted:
        raise InstallError(f"empty source: {source}")
    existing = inventory(target) if target.exists() else {}
    if target.exists() and not target.is_dir():
        raise InstallError(f"not a directory: {target}")
    owned_roots = {path.parts[0] for path in wanted}
    for path in existing:
        if path.parts[0] in owned_roots and path not in wanted:
            raise InstallError(f"unknown installed entry: {target / path}")
    missing: list[Path] = []
    for path, is_dir in wanted.items():
        if path not in existing:
            missing.append(path)
        elif existing[path] != is_dir:
            raise InstallError(f"file/directory conflict: {target / path}")
        elif not is_dir and not identical(source / path, target / path):
            raise InstallError(f"content or executable permission conflict: {target / path}")
    if check:
        if missing:
            raise InstallError(f"missing installed entry: {target / missing[0]}")
        return 0
    # No mkdir or write occurs until the entire source and target pass preflight.
    target.mkdir(parents=True, exist_ok=True)
    copied = 0
    for path in sorted(missing, key=lambda value: (len(value.parts), str(value))):
        destination = target / path
        safe_path(destination)
        if wanted[path]:
            destination.mkdir(exist_ok=True)
        else:
            # Exclusive creation prevents overwriting a file added after preflight.
            with (source / path).open("rb") as src, destination.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            shutil.copymode(source / path, destination, follow_symlinks=False)
            copied += 1
    return copied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).parent / "skills")
    home = Path(os.environ.get("DSH_HOME") or "~/.dsh").expanduser()
    parser.add_argument("--target", type=Path, default=home / "skills")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        count = install(args.source, args.target, check=args.check)
    except (InstallError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("Installation verified." if args.check else f"Installed {count} new files; existing identical files unchanged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
