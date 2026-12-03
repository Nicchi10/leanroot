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

    def test_install_finds_repos_at_any_depth(self):
        repo = self.root / "proj" / "f2" / "f3" / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / "inner" / ".git").mkdir(parents=True)   # inside a found repo: not searched
        self.install()
        self.assertTrue(self.local_settings(repo)["permissions"]["blockReadsOutsideWorkingDirectories"])
        self.assertFalse((repo / "inner" / ".claude").exists())
        self.assertFalse((self.root / "proj" / "f2" / ".claude").exists(), "plain deep folders stay untouched")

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

    # team marker and git

    def git(self, folder: Path, *args) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=folder, check=True, capture_output=True)

    def excludes(self, folder: Path) -> list[str]:
        return (folder / ".git" / "info" / "exclude").read_text(encoding="utf-8").splitlines()

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_team_marker_adds_and_removes_block(self):
        proj = self.root / "proj"
        self.git(proj, "init", "-q")
        notes = "# proj - local notes\n\nmine\n"
        (proj / "CLAUDE.local.md").write_text(notes, encoding="utf-8")
        (proj / ".lean-team").write_text("", encoding="utf-8")
        self.install()
        text = (proj / "CLAUDE.local.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("<!-- lean-team:start -->"), text)
        self.assertIn("mine", text)
        for entry in (".plans/", ".claude/settings.local.json", "CLAUDE.local.md", ".lean-team"):
            self.assertIn(entry, self.excludes(proj))
        self.assertNotIn("lean-team", (self.root / "CLAUDE.local.md").read_text(encoding="utf-8")
                         if (self.root / "CLAUDE.local.md").exists() else "", "no marker in the root: no block there")
        (proj / ".lean-team").unlink()
        self.run_py(self.root / ".lean" / "bootstrap.py")
        self.assertEqual((proj / "CLAUDE.local.md").read_text(encoding="utf-8"), notes)

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_uninstall_removes_only_its_git_excludes(self):
        proj = self.root / "proj"
        self.git(proj, "init", "-q")
        exclude = proj / ".git" / "info" / "exclude"
        exclude.write_text("# mine\n*.log\n", encoding="utf-8")
        self.install()
        self.assertIn("# leanroot:start", self.excludes(proj))
        self.assertIn("*.log", self.excludes(proj))
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(exclude.read_text(encoding="utf-8"), "# mine\n*.log\n")

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_team_block_alone_and_uninstall(self):
        proj = self.root / "proj"
        (proj / ".lean-team").write_text("", encoding="utf-8")
        self.install()
        self.assertTrue((proj / "CLAUDE.local.md").exists())
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((proj / "CLAUDE.local.md").exists(), "file held only the block: deleted")
        self.assertTrue((proj / ".lean-team").exists(), "the marker is the user's")

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_tracked_settings_never_edited(self):
        proj = self.root / "proj"
        self.git(proj, "init", "-q")
        (proj / ".claude").mkdir()
        tracked = '{"enabledPlugins": {"team@x": true}}\n'
        (proj / ".claude" / "settings.local.json").write_text(tracked, encoding="utf-8")
        self.git(proj, "add", "-f", ".claude/settings.local.json")   # -f: a global ignore may list it
        self.git(proj, "commit", "-qm", "init")
        self.install()
        self.assertEqual((proj / ".claude" / "settings.local.json").read_text(encoding="utf-8"), tracked)
        r = self.run_py(self.root / ".lean" / "bootstrap.py", "--check")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("UNGUARD  proj", r.stdout)
        self.assertIn("NOT GUARDED", json.loads(self.hook(proj))["systemMessage"])

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_exclude_only_change_needs_no_restart(self):
        proj = self.root / "proj"
        self.git(proj, "init", "-q")
        self.install()
        (proj / ".git" / "info" / "exclude").write_text("", encoding="utf-8")
        self.assertEqual(self.hook(proj), "", "only git excludes were missing: nothing to restart for")
        self.assertIn("CLAUDE.local.md", self.excludes(proj))

    def test_language_kept_on_rerun(self):
        self.install("--language", "Italiano")
        self.install()
        self.assertIn("Reply in Italiano", (self.root / "CLAUDE.md").read_text(encoding="utf-8"))
        self.install("--language", "English")
        self.assertIn("Reply in English", (self.root / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_other_caveman_off_only_in_root(self):
        # an already registered trimmed copy outside the root: install shares it, so no network fetch
        shared = self.tmp / "shared-caveman"
        (shared / ".claude-plugin").mkdir(parents=True)
        (shared / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
        (shared / "MODIFICATIONS.md").write_text("caveman-lean\n", encoding="utf-8")
        user = {"enabledPlugins": {"caveman@other": True},
                "extraKnownMarketplaces": {"caveman-lean": {"source": {"source": "directory", "path": str(shared)}}}}
        (self.home / ".claude" / "settings.json").write_text(json.dumps(user), encoding="utf-8")
        r = self.run_py(REPO / "install.py", self.root, "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("clash [other_caveman]", r.stdout)
        self.assertTrue(self.settings()["enabledPlugins"]["caveman@other"], "still on outside the root")
        for folder in (self.root, self.root / "proj"):
            self.assertIs(self.local_settings(folder)["enabledPlugins"]["caveman@other"], False)
        r = self.run_py(REPO / "install.py", self.root, "--yes", "--no-cli")
        self.assertNotIn("clash [other_caveman]", r.stdout, "decided once, not asked again")
        self.assertIs(self.settings()["enabledPlugins"]["caveman@caveman-lean"], False, "the workspace's caveman: off outside")
        self.assertIs(self.local_settings(self.root / "proj")["enabledPlugins"]["caveman@caveman-lean"], True, "on inside")
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.root / "proj" / ".claude").exists())
        self.assertTrue(self.settings()["enabledPlugins"]["caveman@other"])
        self.assertFalse((self.tmp / "appdata" / "caveman").exists(), "caveman's user config: install created it, uninstall removed it")

    def test_hook_guards_deep_folder(self):
        self.install()
        deep = self.root / "proj" / "sub" / "deeper"
        deep.mkdir(parents=True)
        out = json.loads(self.hook(deep))
        self.assertIn("reopen claude code", out["hookSpecificOutput"]["additionalContext"].lower())
        self.assertTrue(self.local_settings(deep)["permissions"]["blockReadsOutsideWorkingDirectories"])
        (self.root / "proj" / "node_modules" / "x").mkdir(parents=True)
        self.hook(self.root / "proj" / "node_modules" / "x")
        self.assertFalse((self.root / "proj" / "node_modules" / "x" / ".claude").exists(), "SKIP folders stay untouched")
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((deep / ".claude").exists(), "uninstall finds deep folders too")

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_hook_deep_folder_in_repo_uses_repo_settings(self):
        proj = self.root / "proj"
        self.git(proj, "init", "-q")
        self.install()
        deep = proj / "src" / "x"
        deep.mkdir(parents=True)
        self.assertEqual(self.hook(deep), "", "the repo's own settings reach it: nothing to do")
        self.assertFalse((deep / ".claude").exists())

    def test_uninstall_restores_existing_caveman_config(self):
        cfg = self.tmp / "appdata" / "caveman" / "config.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"defaultMode": "ultra", "reinforce": False}), encoding="utf-8")
        shared = self.tmp / "shared-caveman"
        (shared / ".claude-plugin").mkdir(parents=True)
        (shared / "MODIFICATIONS.md").write_text("caveman-lean\n", encoding="utf-8")
        user = {"extraKnownMarketplaces": {"caveman-lean": {"source": {"source": "directory", "path": str(shared)}}}}
        (self.home / ".claude" / "settings.json").write_text(json.dumps(user), encoding="utf-8")
        r = self.run_py(REPO / "install.py", self.root, "--yes", "--no-cli", "--choose", "caveman_scope=root")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(cfg.read_text(encoding="utf-8"))["defaultMode"], "off")
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(cfg.read_text(encoding="utf-8")), {"defaultMode": "ultra", "reinforce": False})

    @unittest.skipIf(os.name == "nt", "needs a symlink")
    def test_forget_matches_real_path_through_link(self):
        self.install()
        real = self.tmp / "real"
        (real / "gone").mkdir(parents=True)
        link = self.tmp / "link"
        link.symlink_to(real, target_is_directory=True)
        proj = self.home / ".claude" / "projects" / "x-gone"
        proj.mkdir(parents=True)
        (proj / "s1.jsonl").write_text(json.dumps({"cwd": str(real / "gone")}) + "\n", encoding="utf-8")
        shutil.rmtree(real / "gone")
        r = self.run_py(self.root / ".lean" / "forget.py", link / "gone", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(proj.exists(), r.stdout)

    def test_forget_empty_subfolder_entry_only(self):
        import re
        self.install()
        gone = self.tmp / "gone"
        enc = re.sub(r"[^A-Za-z0-9]", "-", str(gone)).lower()
        projects = self.home / ".claude" / "projects"
        (projects / (enc + "-repo") / "memory").mkdir(parents=True)          # empty: Claude Code's repo-root entry
        (projects / (enc + "-keep") / "memory").mkdir(parents=True)
        (projects / (enc + "-keep") / "memory" / "note.md").write_text("x", encoding="utf-8")   # content: name alone not enough
        r = self.run_py(self.root / ".lean" / "forget.py", gone, "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((projects / (enc + "-repo")).exists())
        self.assertTrue((projects / (enc + "-keep")).exists())

    def test_forget_drops_plugin_installs_of_folder(self):
        self.install()
        gone = self.tmp / "gone"
        ip = self.home / ".claude" / "plugins" / "installed_plugins.json"
        ip.parent.mkdir(parents=True)
        keep = {"scope": "user", "installPath": "/x"}
        ip.write_text(json.dumps({"version": 2, "plugins": {
            "a@m": [keep, {"scope": "local", "projectPath": str(gone / "app"), "installPath": "/x"}],
            "b@m": [{"scope": "project", "projectPath": str(gone), "installPath": "/y"}]}}), encoding="utf-8")
        r = self.run_py(self.root / ".lean" / "forget.py", gone, "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(ip.read_text(encoding="utf-8"))["plugins"], {"a@m": [keep]})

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
