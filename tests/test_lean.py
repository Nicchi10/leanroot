"""
End-to-end tests: install.py, the hook, doctor.py and --uninstall on a throwaway workspace with a fake home.

    python -m unittest discover -s tests -v

Never touches your real ~/.claude: LEAN_HOME / LEAN_APPDATA / XDG_CONFIG_HOME point to a temp folder, nothing is
fetched from the network (caveman and ponytail come from fake local git repos: LEAN_CAVEMAN_UPSTREAM, LEAN_PONYTAIL_UPSTREAM) and the
claude CLI is never called (--no-cli).
"""
from __future__ import annotations

import hashlib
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


PT_HOOKS = ["claude-codex-hooks.json", "ponytail-activate.js", "ponytail-config.js", "ponytail-instructions.js", "ponytail-map.js",
            "ponytail-mode-tracker.js", "ponytail-runtime.js", "ponytail-subagent.js", "ponytail-statusline.ps1", "ponytail-statusline.sh"]


def fake_ponytail(path: Path) -> Path:
    """
    A local git repo shaped like upstream ponytail v5.3.3 (what fetch_ponytail.py keeps, plus what it must drop)
    """
    files = {".claude-plugin/plugin.json": json.dumps({"name": "ponytail", "version": "5.3.3", "types": "./hooks/band/types.d.ts",
                                                       "hooks": ["./hooks/claude-codex-hooks.json", "./hooks/claude-band.json"],
                                                       "userConfig": {"ledger": {"type": "boolean"}}}),
             ".claude-plugin/marketplace.json": json.dumps({"name": "ponytail", "plugins": [{"name": "ponytail", "source": "./"}]}),
             "LICENSE": "MIT\n", "hooks/claude-band.json": "{}", "hooks/band/board.ts": "", "assets/logo.png": "x" * 1000,
             **{f"hooks/{h}": "{}" if h.endswith(".json") else "" for h in PT_HOOKS},
             **{f"skills/{s}/SKILL.md": f"---\nname: {s}\n---\n" for s in ("ponytail", "ponytail-review", "ponytail-help", "ponytail-audit")}}
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text, encoding="utf-8")
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "fake"], ["tag", "v5.3.3"]):
        subprocess.run(git + args, check=True, capture_output=True)
    return path


def fake_caveman(path: Path) -> Path:
    """
    A local git repo shaped like upstream caveman (what fetch_caveman.py keeps, plus an agent and a skill it must drop)
    """
    files = {".claude-plugin/plugin.json": json.dumps({"name": "caveman"}),
             ".claude-plugin/marketplace.json": json.dumps({"name": "caveman", "plugins": [{"name": "caveman", "source": "./"}]}),
             "LICENSE": "Apache-2.0\n", "NOTICE": "caveman\n", "commands/caveman.md": "", "agents/cavecrew-builder.md": "",
             "src/hooks/caveman-statusline.sh": "", "src/hooks/caveman-statusline.ps1": "",
             **{f"skills/{s}/SKILL.md": f"---\nname: {s}\n---\n" for s in
                ("caveman", "ultracave", "megacave", "caveman-commit", "caveman-review", "caveman-compress", "caveman-stats",
                 "caveman-help", "cavecrew")}}
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text, encoding="utf-8")
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "fake"], ["tag", "v5.1.0"]):
        subprocess.run(git + args, check=True, capture_output=True)
    return path


class Workspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pt_tmp = Path(tempfile.mkdtemp(prefix="lean_pt_")).resolve()
        cls.pt_upstream = fake_ponytail(cls.pt_tmp / "ponytail")
        cls.cv_upstream = fake_caveman(cls.pt_tmp / "caveman")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.pt_tmp, ignore_errors=True)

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
                        PYTHONIOENCODING="utf-8", LEAN_PONYTAIL_UPSTREAM=str(self.pt_upstream),
                        LEAN_CAVEMAN_UPSTREAM=str(self.cv_upstream))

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
        self.assertFalse((self.tmp / "xdg" / "caveman").exists(), "caveman's user config: install created it, uninstall removed it")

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
        cfg = self.tmp / "xdg" / "caveman" / "config.json"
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

    def test_own_caveman_uninstall_leaves_no_hooks_folder(self):
        r = self.run_py(REPO / "install.py", self.root, "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        skills = sorted(p.name for p in (self.root / ".lean" / "plugins" / "caveman" / "skills").iterdir())
        self.assertNotIn("cavecrew", skills, "trimmed")
        self.assertTrue((self.home / ".claude" / "hooks").is_dir(), "status line script copied")
        self.assertEqual(json.loads((self.tmp / "xdg" / "caveman" / "config.json").read_text(encoding="utf-8"))["defaultMode"], "off")
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.home / ".claude" / "hooks").exists(), "the hooks folder install made is gone")
        self.assertFalse((self.tmp / "xdg" / "caveman").exists())

    def test_caveman_config_where_caveman_reads_it(self):
        # caveman's getConfigDir: $XDG_CONFIG_HOME, else %APPDATA% on Windows only, else ~/.config
        code = "import sys; sys.path.insert(0, sys.argv[1]); import lean_os; print(lean_os.caveman_config())"
        cases = [("mac", True, self.tmp / "xdg"), ("windows", True, self.tmp / "xdg"),
                 ("windows", False, self.tmp / "appdata"), ("mac", False, self.home / ".config"), ("linux", False, self.home / ".config")]
        for system, xdg, base in cases:
            env = {k: v for k, v in self.env.items() if xdg or k != "XDG_CONFIG_HOME"}
            r = subprocess.run([sys.executable, "-c", code, str(REPO / "workspace")], capture_output=True, text=True,
                               env={**env, "LEAN_OS": system})
            self.assertEqual(Path(r.stdout.strip()), base / "caveman" / "config.json", f"{system}, XDG set: {xdg}")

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

    # ponytail

    def test_ponytail_only_inside_root(self):
        self.install()
        pt = self.root / ".lean" / "plugins" / "ponytail"
        self.assertEqual(json.loads((pt / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["hooks"],
                         ["./hooks/claude-codex-hooks.json"], "band hooks dropped")
        self.assertEqual(sorted(p.name for p in (pt / "skills").iterdir()), ["ponytail", "ponytail-help", "ponytail-review"])
        self.assertFalse((pt / "assets").exists() or (pt / "hooks" / "band").exists())
        self.assertIs(self.settings()["enabledPlugins"]["ponytail@ponytail-lean"], False, "off outside the root")
        for folder in (self.root, self.root / "proj"):
            s = self.local_settings(folder)
            self.assertIs(s["enabledPlugins"]["ponytail@ponytail-lean"], True)
            self.assertEqual(s["env"], {"PONYTAIL_DEFAULT_MODE": "full", "PONYTAIL_MAP": "0"})
        r = self.run_py(self.root / ".lean" / "doctor.py")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("trimmed ponytail present", r.stdout)

    def test_fetch_checks_pinned_commit(self):
        sha = subprocess.run(["git", "-C", str(self.pt_upstream), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        dest = self.tmp / "pt"
        (dest / "mine").mkdir(parents=True)
        r = self.run_py(REPO / "fetch_ponytail.py", dest, "--commit", "0" * 40)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("the tag moved", r.stderr)
        self.assertTrue((dest / "mine").is_dir(), "a moved tag leaves dest untouched")
        r = self.run_py(REPO / "fetch_ponytail.py", dest, "--commit", sha)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("not pinned", r.stderr)
        self.assertIn(sha, (dest / "MODIFICATIONS.md").read_text(encoding="utf-8"))

    def test_uninstall_keeps_ponytail_state_found_at_install(self):
        # a ponytail used before leanroot: its status line, mode flag and per-folder modes are the user's
        c = self.home / ".claude"
        (c / "ponytail-modes").mkdir()
        (c / "ponytail-modes" / "abc").write_text("lite\n", encoding="utf-8")
        (c / ".ponytail-active").write_text("full\n", encoding="utf-8")
        (c / "ponytail-statusline.sh").write_text("# mine\n", encoding="utf-8")
        user = {"statusLine": {"type": "command", "command": f'bash "{c / "ponytail-statusline.sh"}"'}}
        (c / "settings.json").write_text(json.dumps(user), encoding="utf-8")
        self.install()
        (c / ".ponytail-statusline-nudged").write_text("", encoding="utf-8")   # written by the workspace's ponytail
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((c / "ponytail-modes" / "abc").read_text(encoding="utf-8"), "lite\n")
        self.assertEqual((c / ".ponytail-active").read_text(encoding="utf-8"), "full\n")
        self.assertEqual((c / "ponytail-statusline.sh").read_text(encoding="utf-8"), "# mine\n")
        self.assertFalse((c / ".ponytail-statusline-nudged").exists(), "the install did not find it: removed")
        self.assertEqual(self.settings()["statusLine"], user["statusLine"])

    def test_uninstall_keeps_ponytail_status_line_in_use(self):
        # the workspace's ponytail suggested its status line after the install and the user set it up
        c = self.home / ".claude"
        self.install()
        (c / "ponytail-statusline.sh").write_text("", encoding="utf-8")
        (c / ".ponytail-active").write_text("full\n", encoding="utf-8")
        s = self.settings()
        s["statusLine"] = {"type": "command", "command": f'bash "{c / "ponytail-statusline.sh"}"'}
        (c / "settings.json").write_text(json.dumps(s), encoding="utf-8")
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((c / "ponytail-statusline.sh").exists(), "the status line runs it")
        self.assertFalse((c / ".ponytail-active").exists(), "the install did not find it: removed")

    def test_uninstall_keeps_ponytail_state_of_older_installs(self):
        # an install made before leanroot recorded ponytail's state: nothing can be told apart, nothing is removed
        c = self.home / ".claude"
        self.install()
        cfg_path = self.root / ".lean" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg.pop("ponytail_state_before"), [])
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        (c / ".ponytail-active").write_text("full\n", encoding="utf-8")
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((c / ".ponytail-active").exists())
        self.assertIn("installed before leanroot recorded it", r.stdout)

    def test_ponytail_map_and_mode_from_config(self):
        self.install()
        cfg_path = self.root / ".lean" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg.update(ponytail_map=True, ponytail_mode="ultra")
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        self.run_py(self.root / ".lean" / "bootstrap.py")
        self.assertEqual(self.local_settings(self.root / "proj")["env"], {"PONYTAIL_DEFAULT_MODE": "ultra", "PONYTAIL_MAP": "1"})

    def test_no_ponytail_removes_it_from_folders(self):
        self.install()
        self.install("--no-ponytail")
        s = self.local_settings(self.root / "proj")
        self.assertNotIn("ponytail@ponytail-lean", s.get("enabledPlugins", {}))
        self.assertNotIn("env", s)

    def test_forget_drops_ponytail_mode(self):
        self.install()
        gone = self.root / "gone"
        modes = self.home / ".claude" / "ponytail-modes"
        modes.mkdir(parents=True)
        mine = modes / hashlib.sha256(os.path.normpath(str(gone)).encode("utf-8")).hexdigest()
        other = modes / ("0" * 64)
        mine.write_text("full", encoding="utf-8")
        other.write_text("lite", encoding="utf-8")
        r = self.run_py(self.root / ".lean" / "forget.py", gone, "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(mine.exists())
        self.assertTrue(other.exists())

    def test_other_ponytail_off_only_in_root(self):
        user = {"enabledPlugins": {"ponytail@ponytail": True}}
        (self.home / ".claude" / "settings.json").write_text(json.dumps(user), encoding="utf-8")
        r = self.run_py(REPO / "install.py", self.root, "--no-caveman", "--no-cli")
        self.assertNotEqual(r.returncode, 0, "undecided clash: nothing changes")
        self.assertIn("other_ponytail", r.stdout + r.stderr)
        self.install()
        self.assertIs(self.settings()["enabledPlugins"]["ponytail@ponytail"], True, "outside it keeps working")
        self.assertIs(self.local_settings(self.root / "proj")["enabledPlugins"]["ponytail@ponytail"], False)
        r = self.run_py(REPO / "install.py", self.root, "--uninstall", "--yes", "--no-cli")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.settings(), user)
        self.assertFalse((self.root / "proj" / ".claude").exists())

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



class DoctorEvents(unittest.TestCase):
    def test_read_outcomes_come_from_tool_results(self):
        sys.path.insert(0, str(REPO / "workspace"))
        import doctor
        stream = "\n".join(json.dumps(e) for e in (
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": "Read", "input": {"file_path": "/out/a.txt"}},
                                                          {"type": "tool_use", "id": "2", "name": "Read", "input": {"file_path": "/plug/SKILL.md"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "1", "is_error": True, "content": "blocked"},
                                                     {"type": "tool_result", "tool_use_id": "2", "content": "ok"}]}},
            {"type": "result", "result": "C: YES\nD: YES"}))
        saved, doctor.run_session = doctor.run_session, lambda *a, **k: stream + "\nnot json"
        try:
            reply, reads = doctor.run_events(Path("."), "x")
        finally:
            doctor.run_session = saved
        self.assertEqual(reads, {"/out/a.txt": "blocked", "/plug/SKILL.md": "read"})
        self.assertIn("D: YES", reply)


class Audit(unittest.TestCase):
    CONTEXT = """## Context Usage

### Estimated usage by category

| Category | Tokens | Percentage |
|----------|--------|------------|
| System prompt | 1.9k | 0.2% |
| System tools | 2.3k | 0.2% |
| MCP tools (deferred) | 825 | 0.1% |
| Memory files | 1.2k | 0.1% |
| Skills | 1.5k | 0.6% |
| Messages | 989 | 0.1% |

### MCP Tools

| Tool | Server | Tokens |
|------|--------|--------|
| mcp__fake__a | fake | 275 |
| mcp__fake__b | fake | 550 |

### Memory Files

| Type | Path | Tokens |
|------|------|--------|
| Project | /ws/CLAUDE.md | 900 |
| AutoMem | /home/u/.claude/projects/-ws/memory/MEMORY.md | ~300 |

### Skills

| Skill | Source | Tokens |
|-------|--------|--------|
""" + "".join(f"| caveman:s{i} | Plugin (caveman) | ~50 |\n" for i in range(21)) + "| other:x | Plugin (other) | ~1.1k |\n"

    def test_report_sorted_with_advice(self):
        sys.path.insert(0, str(REPO))
        import install
        out = "\n".join(install.audit_report(self.CONTEXT))
        order = [out.index(s) for s in ("System tools", "System prompt", "Plugin (other)", "Plugin (caveman) (21)", "/ws/CLAUDE.md", "MEMORY.md")]
        self.assertEqual(order, sorted(order), out)   # most expensive first
        self.assertIn("trimmed copy keeps 7 skills", out)
        self.assertIn('"other@<marketplace>": false', out)
        self.assertIn("over ~2 KB", out)
        self.assertIn("auto-memory goes off", out)
        self.assertIn("    7,550  total", out)   # MCP deferred and Messages are not paid at startup
        self.assertIn("825  fake (2 tools)", out.split("MCP servers (deferred")[1])

    def test_unknown_format_stops(self):
        sys.path.insert(0, str(REPO))
        import install
        with self.assertRaises(SystemExit):
            install.audit_report("something else")


if __name__ == "__main__":
    unittest.main()
