import json
from datetime import datetime
from pathlib import Path


WRAPPER_PREFIXES = (
    "<environment_context", "<permissions", "<system-reminder", "<command-name",
    "<local-command", "<user-prompt-submit", "<codex_internal_context",
    "<recommended_plugins",
    "# AGENTS.md", "<INSTRUCTIONS>", "# Agent Learnings",
)


def parse_ts(value):
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return float(value)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def blocks_to_text(content, include_tool_results=False):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        for key in ("text", "message", "content", "value"):
            if key in content:
                return blocks_to_text(content[key], include_tool_results)
        return ""
    if isinstance(content, list):
        output = []
        for block in content:
            if not isinstance(block, dict):
                output.append(str(block))
                continue
            kind = block.get("type")
            if kind in ("text", "input_text", "output_text"):
                output.append(str(block.get("text", "")))
            elif kind == "tool_result" and include_tool_results:
                output.append(blocks_to_text(block.get("content"), True))
        return "\n".join(part for part in output if part)
    return str(content)


def is_wrapper(text):
    stripped = (text or "").lstrip()
    return any(stripped.startswith(prefix) for prefix in WRAPPER_PREFIXES)


def read_json_lines(path: Path):
    try:
        with path.open("r", errors="replace") as handle:
            for line in handle:
                try:
                    value = json.loads(line)
                    if isinstance(value, dict):
                        yield value
                except (json.JSONDecodeError, TypeError):
                    continue
    except OSError:
        return
