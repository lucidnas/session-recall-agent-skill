#!/usr/bin/env python3
"""Install session-recall once and expose it to multiple agent hosts."""

import argparse
import filecmp
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path


DEFAULT_LINKS = {
    "claude": Path("~/.claude/skills/session-recall"),
    "codex": Path("~/.codex/skills/session-recall"),
    "gemini": Path("~/.gemini/skills/session-recall"),
    "cursor": Path("~/.cursor/skills/session-recall"),
}


def expanded(path: Path) -> Path:
    value = os.path.expandvars(os.path.expanduser(str(path)))
    return Path(os.path.abspath(value))


def backup_path(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = path.with_name(f"{path.name}.backup-{stamp}")
    counter = 1
    while candidate.exists() or candidate.is_symlink():
        candidate = path.with_name(f"{path.name}.backup-{stamp}-{counter}")
        counter += 1
    return candidate


def describe(action: str, dry_run: bool) -> None:
    print(("would " if dry_run else "") + action)


def same_package(left: Path, right: Path) -> bool:
    files = (Path("SKILL.md"), Path("install.py"), Path("scripts/recall.py"))
    return all(
        (left / item).is_file()
        and (right / item).is_file()
        and filecmp.cmp(left / item, right / item, shallow=False)
        for item in files
    )


def install(source: Path, canonical: Path, links: list[Path], dry_run: bool) -> None:
    source = expanded(source)
    canonical = expanded(canonical)
    if not (source / "SKILL.md").is_file() or not (source / "scripts" / "recall.py").is_file():
        raise SystemExit(f"invalid skill package: {source}")

    if source == canonical:
        describe(f"use canonical package {canonical}", dry_run)
    else:
        if canonical.is_dir() and same_package(source, canonical):
            describe(f"keep current canonical package {canonical}", dry_run)
        elif canonical.exists() or canonical.is_symlink():
            backup = backup_path(canonical)
            describe(f"move existing canonical package to {backup}", dry_run)
            if not dry_run:
                canonical.rename(backup)
            describe(f"copy package to {canonical}", dry_run)
            if not dry_run:
                canonical.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(source, canonical, symlinks=True)
        else:
            describe(f"copy package to {canonical}", dry_run)
            if not dry_run:
                canonical.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(source, canonical, symlinks=True)

    for raw_link in links:
        link = expanded(raw_link)
        if link == canonical:
            continue
        if link.is_symlink() and (link.parent / os.readlink(link)).resolve(strict=False) == canonical.resolve(strict=False):
            describe(f"keep existing link {link} -> {canonical}", dry_run)
            continue
        if link.exists() or link.is_symlink():
            backup = backup_path(link)
            describe(f"move existing {link} to {backup}", dry_run)
            if not dry_run:
                link.rename(backup)
        describe(f"link {link} -> {canonical}", dry_run)
        if not dry_run:
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(canonical, target_is_directory=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--canonical", default="~/.agents/skills/session-recall")
    parser.add_argument(
        "--agents",
        default="claude,codex,gemini,cursor",
        help="comma-separated built-in agent links",
    )
    parser.add_argument(
        "--link-dir",
        action="append",
        default=[],
        help="additional full path at which to expose this skill; repeatable",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    names = [name.strip().lower() for name in args.agents.split(",") if name.strip()]
    unknown = sorted(set(names) - set(DEFAULT_LINKS))
    if unknown:
        parser.error(f"unknown agents: {', '.join(unknown)}")
    links = [DEFAULT_LINKS[name] for name in names]
    links.extend(Path(path) for path in args.link_dir)
    install(Path(__file__).resolve().parent, Path(args.canonical), links, args.dry_run)


if __name__ == "__main__":
    main()
