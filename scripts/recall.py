#!/usr/bin/env python3
"""Command-line interface for session-recall."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from session_recall.engine import RecallEngine, compact_result


COMMANDS = {"search", "recent", "show", "resume", "index", "health", "sources"}


def add_filters(parser, query=True):
    if query:
        parser.add_argument("query", nargs="*")
    parser.add_argument("--any", action="store_true")
    parser.add_argument("--since", type=float)
    parser.add_argument("--source", default="all")
    parser.add_argument("--project")
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--current-id")


def parser():
    root = argparse.ArgumentParser(description="Search local AI-agent session history")
    root.add_argument("--db")
    root.add_argument("--home")
    root.add_argument("--no-redact", action="store_true", help="index and print unredacted transcript text")
    root.add_argument("--ignore", action="append", default=[])
    sub = root.add_subparsers(dest="command")
    search = sub.add_parser("search"); add_filters(search)
    recent = sub.add_parser("recent"); add_filters(recent, query=False)
    show = sub.add_parser("show"); show.add_argument("session_id"); show.add_argument("--json", action="store_true"); show.add_argument("--include-paths", action="store_true")
    resume = sub.add_parser("resume"); add_filters(resume); resume.set_defaults(limit=3)
    index = sub.add_parser("index"); index.add_argument("--force", action="store_true"); index.add_argument("--include-tool-results", action="store_true")
    sub.add_parser("health")
    sub.add_parser("sources")
    for item in (search, recent, resume):
        item.add_argument("--json", action="store_true")
        item.add_argument("--compact-json", action="store_true")
        item.add_argument("--include-paths", action="store_true")
        item.add_argument("--include-messages", action="store_true", help="include last messages in compact JSON")
        item.add_argument("--no-snippets", action="store_true")
        item.add_argument("--private", action="store_true", help="omit snippets, messages, and raw paths")
        item.add_argument("--max-chars", type=int, default=500)
        item.add_argument("--full", action="store_true")
    return root


def normalize_legacy(argv):
    global_flags = {"--db", "--home", "--ignore"}
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in global_flags:
            index += 2
        elif token == "--no-redact":
            index += 1
        else:
            break
    if index >= len(argv) or argv[index] not in COMMANDS:
        argv.insert(index, "search" if index < len(argv) else "recent")
    return argv


def render(rows, args):
    max_chars = 4000 if args.full else args.max_chars
    private = args.private
    include_messages = not args.compact_json or args.include_messages
    items = [compact_result(row, args.include_paths and not private, max_chars,
                            include_messages and not private, not args.no_snippets and not private) for row in rows]
    if args.json or args.compact_json:
        print(json.dumps(items, ensure_ascii=False, indent=None if args.compact_json else 2))
        return
    if not items:
        print("No matching sessions found.")
        return
    for number, item in enumerate(items, 1):
        print(f"{number}. [{item['source'].upper()}] {item['title'] or '(untitled)'}")
        print(f"   project: {item['project'] or '(unknown)'}")
        print(f"   active: {item['last_active']} · {item['messages']} messages · score {item['score']}")
        if item.get("snippet"):
            print(f"   match: {item['snippet']}")
        if "last_user" in item:
            print(f"   last ask: {item['last_user'] or '—'}")
            print(f"   last reply: {item['last_assistant'] or '—'}")
        print(f"   id: {item['id']}\n")


def main(argv=None):
    argv = normalize_legacy(list(argv if argv is not None else sys.argv[1:]))
    args = parser().parse_args(argv)
    engine = RecallEngine(home=args.home, db_path=args.db, redact_content=not args.no_redact, ignore=args.ignore)
    if args.command == "index":
        print(json.dumps(engine.index(args.force, args.include_tool_results), indent=2)); return
    if args.command == "health":
        print(json.dumps(engine.health(), indent=2)); return
    if args.command == "sources":
        print(json.dumps(engine.sources(), indent=2)); return
    if args.command == "show":
        row = engine.show(args.session_id)
        if not row:
            raise SystemExit("Session not found")
        result = compact_result(row, args.include_paths, 4000)
        print(json.dumps(result, indent=2) if args.json else "\n".join(f"{key}: {value}" for key, value in result.items())); return
    query = args.query if args.command in ("search", "resume") else []
    rows = engine.search(query, args.limit, args.source, args.project, args.since, args.any, args.current_id)
    if args.command == "resume" and not rows and len(query) > 1 and not args.any:
        rows = engine.search(query, args.limit, args.source, args.project, args.since, True, args.current_id)
    if args.command == "resume":
        if not rows:
            print("No matching sessions found."); return
        best = compact_result(rows[0], args.include_paths and not args.private, 1000 if not args.full else 4000,
                              not args.private, not args.no_snippets and not args.private)
        if not args.private and not args.no_snippets:
            best["snippet"] = engine.context_snippet(rows[0], query, 1000 if not args.full else 4000)
        if args.json or args.compact_json:
            print(json.dumps({"schema_version": 2, "resume": best}, ensure_ascii=False, indent=None if args.compact_json else 2)); return
        print(f"Task: {best['title'] or 'Prior session'}")
        print(f"Project: {best['project'] or '(unknown)'}")
        print(f"Last active: {best['last_active']}")
        print(f"Relevant context: {best.get('snippet') or '—'}")
        print(f"Last request: {best.get('last_user') or '—'}")
        print(f"Current state / last response: {best.get('last_assistant') or '—'}")
        print(f"Session: {best['id']}")
        return
    render(rows, args)


if __name__ == "__main__":
    main()
