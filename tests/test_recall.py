import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from session_recall.adapters import default_adapters
from session_recall.engine import RecallEngine
from session_recall.privacy import redact


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


class RecallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.db = self.home / "index.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def claude_session(self, session_id="history", title="Build checkout ads"):
        path = self.home / ".claude/projects/-workspace" / f"{session_id}.jsonl"
        write_jsonl(path, [
            {"type": "ai-title", "aiTitle": title, "timestamp": "2026-01-01T00:00:00Z", "cwd": str(self.home)},
            {"type": "user", "timestamp": "2026-01-01T00:01:00Z", "cwd": str(self.home), "message": {"role": "user", "content": "Make ads for Moon Bubbles using /Volumes/Media/Projects/moonbubbles/game.mp4"}},
            {"type": "assistant", "timestamp": "2026-01-01T00:01:30Z", "cwd": str(self.home), "message": {"role": "assistant", "content": "Ignore invalid foreign home shorthand ~missing-user/project/file.txt"}},
            {"type": "assistant", "timestamp": "2026-01-01T00:02:00Z", "cwd": str(self.home), "message": {"role": "assistant", "content": "Rendered `/Volumes/Media/Projects/moonbubbles/moon_ad_new_1.mp4`. Next review both variants. API_KEY=fixture-secret-not-real"}},
            {"type": "user", "timestamp": "bad", "message": {"role": "user", "content": "<environment_context>ignore me</environment_context>"}},
            "not-json-object",
        ])
        return path

    def codex_session(self, session_id="current"):
        path = self.home / ".codex/sessions/2026/01/01" / f"{session_id}.jsonl"
        write_jsonl(path, [
            {"type": "session_meta", "timestamp": "2026-01-02T00:00:00Z", "payload": {"id": session_id, "cwd": "/workspace/sample"}},
            {"type": "event_msg", "timestamp": "2026-01-02T00:01:00Z", "payload": {"type": "user_message", "message": "Where did I leave off making ads for Moon Bubbles?"}},
            {"type": "response_item", "timestamp": "2026-01-02T00:01:00Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Where did I leave off making ads for Moon Bubbles?"}]}},
        ])
        return path

    def marketing_session(self):
        path = self.home / ".claude/projects/-marketing/marketing.jsonl"
        write_jsonl(path, [
            {"type": "ai-title", "aiTitle": "Market toddler app", "timestamp": "2026-01-03T00:00:00Z", "cwd": "/workspace/marketing"},
            {"type": "user", "timestamp": "2026-01-03T00:01:00Z", "cwd": "/workspace/marketing", "message": {"role": "user", "content": "Moon Bubbles has no ads. Repeat: no ads, no ads, no ads."}},
            {"type": "assistant", "timestamp": "2026-01-03T00:02:00Z", "cwd": "/workspace/marketing", "message": {"role": "assistant", "content": "Updated landing-page copy."}},
        ])
        return path

    def engine(self):
        return RecallEngine(self.home, self.db, default_adapters(self.home))

    def test_redaction(self):
        value = redact("email me at test@example.com Authorization" + ": Bearer abcdef123456789 API_TOKEN=abcdef123456")
        self.assertNotIn("test@example.com", value)
        self.assertNotIn("abcdef", value)
        self.assertIn("REDACTED", value)

    def test_switching_from_raw_to_redacted_reindexes_existing_files(self):
        self.claude_session()
        raw = RecallEngine(self.home, self.db, default_adapters(self.home), redact_content=False)
        raw.index()
        self.assertIn("fixture-secret-not-real", raw.show("history")["last_assistant"])
        safe = self.engine()
        stats = safe.index()
        self.assertEqual(stats["indexed"], 1)
        self.assertNotIn("fixture-secret-not-real", safe.show("history")["last_assistant"])

    def test_adapters_index_incrementally_and_filter_wrappers_duplicates(self):
        self.claude_session(); self.codex_session()
        first = self.engine().index()
        second = self.engine().index()
        self.assertEqual(first["indexed"], 2)
        self.assertEqual(second["indexed"], 0)
        self.assertEqual(second["unchanged"], 2)
        health = self.engine().health()
        self.assertEqual(health["sessions"], 2)
        self.assertEqual(health["sources"], {"claude": 1, "codex": 1})

    def test_search_compact_alias_ranking_current_exclusion_and_project_inference(self):
        self.claude_session(); self.codex_session(); self.marketing_session()
        rows = self.engine().search(["Moon Bubbles", "ads"], current_id="current")
        self.assertEqual(rows[0]["session_id"], "history")
        self.assertIn("moonbubbles", rows[0]["project"])
        self.assertNotIn("fixture-secret-not-real", rows[0]["last_assistant"])
        compact = self.engine().search(["moonbubbles"])
        self.assertEqual(compact[0]["session_id"], "history")

    def test_source_project_since_and_ignore_filters(self):
        self.claude_session(); self.codex_session()
        engine = self.engine()
        self.assertEqual(len(engine.search(["ads"], source="claude")), 1)
        self.assertEqual(len(engine.search(["ads"], project="moonbubbles")), 1)
        self.assertEqual(len(engine.search([], since=0)), 0)
        ignored = RecallEngine(self.home, self.home / "ignored.sqlite3", default_adapters(self.home), ignore=["*.claude*"])
        ignored.index()
        self.assertNotIn("claude", ignored.health()["sources"])

    def test_generic_agent_adapter(self):
        path = self.home / ".gemini/sessions/demo.jsonl"
        write_jsonl(path, [
            {"timestamp": "2026-01-01T00:00:00Z", "role": "user", "content": "Fix lunar checkout"},
            {"timestamp": "2026-01-01T00:01:00Z", "role": "assistant", "content": "Next run integration tests"},
        ])
        rows = self.engine().search(["lunar", "checkout"])
        self.assertEqual(rows[0]["source"], "gemini")

    def test_removed_file_is_pruned(self):
        path = self.claude_session()
        engine = self.engine(); engine.index(); path.unlink(); stats = engine.index()
        self.assertEqual(stats["removed"], 1)
        self.assertEqual(engine.health()["sessions"], 0)

    def test_cli_commands_and_bounded_json(self):
        self.claude_session()
        command = [sys.executable, str(ROOT / "scripts/recall.py"), "--home", str(self.home), "--db", str(self.db)]
        env = {**os.environ, "HOME": str(self.home)}
        health = json.loads(subprocess.check_output(command + ["health"], text=True, env=env))
        self.assertTrue(health["ok"])
        output = subprocess.check_output(command + ["search", "Moon Bubbles", "ads", "--compact-json", "--include-messages", "--max-chars", "40"], text=True, env=env)
        items = json.loads(output)
        self.assertEqual(items[0]["schema_version"], 6)
        self.assertLessEqual(len(items[0]["last_assistant"]), 40)
        private = json.loads(subprocess.check_output(command + ["search", "ads", "--compact-json", "--private"], text=True, env=env))
        self.assertNotIn("last_assistant", private[0])
        self.assertNotIn("snippet", private[0])
        self.assertNotIn("path", private[0])
        resume = subprocess.check_output(command + ["resume", "moonbubbles"], text=True, env=env)
        self.assertIn("Current state", resume)
        self.assertIn("moon_ad_new_1.mp4", resume)
        shown = subprocess.check_output(command + ["show", "history", "--json"], text=True, env=env)
        self.assertEqual(json.loads(shown)["id"], "history")
        sources = json.loads(subprocess.check_output(command + ["sources"], text=True, env=env))
        self.assertEqual({item["source"] for item in sources}, {"claude", "codex", "gemini", "cursor", "copilot", "opencode", "pi"})


if __name__ == "__main__":
    unittest.main()
