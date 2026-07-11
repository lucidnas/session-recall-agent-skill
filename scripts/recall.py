#!/usr/bin/env python3
"""
session-recall: scan all Claude Code and Codex CLI session logs to find
where you left off on a topic.

Usage:
  recall.py [QUERY ...]            # search both sources for QUERY (all terms)
  recall.py --any auth billing     # match ANY term instead of all
  recall.py --since 7              # only sessions active in last 7 days
  recall.py --source claude|codex|all
  recall.py --project sample-app   # filter by cwd/project path substring
  recall.py --limit 15             # max sessions to show (default 12)
  recall.py --json                 # machine-readable output
  recall.py --full                 # longer snippets / last messages

With no QUERY, lists the most recent sessions across both tools.
"""
import sys, os, json, glob, argparse, re, time
from datetime import datetime, timezone

HOME = os.path.expanduser("~")
# Primary stores. Claude flattens each session's full cwd into the folder name
# (e.g. -Users-example-code-foo-bar) and records the real deep path in `cwd`, so
# sessions started deep inside any project still land here — no matter how
# nested the working dir was. Codex keeps everything under sessions/YYYY/MM/DD.
CLAUDE_GLOB = os.path.join(HOME, ".claude", "projects", "*", "*.jsonl")
CODEX_GLOB = os.path.join(HOME, ".codex", "sessions", "**", "*.jsonl")


def discover_extra_stores():
    """Safety net: find project-local .claude/projects or .codex/sessions
    stores anywhere under HOME (e.g. a repo with its own .claude dir)."""
    extra = []
    skip = {"node_modules", ".git", "Library", ".Trash", ".cache", "venv", ".venv"}
    for root, dirs, _ in os.walk(HOME):
        dirs[:] = [d for d in dirs if d not in skip]
        depth = root[len(HOME):].count(os.sep)
        if depth > 6:
            dirs[:] = []
            continue
        base = os.path.basename(root)
        parent = os.path.basename(os.path.dirname(root))
        if base == "projects" and parent == ".claude" and root != os.path.dirname(CLAUDE_GLOB):
            extra += [("claude", p) for p in glob.glob(os.path.join(root, "*", "*.jsonl"))]
        if base == "sessions" and parent == ".codex" and not root.startswith(os.path.join(HOME, ".codex")):
            extra += [("codex", p) for p in glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True)]
    return extra

WRAPPER_PREFIXES = ("<environment_context", "<permissions", "<system-reminder",
                    "<command-name", "<local-command", "<user-prompt-submit",
                    "# AGENTS.md", "<INSTRUCTIONS>", "# Agent Learnings")


def parse_ts(s):
    if not s:
        return None
    try:
        if isinstance(s, (int, float)):
            return float(s)
        s = s.replace("Z", "+00:00")
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return None


