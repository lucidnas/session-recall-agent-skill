import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class InstallerTests(unittest.TestCase):
    def test_install_status_idempotence_and_uninstall(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / ".claude").mkdir()
            env = {**os.environ, "HOME": str(home)}
            base = [sys.executable, str(ROOT / "install.py"), "--canonical", str(home / ".agents/skills/session-recall"), "--agents", "auto"]
            first = subprocess.check_output(base, text=True, env=env)
            second = subprocess.check_output(base, text=True, env=env)
            self.assertIn("copy package", first)
            self.assertIn("keep current package", second)
            self.assertTrue((home / ".claude/skills/session-recall").is_symlink())
            self.assertFalse((home / ".agents/skills/session-recall/.git").exists())
            status = json.loads(subprocess.check_output(base[:2] + ["status", *base[2:]], text=True, env=env))
            self.assertTrue(status["installed"])
            self.assertEqual(len(status["links"]), 1)
            subprocess.check_call(base[:2] + ["uninstall", *base[2:]], env=env)
            self.assertFalse((home / ".agents/skills/session-recall").exists())
            self.assertFalse((home / ".claude/skills/session-recall").exists())

    def test_explicit_agents_and_dry_run(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory); env = {**os.environ, "HOME": str(home)}
            command = [sys.executable, str(ROOT / "install.py"), "--canonical", str(home / "canonical"), "--agents", "codex,gemini", "--dry-run"]
            output = subprocess.check_output(command, text=True, env=env)
            self.assertIn(".codex/skills/session-recall", output)
            self.assertIn(".gemini/skills/session-recall", output)
            self.assertFalse((home / "canonical").exists())


if __name__ == "__main__":
    unittest.main()
