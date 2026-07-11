#!/usr/bin/env python3
"""Install, update, inspect, or uninstall session-recall for agent hosts."""

import argparse
import filecmp
import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path


AGENT_ROOTS = {
    "claude": Path("~/.claude"), "codex": Path("~/.codex"),
    "gemini": Path("~/.gemini"), "cursor": Path("~/.cursor"),
}


def expanded(path):
    return Path(os.path.abspath(os.path.expandvars(os.path.expanduser(str(path)))))


def skill_link(name):
    return expanded(AGENT_ROOTS[name]) / "skills" / "session-recall"


def selected_agents(value):
    if value == "auto":
        found = [name for name, root in AGENT_ROOTS.items() if expanded(root).exists()]
        return found or ["codex"]
    names = [name.strip().lower() for name in value.split(",") if name.strip()]
    unknown = sorted(set(names) - set(AGENT_ROOTS))
    if unknown:
        raise SystemExit(f"unknown agents: {', '.join(unknown)}")
    return names


def backup_path(path):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = path.with_name(f"{path.name}.backup-{stamp}")
    counter = 1
    while candidate.exists() or candidate.is_symlink():
        candidate = path.with_name(f"{path.name}.backup-{stamp}-{counter}")
        counter += 1
    return candidate


def package_files(root):
    ignored = {".git", ".github", "__pycache__", ".pytest_cache", "tests"}
    return sorted(path.relative_to(root) for path in root.rglob("*") if path.is_file() and not any(part in ignored for part in path.parts))


def same_package(left, right):
    if not right.is_dir():
        return False
    files = package_files(left)
    return files == package_files(right) and all(filecmp.cmp(left / item, right / item, shallow=False) for item in files)


def copy_package(source, destination):
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns(".git", ".github", "tests", "__pycache__", ".pytest_cache"))


def emit(message, dry_run):
    print(("would " if dry_run else "") + message)


def install(source, canonical, links, dry_run=False):
    source, canonical = expanded(source), expanded(canonical)
    if not (source / "SKILL.md").is_file() or not (source / "scripts" / "recall.py").is_file():
        raise SystemExit(f"invalid skill package: {source}")
    if source != canonical and not same_package(source, canonical):
        if canonical.exists() or canonical.is_symlink():
            backup = backup_path(canonical); emit(f"move {canonical} to {backup}", dry_run)
            if not dry_run: canonical.rename(backup)
        emit(f"copy package to {canonical}", dry_run)
        if not dry_run:
            canonical.parent.mkdir(parents=True, exist_ok=True); copy_package(source, canonical)
    else:
        emit(f"keep current package {canonical}", dry_run)
    for link in map(expanded, links):
        if link == canonical:
            continue
        target = (link.parent / os.readlink(link)).resolve(strict=False) if link.is_symlink() else None
        if target == canonical.resolve(strict=False):
            emit(f"keep link {link}", dry_run); continue
        if link.exists() or link.is_symlink():
            backup = backup_path(link); emit(f"move {link} to {backup}", dry_run)
            if not dry_run: link.rename(backup)
        emit(f"link {link} -> {canonical}", dry_run)
        if not dry_run:
            link.parent.mkdir(parents=True, exist_ok=True); link.symlink_to(canonical, target_is_directory=True)


def status(canonical, links):
    canonical = expanded(canonical)
    return {
        "canonical": str(canonical), "installed": (canonical / "SKILL.md").is_file(),
        "links": [{"path": str(expanded(link)), "linked": expanded(link).is_symlink(),
                   "target": str(expanded(link).resolve(strict=False)) if expanded(link).is_symlink() else None} for link in links],
    }


def uninstall(canonical, links, dry_run=False):
    canonical = expanded(canonical)
    for link in map(expanded, links):
        if link.is_symlink() and link.resolve(strict=False) == canonical.resolve(strict=False):
            emit(f"remove link {link}", dry_run)
            if not dry_run: link.unlink()
    if canonical.is_dir():
        emit(f"remove package {canonical}", dry_run)
        if not dry_run: shutil.rmtree(canonical)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", nargs="?", choices=["install", "status", "update", "uninstall"], default="install")
    parser.add_argument("--canonical", default="~/.agents/skills/session-recall")
    parser.add_argument("--agents", default="auto", help="auto or comma-separated claude,codex,gemini,cursor")
    parser.add_argument("--link-dir", action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    source = Path(__file__).resolve().parent
    names = selected_agents(args.agents)
    links = [skill_link(name) for name in names] + [Path(item) for item in args.link_dir]
    if args.action == "status":
        print(json.dumps(status(args.canonical, links), indent=2)); return
    if args.action == "uninstall":
        uninstall(args.canonical, links, args.dry_run); return
    if args.action == "update" and (source / ".git").is_dir():
        emit(f"update checkout {source}", args.dry_run)
        if not args.dry_run:
            subprocess.run(["git", "-C", str(source), "pull", "--ff-only"], check=True)
    install(source, args.canonical, links, args.dry_run)


if __name__ == "__main__":
    main()
