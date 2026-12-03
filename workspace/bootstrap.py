"""
Bootstrap the workspace guardrails.

The workspace root is the folder this file lives in. Claude Code does not inherit settings.json from parent folders, so the root, each direct subfolder 
and every git repo one level deeper get their own .claude/settings.local.json (git-ignored), merged with what is already there:

  - file tools may not read or write outside the workspace root (except folders listed as "unguarded" in .lean/config.json)
  - the root is a working directory everywhere, so projects can read siblings
  - Claude's auto-memory is off: notes live in each project's CLAUDE.md (unless .lean/config.json says "auto_memory": true)
  - plan-mode files go to <project>/.plans (git-excluded) instead of ~/.claude/plans
  - the plugins in PLUGINS are enabled, those in .lean/config.json "disabled_in_root" disabled (they stay on outside the root)
  - ponytail (when installed): its mode and codebase map set per folder (env PONYTAIL_DEFAULT_MODE, PONYTAIL_MAP), so
    the user's own ponytail config never decides inside the root
  - .plans/, settings.local.json and CLAUDE.local.md are git-excluded in every repo; a settings.local.json or CLAUDE.local.md that
    git tracks is never edited (the folder is reported as not guarded)
  - a folder with an empty `.lean-team` file is a team repo: its CLAUDE.local.md gets the team rules block (removed with the file)
  - .lean/tmp is kept clean (at most once a day): what shell tools left there and orphan session scratchpads,
    untouched for tmp_max_age_days (default 7), are deleted

CLAUDE.md, instead, is inherited and lives once at the root.

Usage:
    python .lean/bootstrap.py           apply to every folder (python3 on macOS / Linux)
    python .lean/bootstrap.py --check   report only
    python .lean/bootstrap.py --clean-tmp   clean .lean/tmp now and report
    python .lean/bootstrap.py --hook    SessionStart hook: reads the hook JSON on stdin, prints a notice only if a folder changed (valid from
                                  the next session: settings load at startup, if it is the session's own folder, the agent is
                                  asked to tell the user to restart). Outside the root it only cleans .lean/tmp, and only when
                                  this root hosts CLAUDE_CODE_TMPDIR
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True   # no __pycache__ in .lean
from lean_os import HOME, claude_tmp_dirs, norm, outside_rule

LEAN = Path(__file__).resolve().parent   # <root>/.lean holds every file of the framework
ROOT = LEAN.parent
ROOT_STR = str(ROOT)
SKIP = {".git", ".claude", ".lean", ".plugins", "node_modules", "venv", ".venv", "__pycache__"}

def load_config() -> dict:
    """
    Choices made by install.py's preflight (<root>/.lean/config.json):
      auto_memory: true keeps Claude's auto-memory on
      unguarded:   folders (relative to the root) that legitimately read outside it: no perimeter forced there
      plugin_dir:  the caveman copy in use; another workspace's when several share one (one plugin per machine)
      disabled_in_root: user-level plugins turned off inside the root (another caveman): only the workspace's tools run here
      ponytail:     true when install.py set up ponytail (false: --no-ponytail, or an install older than 0.3.0)
      ponytail_dir: the ponytail copy in use, another workspace's when shared
      ponytail_mode: lite | full | ultra (default full);  ponytail_map: true adds ponytail's codebase map (~500 tokens) to each session
    """
    try:
        cfg = json.loads((LEAN / "config.json").read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
    return {"auto_memory": cfg.get("auto_memory") is True,
            "unguarded": {norm(u).strip("/") for u in cfg.get("unguarded", []) if isinstance(u, str)},
            "plugin_dir": cfg.get("plugin_dir") or str(LEAN / "plugins" / "caveman"),
            "disabled_in_root": [p for p in cfg.get("disabled_in_root", []) if isinstance(p, str)],
            "ponytail": cfg.get("ponytail") is True,
            "ponytail_dir": cfg.get("ponytail_dir") or str(LEAN / "plugins" / "ponytail"),
            "ponytail_env": {"PONYTAIL_DEFAULT_MODE": cfg.get("ponytail_mode") if cfg.get("ponytail_mode") in ("lite", "full", "ultra") else "full",
                             "PONYTAIL_MAP": "1" if cfg.get("ponytail_map") is True else "0"}}


CONFIG = load_config()

MARKETPLACES = {
    "caveman-lean": {"source": {"source": "directory", "path": CONFIG["plugin_dir"]}},
}
PLUGINS = ["caveman@caveman-lean"]
# Entries from earlier setups, removed from every folder's settings
STALE_MARKETPLACES: list[str] = []
STALE_PLUGINS: list[str] = []
STALE_ENV: list[str] = []
if CONFIG["ponytail"]:
    MARKETPLACES["ponytail-lean"] = {"source": {"source": "directory", "path": CONFIG["ponytail_dir"]}}
    PLUGINS.append("ponytail@ponytail-lean")
    ENV = CONFIG["ponytail_env"]
else:   # not installed, or removed with --no-ponytail: take it out of the folders
    STALE_MARKETPLACES.append("ponytail-lean")
    STALE_PLUGINS.append("ponytail@ponytail-lean")
    STALE_ENV += list(CONFIG["ponytail_env"])
    ENV = {}


def targets() -> list[Path]:
    """
    Root, non-empty direct subfolders, and git repos at any depth below them
    """
    out = [ROOT]
    for child in sorted(ROOT.iterdir()):
        if not child.is_dir() or child.name in SKIP or child.name.startswith("."):
            continue
        if not any(c.name != ".claude" for c in child.iterdir()):
            continue  # empty folder: nothing to guard
        out.append(child)
        for dirpath, dirnames, _ in os.walk(child):   # git repos at any depth, not searched inside
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP and not d.startswith("."))
            for d in list(dirnames):
                if (Path(dirpath, d) / ".git").exists():
                    out.append(Path(dirpath, d))
                    dirnames.remove(d)
    return out


def outside_rules(perms: dict) -> list[str]:
    """
    Allow rules naming an absolute user path outside the root (review by hand)
    """
    return [r for r in perms.get("allow", []) if outside_rule(r, ROOT_STR, file_tools_only=False)]


PLANS_DIR = ".plans"
# Files bootstrap writes or the user keeps private: excluded from git in every repo (local .git/info/exclude, never committed)
PRIVATE = [PLANS_DIR + "/", ".claude/settings.local.json", "CLAUDE.local.md"]

# Team marker: an empty `.lean-team` file in a folder = repo shared with others. bootstrap then puts TEAM_BLOCK at the top of that
# folder's CLAUDE.local.md removing the file removes the block
TEAM_MARK = ".lean-team"
TEAM_START = "<!-- lean-team:start -->"
TEAM_END = "<!-- lean-team:end -->"
TEAM_BLOCK = f"""{TEAM_START}
## Team repo (`{TEAM_MARK}`)
Shared with a team. These rules win over the workspace style rules:
- What others read (tracked files, commit messages, PR text and comments, review reports): this repo's language, style and formats (see its CONTRIBUTING/README). No caveman style there
- Tracked agent files (`CLAUDE.md`, `AGENTS.md`, `.claude/`): change only when asked, keep their style
- Personal notes: this file, below this block. Never in tracked files
{TEAM_END}
"""


def tracked(folder: Path, rel: str) -> bool:
    """
    True if `rel` (relative to folder) exists and git tracks it: bootstrap never edits a file that belongs to the repo
    """
    if not (folder / rel).exists() or not shutil.which("git"):
        return False
    try:
        r = subprocess.run(["git", "ls-files", "--error-unmatch", "--", rel], cwd=folder, capture_output=True, timeout=10)
    except Exception:
        return False
    return r.returncode == 0


def team_block(folder: Path, check: bool) -> bool:
    """
    Add or refresh TEAM_BLOCK in CLAUDE.local.md when the folder has the team marker, remove it when not.
    A file left with nothing but the block is deleted. True if something changed
    """
    path = folder / "CLAUDE.local.md"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    rest = re.sub(r"\n*" + re.escape(TEAM_START) + r".*?" + re.escape(TEAM_END) + r"\n*", "\n", text, flags=re.S).strip()
    if (folder / TEAM_MARK).exists():
        new = TEAM_BLOCK + ("\n" + rest + "\n" if rest else "")
    else:
        new = rest + "\n" if rest else ""
    if new == text:
        return False
    if not check:
        if new:
            path.write_text(new, encoding="utf-8")
        else:
            path.unlink()
    return True


def git_exclude(folder: Path, entry: str, check: bool) -> bool:
    """
    Keep `entry` out of git in a folder that is a repo (local .git/info/exclude, never committed).
    True if it was missing
    """
    if not (folder / ".git").is_dir():
        return False
    exclude = folder / ".git" / "info" / "exclude"
    current = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if entry in current.splitlines():
        return False
    if not check:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(add_excluded(current, entry), encoding="utf-8")
    return True


EXCLUDE_START, EXCLUDE_END = "# leanroot:start", "# leanroot:end"


def add_excluded(text: str, entry: str) -> str:
    """
    `text` of a .git/info/exclude with `entry` added inside leanroot's marked block (created at the end if missing):
    install.py --uninstall removes the block and leaves the user's own lines alone. Same format in install.py
    """
    lines = text.splitlines()
    if EXCLUDE_END in lines:
        lines.insert(lines.index(EXCLUDE_END), entry)
    else:
        lines += [EXCLUDE_START, entry, EXCLUDE_END]
    return "\n".join(lines) + "\n"


def apply(folder: Path, check: bool) -> tuple[bool, bool, list[str]]:
    """
    Returns (changed, excluded, notes): changed = settings or CLAUDE.local.md written (active from the next session),
    excluded = only .git/info/exclude entries added (no restart needed), notes = things to review by hand
    """
    excluded = False
    for entry in PRIVATE + ([TEAM_MARK] if (folder / TEAM_MARK).exists() else []):
        excluded = git_exclude(folder, entry, check) or excluded
    notes: list[str] = []
    changed = False
    if tracked(folder, "CLAUDE.local.md"):
        notes.append("CLAUDE.local.md is tracked by git: team block not managed (it belongs to the repo)")
    else:
        changed = team_block(folder, check)
    path = folder / ".claude" / "settings.local.json"
    if tracked(folder, ".claude/settings.local.json"):
        notes.append("NOT GUARDED: .claude/settings.local.json is tracked by git, left untouched. "
                     "Untrack it (git rm --cached .claude/settings.local.json) or add the folder to `unguarded`")
        return changed, excluded, notes
    data = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    perms = data.setdefault("permissions", {})
    dirs = perms.setdefault("additionalDirectories", [])

    written = False
    if not any(Path(d).resolve() == ROOT for d in dirs):
        dirs.append(ROOT_STR)
        written = True
    rel = norm(folder.relative_to(ROOT).as_posix()).strip("/")
    if rel not in CONFIG["unguarded"]:
        for key in ("blockReadsOutsideWorkingDirectories", "blockWritesOutsideWorkingDirectories"):
            if perms.get(key) is not True:
                perms[key] = True
                written = True
    if not CONFIG["auto_memory"] and data.get("autoMemoryEnabled") is not False:
        data["autoMemoryEnabled"] = False
        written = True
    # plan-mode files stay in the project (default is ~/.claude/plans, outside the workspace)
    if data.get("plansDirectory") != PLANS_DIR:
        data["plansDirectory"] = PLANS_DIR
        written = True

    markets = data.setdefault("extraKnownMarketplaces", {})
    enabled = data.setdefault("enabledPlugins", {})
    for name in STALE_MARKETPLACES:
        if markets.pop(name, None) is not None:
            written = True
    for plugin in STALE_PLUGINS:
        if enabled.pop(plugin, None) is not None:
            written = True
    for name, spec in MARKETPLACES.items():
        if markets.get(name) != spec:
            markets[name] = spec
            written = True
    for plugin in PLUGINS:
        if enabled.get(plugin) is not True:
            enabled[plugin] = True
            written = True
    for plugin in CONFIG["disabled_in_root"]:
        if enabled.get(plugin) is not False:
            enabled[plugin] = False
            written = True
    env = data.setdefault("env", {})
    for key in STALE_ENV:
        if env.pop(key, None) is not None:
            written = True
    for key, value in ENV.items():
        if env.get(key) != value:
            env[key] = value
            written = True
    for key in ("env", "extraKnownMarketplaces", "enabledPlugins"):
        if data.get(key) == {}:
            del data[key]

    if written and not check:
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    notes += [f"allow rule pointing outside the root: {r}" for r in outside_rules(perms)]
    return changed or written, excluded, notes


def newest_mtime(path: Path) -> float:
    """
    Latest modification inside `path` (a folder counts as recent if anything in it is), links not followed
    """
    latest = path.lstat().st_mtime
    if path.is_dir() and not path.is_symlink():
        for dirpath, dirnames, filenames in os.walk(path):
            for name in dirnames + filenames:
                try:
                    latest = max(latest, os.lstat(os.path.join(dirpath, name)).st_mtime)
                except OSError:
                    pass
    return latest


def clean_tmp(force: bool = False) -> tuple[int, int]:
    """
    Delete what nobody touched for tmp_max_age_days in <root>/.lean/tmp: files shell tools left there (TEMP/TMPDIR point
    here when CLAUDE_CODE_TMPDIR does) and session scratchpads whose chat no longer exists. Claude Code's own
    retention keeps cleaning the scratchpads of chats that still exist. Never leaves .lean/tmp.
    Returns (items removed, bytes freed)
    """
    tmp = LEAN / "tmp"
    stamp = tmp / ".last-clean"
    if not tmp.is_dir() or (not force and stamp.exists() and time.time() - stamp.stat().st_mtime < 86400):
        return 0, 0
    try:
        days = float(json.loads((LEAN / "config.json").read_text(encoding="utf-8")).get("tmp_max_age_days", 7))
    except Exception:
        days = 7.0
    cutoff = time.time() - days * 86400
    known = {f.stem for f in (HOME / ".claude" / "projects").glob("*/*.jsonl")}

    own = claude_tmp_dirs(tmp)
    candidates = [p for p in tmp.iterdir() if p not in own and p.name != ".last-clean"]
    for project in (q for d in own for q in d.glob("*")):
        if project.is_dir():
            candidates += [s for s in project.iterdir() if s.is_dir() and s.name not in known]
    removed, freed = 0, 0
    for item in candidates:
        try:
            if newest_mtime(item) >= cutoff:
                continue
            size = sum(f.stat().st_size for f in item.rglob("*") if f.is_file()) if item.is_dir() else item.stat().st_size
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink()
            removed, freed = removed + 1, freed + size
        except OSError:
            pass   # in use: next time
    stamp.touch()
    return removed, freed


def hosts_tmp() -> bool:
    """
    True if CLAUDE_CODE_TMPDIR (install.py --tmp-in-root) points to this root's .lean/tmp
    """
    try:
        env = json.loads((HOME / ".claude" / "settings.json").read_text(encoding="utf-8")).get("env", {})
        tmp = env.get("CLAUDE_CODE_TMPDIR") or os.environ.get("CLAUDE_CODE_TMPDIR")
        return bool(tmp) and Path(tmp).resolve() == (LEAN / "tmp").resolve()
    except Exception:
        return False


def hook() -> int:
    """
    SessionStart hook: never fails the session, silent unless it changed something
    """
    try:
        cwd = Path(json.load(sys.stdin).get("cwd") or ".").resolve()
    except Exception:
        cwd = Path.cwd().resolve()
    if cwd != ROOT and ROOT not in cwd.parents:
        # nothing to guard out here, but when this root hosts Claude Code's temp folder (a user setting) every session
        # fills it: keep cleaning it, or a workspace tried once and never reopened grows forever
        if hosts_tmp():
            try:
                clean_tmp()
            except Exception:
                pass
        return 0
    try:
        folders = targets()
        # the session's own folder, wherever it is in the root: Claude Code reads .claude/ of the git repo holding it, else of the
        # folder itself (not of its parents). Covers brand-new empty folders and deep ones targets() does not reach
        own = next((d for d in [cwd, *cwd.parents] if (d / ".git").exists() and (d == ROOT or ROOT in d.parents)), cwd)
        if own not in folders and not any(p.name in SKIP or p.name.startswith(".") for p in [own, *own.parents] if ROOT in p.parents):
            folders.append(own)
        changed_paths, warnings = [], []
        for f in folders:
            changed, _, notes = apply(f, False)   # exclude-only edits stay silent: nothing to restart for
            if changed:
                changed_paths.append(f)
            if f == own:
                warnings = [n for n in notes if n.startswith("NOT GUARDED")]
        clean_tmp()   # silent: at most once a day
    except Exception as exc:  # report, never block the session
        print(json.dumps({"systemMessage": f"workspace bootstrap failed: {exc}"}))
        return 0
    if not changed_paths and not warnings:
        return 0
    changed = [f.relative_to(ROOT).as_posix() or "." for f in changed_paths]
    msgs = ["workspace bootstrap: updated " + ", ".join(changed) + " (active from the next session)"] if changed else []
    out = {"systemMessage": " | ".join(msgs + ["workspace bootstrap: " + w for w in warnings])}
    if own in changed_paths:
        # this session started before its settings existed: have the agent tell the user to restart
        out["hookSpecificOutput"] = {
            "hookEventName": "SessionStart",
            "additionalContext": (
                "Workspace guardrails for this folder were just created and are NOT active in this session "
                "(settings load at startup). At the start of your first reply, tell the user, in their language, "
                "to exit and reopen Claude Code in this folder before doing any work, so the workspace "
                "perimeter, memory and plan settings apply."
            ),
        }
    print(json.dumps(out))
    return 0


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if "--hook" in sys.argv:
        return hook()
    if "--clean-tmp" in sys.argv:
        n, b = clean_tmp(force=True)
        print(f"{LEAN / 'tmp'}: {n} item(s) removed, {b / 1048576:.1f} MB freed")
        return 0
    check = "--check" in sys.argv
    pending = 0
    for folder in targets():
        changed, excluded, notes = apply(folder, check)
        rel = folder.relative_to(ROOT).as_posix() or "."
        unguarded = any(n.startswith("NOT GUARDED") for n in notes)
        if changed or excluded or unguarded:
            pending += 1
        status = "UNGUARD" if unguarded else ("PENDING" if check else "updated") if changed or excluded else "ok"
        print(f"{status:8} {rel}" + ("  (team)" if (folder / TEAM_MARK).exists() else ""))
        for note in notes:
            print(f"{'':8}   ! {note}")
    if check and pending:
        print(f"\n{pending} folder(s) to update or review: run without --check.")
    return 1 if (check and pending) else 0


if __name__ == "__main__":
    sys.exit(main())
