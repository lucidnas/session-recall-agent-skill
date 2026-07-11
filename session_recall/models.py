from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class Message:
    role: str
    text: str
    timestamp: Optional[float] = None


@dataclass
class Session:
    source: str
    session_id: str
    path: Path
    cwd: Optional[str] = None
    project: Optional[str] = None
    title: Optional[str] = None
    branch: Optional[str] = None
    first_ts: Optional[float] = None
    last_ts: Optional[float] = None
    messages: list[Message] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.session_id}"

    @property
    def last_user(self) -> str:
        return next((m.text for m in reversed(self.messages) if m.role == "user"), "")

    @property
    def last_assistant(self) -> str:
        return next((m.text for m in reversed(self.messages) if m.role == "assistant"), "")

