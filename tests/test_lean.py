"""
End-to-end tests: install.py, the hook, doctor.py and --uninstall on a throwaway workspace with a fake home.

    python -m unittest discover -s tests -v

Never touches your real ~/.claude: LEAN_HOME / LEAN_APPDATA / XDG_CONFIG_HOME point to a temp folder, caveman is not
fetched (--no-caveman, no network) and the claude CLI is never called (--no-cli).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OLD = time.time() - 30 * 86400


class Workspace(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lean_test_")).resolve()
        self.home = self.tmp / "home"
        self.root = self.tmp / "work" / "ws"
        self.outside = self.tmp / "elsewhere"
        for d in (self.home / ".claude", self.tmp / "appdata", self.tmp / "xdg", self.root / "proj", self.outside):
            d.mkdir(parents=True)
        (self.root / "proj" / "README.md").write_text("proj\n", encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_TMPDIR", "LEAN_OS")}
        self.env.update(LEAN_HOME=str(self.home), LEAN_APPDATA=str(self.tmp / "appdata"), XDG_CONFIG_HOME=str(self.tmp / "xdg"),
                        PYTHONIOENCODING="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers

    def run_py(self, *args, stdin: str = "") -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, *map(str, args)], input=stdin, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=self.env, timeout=120)

    def install(self, *extra) -> subprocess.CompletedProcess:
        r = self.run_py(REPO / "install.py", self.root, "--yes", "--no-caveman", "--no-cli", *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def hook(self, cwd: Path) -> str:
        r = self.run_py(self.root / ".lean" / "bootstrap.py", "--hook", stdin=json.dumps({"cwd": str(cwd)}))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def settings(self) -> dict:
        return json.loads((self.home / ".claude" / "settings.json").read_text(encoding="utf-8"))

    def local_settings(self, folder: Path) -> dict:
        return json.loads((folder / ".claude" / "settings.local.json").read_text(encoding="utf-8"))

    def snapshot(self) -> dict:
        files = [self.home / ".claude" / "settings.json", self.root / "CLAUDE.md", self.root / ".lean" / "config.json",
                 *self.root.rglob("settings.local.json")]
        return {str(f): f.read_text(encoding="utf-8") for f in files if f.exists()}

    # install

    def test_install_guards_every_project(self):
        self.install()
        for folder in (self.root, self.root / "proj"):
            s = self.local_settings(folder)
            self.assertTrue(s["permissions"]["blockReadsOutsideWorkingDirectories"])
            self.assertTrue(s["permissions"]["blockWritesOutsideWorkingDirectories"])
            self.assertFalse(s["autoMemoryEnabled"])
            self.assertEqual(s["plansDirectory"], ".plans")
        hooks = [h["command"] for e in self.settings()["hooks"]["SessionStart"] for h in e["hooks"]]
        self.assertTrue(any("bootstrap.py" in c and c.endswith("--hook") for c in hooks))
        self.assertEqual((self.root / ".lean" / "VERSION").read_text(encoding="utf-8"), (REPO / "VERSION").read_text(encoding="utf-8"))

    def test_install_rerun_changes_nothing(self):
        self.install("--tmp-in-root")
        before = self.snapshot()
        self.install()
        self.assertEqual(before, self.snapshot())

    # doctor

    def test_doctor_passes_after_install(self):
        self.install("--tmp-in-root")
        r = self.run_py(self.root / ".lean" / "doctor.py")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("tools up to date", r.stdout)

    def test_doctor_flags_stale_tools(self):
        self.install()
        with open(self.root / ".lean" / "bootstrap.py", "a", encoding="utf-8") as f:
            f.write("# older copy\n")
        r = self.run_py(self.root / ".lean" / "doctor.py")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("differs: bootstrap.py", r.stdout)

    # hook

    def test_hook_new_empty_folder_asks_for_restart(self):
        self.install()
        new = self.root / "new"
        new.mkdir()
        out = json.loads(self.hook(new))
        self.assertIn("reopen claude code", out["hookSpecificOutput"]["additionalContext"].lower())
        self.assertTrue((new / ".claude" / "settings.local.json").exists())
        self.assertEqual(self.hook(new), "", "second session: nothing to report")

    def test_hook_other_folder_changed_no_restart(self):
        self.install()
        (self.root / "other").mkdir()
        (self.root / "other" / "a.txt").write_text("a\n", encoding="utf-8")
        out = json.loads(self.hook(self.root / "proj"))
        self.assertIn("other", out["systemMessage"])
        self.assertNotIn("hookSpecificOutput", out)

    def test_hook_outside_root_cleans_hosted_tmp(self):
        self.install("--tmp-in-root")
        tmp = self.root / ".lean" / "tmp"
        old, fresh = tmp / "old.txt", tmp / "fresh.txt"
        old.write_text("x", encoding="utf-8")
        fresh.write_text("x", encoding="utf-8")
        os.utime(old, (OLD, OLD))
        (tmp / ".last-clean").unlink(missing_ok=True)
        self.assertEqual(self.hook(self.outside), "")
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())

    def test_hook_outside_root_leaves_unhosted_tmp(self):
        self.install()
        tmp = self.root / ".lean" / "tmp"
        tmp.mkdir(exist_ok=True)
        old = tmp / "old.txt"
        old.write_text("x", encoding="utf-8")
        os.utime(old, (OLD, OLD))
        self.assertEqual(self.hook(self.outside), "")
        self.assertTrue(old.exists())
        self.assertEqual(list(self.outside.iterdir()), [], "nothing written outside the root")

    # uninstall

    def test_uninstall_restores_user_files(self):
        user = {"env": {"FOO": "1"}, "statusLine": {"type": "command", "command": "mine"}, "enabledPlugins": {"x@y": True}}
        (self.home / ".claude" / "settings.json").write_text(json.dumps(user), encoding="utf-8")
        (self.root / "CLAUDE.md").write_text("# My rules\n\nkeep me\n", encoding="utf-8")
        self.install("--tmp-in-root", "--choose", "claude_md=append")
        self.assertIn("lean-workspace:start", (self.root / "CLAUDE.md").read_text(encoding="utf-8"))
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.settings(), user)
        self.assertEqual((self.root / "CLAUDE.md").read_text(encoding="utf-8"), "# My rules\n\nkeep me\n")
        self.assertFalse((self.root / ".lean").exists())
        self.assertFalse((self.root / "proj" / ".claude").exists())
        self.assertTrue((self.root / "proj" / "README.md").exists())

    def test_uninstall_after_root_deleted(self):
        self.install("--tmp-in-root")
        shutil.rmtree(self.root)
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = self.settings()
        self.assertNotIn("hooks", s)
        self.assertNotIn("CLAUDE_CODE_TMPDIR", s.get("env", {}))

    def test_uninstall_without_yes_changes_nothing(self):
        self.install()
        before = self.snapshot()
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--no-cli")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
