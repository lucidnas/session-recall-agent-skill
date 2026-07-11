from pathlib import Path

from .base import blocks_to_text, is_wrapper, parse_ts, read_json_lines
from ..models import Message, Session


class GenericJSONLAdapter:
    """Best-effort adapter for agents that expose JSONL conversation logs."""

    def __init__(self, name: str, home: Path, patterns: list[str]):
        self.name, self.home, self.patterns = name, Path(home), patterns

    def discover(self):
        paths = []
        for pattern in self.patterns:
            paths.extend(self.home.glob(pattern))
        return sorted(set(paths))

    def parse(self, path: Path, include_tool_results=False):
        session = Session(self.name, path.stem, path)
        for data in read_json_lines(path):
            payload = data.get("payload") if isinstance(data.get("payload"), dict) else data
            ts = parse_ts(data.get("timestamp") or payload.get("timestamp") or payload.get("created_at"))
            session.first_ts = session.first_ts or ts
            session.last_ts = ts or session.last_ts
            session.cwd = payload.get("cwd") or payload.get("workspace") or session.cwd
            session.title = payload.get("title") or session.title
            role = payload.get("role")
            if role not in ("user", "assistant"):
                kind = payload.get("type")
                role = "user" if kind in ("user", "user_message", "prompt") else "assistant" if kind in ("assistant", "agent_message", "response") else None
            text = blocks_to_text(payload.get("content") or payload.get("message") or payload.get("text"), include_tool_results)
            if role and text and not is_wrapper(text):
                session.messages.append(Message(role, text, ts))
        if session.messages and not session.title:
            session.title = " ".join(session.messages[0].text.split())[:80]
        return session if any(message.role == "user" for message in session.messages) else None
