from .claude import ClaudeAdapter
from .codex import CodexAdapter
from .generic import GenericJSONLAdapter


def default_adapters(home):
    return [
        ClaudeAdapter(home),
        CodexAdapter(home),
        GenericJSONLAdapter("gemini", home, [".gemini/tmp/**/*.jsonl", ".gemini/sessions/**/*.jsonl"]),
        GenericJSONLAdapter("cursor", home, [".cursor/sessions/**/*.jsonl"]),
        GenericJSONLAdapter("copilot", home, [".copilot/sessions/**/*.jsonl", ".copilot/session-store/**/*.jsonl"]),
        GenericJSONLAdapter("opencode", home, [".local/share/opencode/**/*.jsonl", ".config/opencode/sessions/**/*.jsonl"]),
        GenericJSONLAdapter("pi", home, [".pi/agent/sessions/**/*.jsonl", ".pi/sessions/**/*.jsonl"]),
    ]


__all__ = ["ClaudeAdapter", "CodexAdapter", "GenericJSONLAdapter", "default_adapters"]

