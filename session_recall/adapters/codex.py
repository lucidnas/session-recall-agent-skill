from pathlib import Path

from .base import blocks_to_text, is_wrapper, parse_ts, read_json_lines
from ..models import Message, Session


class CodexAdapter:
    name = "codex"

    def __init__(self, home: Path):
        self.home = Path(home)

    def discover(self):
        return sorted((self.home / ".codex" / "sessions").glob("**/*.jsonl"))

    def parse(self, path: Path, include_tool_results=False):
        session = Session(self.name, path.stem, path)
        seen = set()
        for data in read_json_lines(path):
            ts = parse_ts(data.get("timestamp"))
            session.first_ts = session.first_ts or ts
            session.last_ts = ts or session.last_ts
            payload = data.get("payload") or {}
            if data.get("type") == "session_meta":
                session.cwd = payload.get("cwd") or session.cwd
                session.session_id = payload.get("id") or session.session_id
                continue
            role = text = None
            if data.get("type") == "event_msg":
                if payload.get("type") == "user_message":
                    role, text = "user", payload.get("message")
                elif payload.get("type") == "agent_message":
                    role, text = "assistant", payload.get("message")
            elif data.get("type") == "response_item" and payload.get("type") == "message":
                role = payload.get("role")
                text = blocks_to_text(payload.get("content"), include_tool_results)
            if role in ("user", "assistant") and text and not is_wrapper(text):
                identity = (role, text)
                if identity not in seen:
                    session.messages.append(Message(role, text, ts))
                    seen.add(identity)
        if session.messages and not session.title:
            session.title = " ".join(session.messages[0].text.split())[:80]
        return session if any(message.role == "user" for message in session.messages) else None
