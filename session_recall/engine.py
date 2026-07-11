import fnmatch
import os
import re
import sqlite3
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from .adapters import default_adapters
from .privacy import redact


SCHEMA_VERSION = 6
PATH_RE = re.compile(r"(?:^|[\s'\"`])((?:~|/)[^\s'\"`<>]+)")
BACKTICK_PATH_RE = re.compile(r"`((?:~|/)[^`\n]+)`")


def infer_project(session, home: Path):
    cwd = session.cwd
    if cwd and Path(cwd).expanduser() != home:
        return cwd
    candidates = Counter()
    for message in session.messages:
        for raw in [*BACKTICK_PATH_RE.findall(message.text), *PATH_RE.findall(message.text)]:
            clean = raw.rstrip(".,:;)]}")
            if clean.startswith("~/"):
                path = home / clean[2:]
            elif clean.startswith("~"):
                continue
            else:
                path = Path(clean)
            parts = path.parts
            if len(parts) < 3 or any(part.startswith(".") for part in parts[1:]):
                continue
            if "Volumes" in parts and len(parts) >= 5:
                candidate = Path(*parts[:5])
            elif "code" in parts:
                index = parts.index("code")
                candidate = Path(*parts[: index + 2]) if len(parts) > index + 1 else path.parent
            else:
                candidate = path.parent
            if len(candidate.parts) < 4:
                continue
            weight = 1
            if "Volumes" in parts:
                weight += 2
            if path.suffix.lower() in {".mp4", ".mov", ".webm", ".m4v", ".wav", ".mp3", ".png", ".jpg"}:
                weight += 3
            candidates[str(candidate)] += weight
    return candidates.most_common(1)[0][0] if candidates else cwd