def blocks_to_text(content):
    """Flatten Claude/Codex message content into plain text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    out = []
    if isinstance(content, list):
        for b in content:
            if not isinstance(b, dict):
                out.append(str(b)); continue
            t = b.get("type")
            if t in ("text", "input_text", "output_text"):
                out.append(b.get("text", ""))
            elif t == "tool_result":
                c = b.get("content")
                out.append(blocks_to_text(c))
            # skip thinking / tool_use / images
    return "\n".join(x for x in out if x)


def is_wrapper(text):
    t = text.lstrip()
    return any(t.startswith(p) for p in WRAPPER_PREFIXES)


def load_claude(path):
    sess = {"source": "claude", "path": path, "id": os.path.basename(path)[:-6],
            "cwd": None, "title": None, "branch": None,
            "first_ts": None, "last_ts": None,
            "msgs": [], "last_user": None, "last_assistant": None}
    try:
        with open(path, "r", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                ts = parse_ts(d.get("timestamp"))
                if ts:
                    if sess["first_ts"] is None:
                        sess["first_ts"] = ts
                    sess["last_ts"] = ts
                if d.get("cwd"):
                    sess["cwd"] = d["cwd"]
                if d.get("gitBranch"):
                    sess["branch"] = d["gitBranch"]
                typ = d.get("type")
                if typ == "ai-title" and d.get("aiTitle"):
                    sess["title"] = d["aiTitle"]
                elif typ in ("user", "assistant"):
                    msg = d.get("message", {})
                    role = msg.get("role", typ) if isinstance(msg, dict) else typ
                    text = blocks_to_text(msg.get("content") if isinstance(msg, dict) else None)
                    if not text or is_wrapper(text):
                        continue
                    sess["msgs"].append((ts, role, text))
                    if role == "user":
                        sess["last_user"] = text
                    elif role == "assistant":
                        sess["last_assistant"] = text
    except Exception:
        return None
    return sess


def load_codex(path):
    sess = {"source": "codex", "path": path, "id": os.path.basename(path)[:-6],
            "cwd": None, "title": None, "branch": None,
            "first_ts": None, "last_ts": None,
            "msgs": [], "last_user": None, "last_assistant": None}
    try:
        with open(path, "r", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                ts = parse_ts(d.get("timestamp"))
                if ts:
                    if sess["first_ts"] is None:
                        sess["first_ts"] = ts
                    sess["last_ts"] = ts
                typ = d.get("type")
                p = d.get("payload", {}) or {}
                if typ == "session_meta":
                    sess["cwd"] = p.get("cwd") or sess["cwd"]
                    sess["id"] = p.get("id", sess["id"])
                elif typ == "event_msg":
                    pt = p.get("type")
                    if pt == "user_message":
                        text = p.get("message", "")
                        if text and not is_wrapper(text):
                            sess["msgs"].append((ts, "user", text))
                            sess["last_user"] = text
                    elif pt == "agent_message":
                        text = p.get("message", "")
                        if text:
                            sess["msgs"].append((ts, "assistant", text))
                            sess["last_assistant"] = text
                elif typ == "response_item":
                    if p.get("type") == "message":
                        role = p.get("role")
                        if role not in ("user", "assistant"):
                            continue
                        text = blocks_to_text(p.get("content"))
                        if not text or is_wrapper(text):
                            continue
                        # event_msg usually already captured these; only add user
                        # if we have no event_msg coverage. Dedup by last value.
                        if role == "user" and text != sess.get("last_user"):
                            sess["msgs"].append((ts, "user", text))
                            sess["last_user"] = text
    except Exception:
        return None
    if not sess["title"]:
        for _, role, text in sess["msgs"]:
            if role == "user":
                sess["title"] = " ".join(text.split())[:80]
                break
    return sess


def score(sess, terms, match_any):
    """Return (matched, relevance_score, snippets)."""
    if not terms:
        return True, 0, []
    snippets = []
    matched_terms = set()
    term_counts = {term: 0 for term in terms}
    aliases = {
        term: tuple(dict.fromkeys((term, re.sub(r"[^a-z0-9]+", "", term))))
        for term in terms
    }
    cooccurrences = 0
    for ts, role, text in sess["msgs"]:
        low = text.lower()
        present = [t for t in terms if any(alias and alias in low for alias in aliases[t])]
        if present:
            matched_terms.update(present)
            for term in present:
                term_counts[term] += sum(low.count(alias) for alias in aliases[term] if alias)
            if len(present) == len(terms):
                cooccurrences += 1
            if len(snippets) < 4:
                matched_alias = next(alias for alias in aliases[present[0]] if alias and alias in low)
                idx = low.find(matched_alias)
                s = max(0, idx - 60)
                snip = text[s:idx + 120].replace("\n", " ").strip()
                snippets.append(f"[{role}] …{snip}…")
    if match_any:
        matched = len(matched_terms) > 0
    else:
        matched = len(matched_terms) == len(terms)
    # Cap repetition so noisy generic words cannot dominate. Multi-word terms
    # carry more weight, and terms found together in one message get a strong
    # relevance bonus.
    relevance = sum(
        min(count, 8) * min(1 + term.count(" "), 4)
        for term, count in term_counts.items()
    )
    relevance += min(cooccurrences, 8) * 20
    return matched, relevance, snippets


def fmt_age(ts):
    if not ts:
        return "?"
    delta = time.time() - ts
    if delta < 3600:
        return f"{int(delta/60)}m ago"
    if delta < 86400:
        return f"{int(delta/3600)}h ago"
    return f"{int(delta/86400)}d ago"


def fmt_date(ts):
    if not ts:
        return "?"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="*")
    ap.add_argument("--any", action="store_true", help="match ANY term (default: all)")
    ap.add_argument("--since", type=float, default=None, help="only last N days")
    ap.add_argument("--source", choices=["claude", "codex", "all"], default="all")
    ap.add_argument("--project", default=None, help="filter by cwd substring")
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--deep", action="store_true",
                    help="also scan HOME for project-local .claude/.codex stores")
    args = ap.parse_args()

    terms = [t.lower() for t in args.query]
    paths = []
    if args.source in ("claude", "all"):
        paths += [("claude", p) for p in glob.glob(CLAUDE_GLOB)]
    if args.source in ("codex", "all"):
        paths += [("codex", p) for p in glob.glob(CODEX_GLOB, recursive=True)]
    if args.deep:
        paths += [(s, p) for s, p in discover_extra_stores() if args.source in (s, "all")]
    paths = list(dict.fromkeys(paths))  # dedup

    cutoff = time.time() - args.since * 86400 if args.since else None
    results = []
    for src, path in paths:
        # cheap mtime prefilter for --since
        if cutoff:
            try:
                if os.path.getmtime(path) < cutoff:
                    continue
            except OSError:
                continue
        sess = load_claude(path) if src == "claude" else load_codex(path)
        if not sess or not sess["msgs"]:
            continue
        if args.project and (not sess["cwd"] or args.project.lower() not in sess["cwd"].lower()):
            continue
        if cutoff and (sess["last_ts"] or 0) < cutoff:
            continue
        matched, hits, snippets = score(sess, terms, args.any)
        if not matched:
            continue
        sess["_hits"] = hits
        sess["_snippets"] = snippets
        results.append(sess)

    # Topic searches prioritize relevance so the current session merely
    # repeating the user's query does not outrank richer historical work.
    # A query-free listing remains purely recency ordered.
    if terms:
        results.sort(key=lambda s: (s["_hits"], s["last_ts"] or 0), reverse=True)
    else:
        results.sort(key=lambda s: s["last_ts"] or 0, reverse=True)
    results = results[:args.limit]

    if args.json:
        out = []
        for s in results:
            out.append({
                "source": s["source"], "id": s["id"], "title": s["title"],
                "cwd": s["cwd"], "branch": s["branch"],
                "last_active": fmt_date(s["last_ts"]), "age": fmt_age(s["last_ts"]),
                "hits": s["_hits"], "msg_count": len(s["msgs"]),
                "last_user": s["last_user"], "last_assistant": s["last_assistant"],
                "snippets": s["_snippets"], "path": s["path"],
            })
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return

    if not results:
        q = " ".join(args.query)
        print("No matching sessions found" + (f" for: {q}" if q else "") + ".")
        return

    clip = (lambda t, n: (" ".join(t.split())[:n] + ("…" if len(t) > n else "")) if t else "—")
    ulen = 600 if args.full else 240
    alen = 800 if args.full else 300
    print(f"Found {len(results)} session(s)" + (f" matching: {' '.join(args.query)}" if terms else "") + "\n")
    for i, s in enumerate(results, 1):
        proj = s["cwd"] or "(no cwd)"
        title = s["title"] or "(untitled)"
        print(f"{'='*78}")
        print(f"{i}. [{s['source'].upper()}] {title}")
        print(f"   {proj}" + (f"  ({s['branch']})" if s['branch'] else ""))
        print(f"   last active {fmt_date(s['last_ts'])}  ({fmt_age(s['last_ts'])})  "
              f"· {len(s['msgs'])} msgs" + (f" · {s['_hits']} hits" if terms else ""))
        print(f"   id {s['id']}")
        if terms and s["_snippets"]:
            print("   matches:")
            for sn in s["_snippets"]:
                print(f"     · {clip(sn, 160)}")
        print(f"   ↪ last ask : {clip(s['last_user'], ulen)}")
        print(f"   ↪ last reply: {clip(s['last_assistant'], alen)}")
        print()
    print("Tip: re-run with --full for longer text, or open a log:")
    print(f"  cat '<path shown via --json>'")


if __name__ == "__main__":
    main()
