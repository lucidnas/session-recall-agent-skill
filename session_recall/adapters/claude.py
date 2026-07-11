from pathlib import Path

from .base import blocks_to_text, is_wrapper, parse_ts, read_json_lines
from ..models import Message, Session


class ClaudeAdapter:
    name = "claude"

    def __init__(self, home: Path):
        self.home = Path(home)

    def discover(self):
        return sorted((self.home / ".claude" / "projects").glob("*/*.jsonl"))

    def parse(self, path: Path, include_tool_results=False):
        session = Session(self.name, path.stem, path)
        for data in read_json_lines(path):
            ts = parse_ts(data.get("timestamp"))
            session.first_ts = session.first_ts or ts
            session.last_ts = ts or session.last_ts
            session.cwd = data.get("cwd") or session.cwd
            session.branch = data.get("gitBranch") or session.branch
            if data.get("type") == "ai-title":
                session.title = data.get("aiTitle") or session.title
                continue
            if data.get("type") not in ("user", "assistant"):
                continue
            raw = data.get("message") or {}
            role = raw.get("role", data["type"]) if isinstance(raw, dict) else data["type"]
            text = blocks_to_text(raw.get("content") if isinstance(raw, dict) else raw, include_tool_results)
            if text and not is_wrapper(text):
                session.messages.append(Message(role, text, ts))
        return session if any(message.role == "user" for message in session.messages) else None