class RecallEngine:
    def __init__(self, home=None, db_path=None, adapters=None, redact_content=True, ignore=None):
        self.home = Path(home or Path.home()).expanduser()
        self.db_path = Path(db_path or self.home / ".local" / "share" / "session-recall" / "index.sqlite3")
        self.adapters = adapters or default_adapters(self.home)
        self.redact_content = redact_content
        self.ignore = ignore or []

    def connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS files (
                path TEXT PRIMARY KEY, source TEXT NOT NULL, mtime_ns INTEGER NOT NULL,
                size INTEGER NOT NULL, session_key TEXT
            );
            CREATE TABLE IF NOT EXISTS sessions (
                session_key TEXT PRIMARY KEY, source TEXT NOT NULL, session_id TEXT NOT NULL,
                path TEXT NOT NULL, cwd TEXT, project TEXT, title TEXT, branch TEXT,
                first_ts REAL, last_ts REAL, msg_count INTEGER NOT NULL,
                last_user TEXT, last_assistant TEXT
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS session_fts USING fts5(
                session_key UNINDEXED, title, project, cwd, user_text, assistant_text,
                tokenize='unicode61 remove_diacritics 2'
            );
        """)
        connection.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
        return connection

    def _ignored(self, path):
        value = str(path)
        return any(fnmatch.fnmatch(value, pattern) or pattern in value for pattern in self.ignore)

    def index(self, force=False, include_tool_results=False):
        stats = {"discovered": 0, "indexed": 0, "unchanged": 0, "removed": 0, "errors": 0}
        seen = set()
        with self.connect() as db:
            previous_schema = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if previous_schema and int(previous_schema[0]) != SCHEMA_VERSION:
                force = True
            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
            privacy_mode = "redacted" if self.redact_content else "raw"
            previous_mode = db.execute("SELECT value FROM meta WHERE key='privacy_mode'").fetchone()
            if previous_mode and previous_mode[0] != privacy_mode:
                force = True
            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('privacy_mode',?)", (privacy_mode,))
            for adapter in self.adapters:
                for path in adapter.discover():
                    path = Path(path)
                    if self._ignored(path):
                        continue
                    stats["discovered"] += 1
                    seen.add(str(path))
                    try:
                        file_stat = path.stat()
                    except OSError:
                        stats["errors"] += 1
                        continue
                    old = db.execute("SELECT * FROM files WHERE path=?", (str(path),)).fetchone()
                    if old and not force and old["mtime_ns"] == file_stat.st_mtime_ns and old["size"] == file_stat.st_size:
                        stats["unchanged"] += 1
                        continue
                    try:
                        session = adapter.parse(path, include_tool_results)
                    except Exception:
                        stats["errors"] += 1
                        continue
                    if old and old["session_key"]:
                        self._delete_session(db, old["session_key"])
                    if not session:
                        db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,NULL)", (str(path), adapter.name, file_stat.st_mtime_ns, file_stat.st_size))
                        continue
                    session.project = infer_project(session, self.home)
                    clean = redact if self.redact_content else (lambda value: value)
                    user_text = "\n".join(clean(m.text) for m in session.messages if m.role == "user")
                    assistant_text = "\n".join(clean(m.text) for m in session.messages if m.role == "assistant")
                    values = (
                        session.key, session.source, session.session_id, str(path), session.cwd,
                        session.project, clean(session.title or ""), session.branch, session.first_ts,
                        session.last_ts, len(session.messages), clean(session.last_user), clean(session.last_assistant),
                    )
                    db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", values)
                    db.execute("INSERT INTO session_fts VALUES(?,?,?,?,?,?)", (
                        session.key, clean(session.title or ""), clean(session.project or ""),
                        clean(session.cwd or ""), user_text, assistant_text,
                    ))
                    db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)", (
                        str(path), adapter.name, file_stat.st_mtime_ns, file_stat.st_size, session.key,
                    ))
                    stats["indexed"] += 1
            for row in db.execute("SELECT path,session_key FROM files").fetchall():
                if row["path"] not in seen and not Path(row["path"]).exists():
                    if row["session_key"]:
                        self._delete_session(db, row["session_key"])
                    db.execute("DELETE FROM files WHERE path=?", (row["path"],))
                    stats["removed"] += 1
        return stats

    @staticmethod
    def _delete_session(db, key):
        db.execute("DELETE FROM sessions WHERE session_key=?", (key,))
        db.execute("DELETE FROM session_fts WHERE session_key=?", (key,))

    @staticmethod
    def _fts_query(query, match_any=False):
        terms = [term.strip() for term in query if term.strip()]
        if not terms:
            return None
        expressions = []
        for term in terms:
            safe = term.replace('"', '""')
            compact = re.sub(r"[^a-zA-Z0-9]+", "", term)
            choices = [f'"{safe}"']
            if compact and compact.lower() != term.lower():
                choices.append(f'"{compact}"')
            expressions.append("(" + " OR ".join(choices) + ")")
        return (" OR " if match_any else " AND ").join(expressions)

    def search(self, query, limit=12, source="all", project=None, since=None, match_any=False, current_id=None):
        self.index()
        fts_query = self._fts_query(query, match_any)
        params = []
        conditions = []
        if source != "all":
            conditions.append("s.source=?")
            params.append(source)
        if project:
            conditions.append("lower(coalesce(s.project,s.cwd,'')) LIKE ?")
            params.append(f"%{project.lower()}%")
        if since is not None:
            conditions.append("s.last_ts>=?")
            params.append(time.time() - float(since) * 86400)
        current_id = current_id or os.environ.get("SESSION_RECALL_CURRENT_ID") or os.environ.get("CODEX_THREAD_ID") or os.environ.get("CLAUDE_SESSION_ID")
        if current_id:
            conditions.append("s.session_id<>?")
            params.append(current_id)
        where = (" AND " + " AND ".join(conditions)) if conditions else ""
        with self.connect() as db:
            if fts_query:
                rows = db.execute(f"""
                    SELECT s.*, -bm25(session_fts, 0, 8, 6, 4, 3, 1) AS score,
                           snippet(session_fts, 4, '[', ']', ' … ', 24) AS snippet
                    FROM session_fts JOIN sessions s USING(session_key)
                    WHERE session_fts MATCH ? {where}
                    ORDER BY score DESC, s.last_ts DESC LIMIT ?
                """, [fts_query, *params, max(limit * 5, 50)]).fetchall()
            else:
                rows = db.execute(f"SELECT s.*, 0 AS score, '' AS snippet FROM sessions s WHERE 1=1 {where} ORDER BY last_ts DESC LIMIT ?", [*params, limit]).fetchall()
        results = [dict(row) for row in rows]
        if fts_query:
            compact_terms = [re.sub(r"[^a-z0-9]+", "", term.lower()) for term in query]
            query_words = set(re.findall(r"[a-z0-9]+", " ".join(query).lower()))
            seeks_artifact = bool(query_words & {"ad", "ads", "advert", "creative", "video"})
            for result in results:
                project = re.sub(r"[^a-z0-9]+", "", (result.get("project") or "").lower())
                result["score"] += sum(18 for term in compact_terms if len(term) >= 5 and term in project)
                context = " ".join(str(result.get(key) or "") for key in ("title", "last_user", "last_assistant", "snippet")).lower()
                if seeks_artifact and re.search(r"\b(render(?:ed)?|built|export(?:ed)?|output|\.mp4|\.mov)\b", context):
                    result["score"] += 8
                if seeks_artifact and re.search(r"\b[a-z0-9_-]*ad[a-z0-9_-]*\.(?:mp4|mov|webm)\b", context):
                    result["score"] += 25
            results.sort(key=lambda row: (row["score"], row.get("last_ts") or 0), reverse=True)
        return results[:limit]

    def show(self, session_id):
        self.index()
        with self.connect() as db:
            row = db.execute("SELECT * FROM sessions WHERE session_id=? OR session_key=? ORDER BY last_ts DESC LIMIT 1", (session_id, session_id)).fetchone()
        return dict(row) if row else None

    def context_snippet(self, row, query, max_chars=1000):
        """Select one high-signal source message for a resume brief."""
        adapter = next((item for item in self.adapters if item.name == row.get("source")), None)
        if not adapter:
            return row.get("snippet") or ""
        try:
            session = adapter.parse(Path(row["path"]))
        except Exception:
            session = None
        if not session:
            return row.get("snippet") or ""
        words = set(re.findall(r"[a-z0-9]+", " ".join(query).lower()))
        seeks_artifact = bool(words & {"ad", "ads", "advert", "creative", "video"})
        scored = []
        for index, message in enumerate(session.messages):
            low = message.text.lower()
            score = sum(3 for word in words if len(word) >= 3 and word in low)
            if seeks_artifact and re.search(r"\b[a-z0-9_-]*ad[a-z0-9_-]*\.(?:mp4|mov|webm)\b", low):
                score += 20
            if seeks_artifact and re.search(r"\b(rendered|built|exported|endcard|picture.in.picture|pip)\b", low):
                score += 8
            score += index / max(len(session.messages), 1)
            scored.append((score, message.text))
        text = max(scored, default=(0, ""), key=lambda item: item[0])[1]
        return (redact(text) if self.redact_content else text).replace("\n", " ")[:max_chars]

    def health(self):
        stats = self.index()
        with self.connect() as db:
            sessions = db.execute("SELECT count(*) FROM sessions").fetchone()[0]
            sources = {row[0]: row[1] for row in db.execute("SELECT source,count(*) FROM sessions GROUP BY source")}
            schema = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
        return {"ok": True, "schema": int(schema), "database": str(self.db_path), "sessions": sessions, "sources": sources, "index": stats}

    def sources(self):
        output = []
        for adapter in self.adapters:
            paths = list(adapter.discover())
            output.append({"source": adapter.name, "available": bool(paths), "files": len(paths)})
        return output


def format_date(timestamp):
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M") if timestamp else "?"


def compact_result(row, include_paths=False, max_chars=500, include_messages=True, include_snippet=True):
    clip = lambda value: (value or "").replace("\n", " ")[:max_chars]
    result = {
        "schema_version": SCHEMA_VERSION, "source": row["source"], "id": row["session_id"], "title": row["title"],
        "project": row["project"] or row["cwd"], "last_active": format_date(row["last_ts"]),
        "score": round(row.get("score", 0), 4), "messages": row["msg_count"],
    }
    if include_snippet:
        result["snippet"] = clip(row.get("snippet"))
    if include_messages:
        result["last_user"] = clip(row["last_user"])
        result["last_assistant"] = clip(row["last_assistant"])
    if include_paths:
        result["path"] = row["path"]
        result["cwd"] = row["cwd"]
    return result
