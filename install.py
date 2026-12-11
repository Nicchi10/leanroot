"""
Install the lean workspace into a folder (Windows, macOS or Linux, Python 3.9+, git, Node, Claude Code)

    python install.py <workspace-root> [--language English (saved: re-runs keep it)] [--no-caveman] [--no-ponytail] [--tmp-in-root] [--dry-run] [--yes] [--choose KEY=VALUE ...]

    python install.py <workspace-root> --uninstall [--yes] [--dry-run] [--no-cli]

    python install.py <workspace-root> --audit

    --tmp-in-root   set CLAUDE_CODE_TMPDIR to <root>/.lean/tmp: Claude Code's temp files, session scratchpad included, stay in the
                    workspace. It is a user setting, so sessions outside the workspace put their temp files there too
    --uninstall     undo the install for that root: hook, CLAUDE_CODE_TMPDIR, plugin and status line (if this root's copy) in
                    ~/.claude/settings.json (backed up first), guard settings in its folders, the CLAUDE.md block, .caveman.json,
                    .lean/. Projects, CLAUDE.local.md files and chat history stay. Works also on an already deleted root
    --audit         runs Claude Code's /context in the root (headless, no API call) and lists what every
                    session pays at startup, most expensive first, each item with what leanroot or you can do about it

First a preflight looks for what an existing setup would clash with, and nothing is changed until every clash has a decision:

    other_caveman    another caveman plugin is enabled          root | disable | abort
    other_ponytail   another ponytail plugin is enabled         root | disable | abort
    caveman_scope    caveman is already on outside the root     everywhere | root
    memory           auto-memories exist for projects here      migrate | keep | drop
    claude_md        the root already has its own CLAUDE.md     append | keep
    outside_readers  projects already read outside the root     unguard | guard

Decisions come from --choose KEY=VALUE, from the prompt when run in a terminal, or --yes takes every recommended one.
They are saved in <root>/.lean/config.json, which bootstrap.py and doctor.py read.

Everything the framework adds lives in <root>/.lean (hidden: dot name, plus the hidden attribute on Windows), except CLAUDE.md and .caveman.json, which must sit
in the root to be found. A flat layout from an older install (tools, .lean.json, .plugins, .tmp in the root) is migrated.

Then, in order (it is safe to re-run):
  1. copies lean_os.py, bootstrap.py, forget.py, doctor.py and VERSION into <root>/.lean; writes or extends CLAUDE.md as decided
  2. migrates auto-memories into each project's CLAUDE.local.md, if decided
  3. fetches a trimmed caveman into <root>/.lean/plugins/caveman (fetch_caveman.py) and a trimmed ponytail into
     <root>/.lean/plugins/ponytail (fetch_ponytail.py)
  4. ~/.claude/settings.json (backed up first): SessionStart hook running bootstrap.py, the local marketplaces + plugins
     (registered, off outside the root), the caveman status line (only if you have no status line already), other caveman /
     ponytail plugins disabled if decided
  5. registers and installs the plugins with the `claude` CLI
  6. runs bootstrap.py once

Then: python <root>/.lean/doctor.py   (python3 on macOS / Linux)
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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "workspace"))
sys.dont_write_bytecode = True
from lean_os import CLAUDE, HOME, PY, caveman_config, hide, norm, outside_rule, statusline_command, statusline_script, under  # noqa: E402

TOOLS = ["lean_os.py", "bootstrap.py", "forget.py", "doctor.py"]   # lean_os first: the others import it
PLUGIN = "caveman@caveman-lean"
MARKETPLACE = "caveman-lean"
PT_PLUGIN = "ponytail@ponytail-lean"
PT_MARKETPLACE = "ponytail-lean"
PT_ENV = ("PONYTAIL_DEFAULT_MODE", "PONYTAIL_MAP")   # set by bootstrap.py in each folder of the root
PT_STATE = (".ponytail-active", ".ponytail-statusline-nudged", "ponytail-modes", "ponytail-statusline.ps1", "ponytail-statusline.sh")
MARK_START = "<!-- lean-workspace:start -->"
MARK_END = "<!-- lean-workspace:end -->"
EXCLUDE_START, EXCLUDE_END = "# leanroot:start", "# leanroot:end"   # .git/info/exclude block, as in workspace/bootstrap.py
TEAM_START = "<!-- lean-team:start -->"    # same markers as workspace/bootstrap.py
TEAM_END = "<!-- lean-team:end -->"
SKIP = {".git", ".claude", ".lean", ".plugins", "node_modules", "venv", ".venv", "__pycache__"}
LEAN = ".lean"                     # <root>/.lean holds every file of the framework
LEGACY_TOOL_MARKS = ("Bootstrap the workspace guardrails", "Bootstrap NG10 agent guardrails",
                     "Forget a folder", "Check that the lean workspace")


def lean(root: Path) -> Path:
    return root / LEAN


def config_path(root: Path) -> Path:
    return lean(root) / "config.json"


def saved_config(root: Path) -> dict:
    """
    Decisions of a previous install: <root>/.lean/config.json, or <root>/.lean.json from the flat layout
    """
    return read_json(config_path(root)) or read_json(root / ".lean.json")


def hook_command(root: Path) -> str:
    return f'{PY} "{(lean(root) / "bootstrap.py").as_posix()}" --hook'


def stale_hook(command, root: Path) -> bool:
    """
    A SessionStart hook of an earlier install of this root: flat layout (bootstrap.py in the root) or another interpreter
    (python before python3 on macOS / Linux)
    """
    if not isinstance(command, str) or command == hook_command(root):
        return False
    ends = [f'"{(lean(root) / "bootstrap.py").as_posix()}" --hook', f'"{(root / "bootstrap.py").as_posix()}" --hook']
    return any(command.endswith(e) for e in ends)


def say(msg: str) -> None:
    print(f"- {msg}", flush=True)


def read_json(path: Path) -> dict:
    try:
        if path.exists() and path.read_text(encoding="utf-8").strip():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def write_json(path: Path, data: dict, dry: bool) -> None:
    if dry:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def check_root(root: Path) -> None:
    bad = {HOME, HOME / "Desktop", HOME / ".claude", Path(root.anchor)}
    if not root.is_dir():
        raise SystemExit(f"{root} is not a folder")
    if root in bad or len(root.parts) < 3:
        raise SystemExit(f"refused: {root} is too high up for a workspace root")


def project_folders(root: Path) -> list[Path]:
    """
    Same folders bootstrap.py guards: root, non-empty direct subfolders, git repos at any depth below them
    """
    out = [root]
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name in SKIP or child.name.startswith("."):
            continue
        out.append(child)
        for dirpath, dirnames, _ in os.walk(child):   # git repos at any depth, not searched inside
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP and not d.startswith("."))
            for d in list(dirnames):
                if (Path(dirpath, d) / ".git").exists():
                    out.append(Path(dirpath, d))
                    dirnames.remove(d)
    return out


def guarded_folders(root: Path) -> list[Path]:
    """
    project_folders() plus deeper folders the hook set up because a session opened there, SKIP folders pruned
    """
    out = [f for f in project_folders(root) if (f / ".claude" / "settings.local.json").exists()]
    for dirpath, dirnames, _ in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP and not d.startswith(".")]
        d = Path(dirpath)
        f = d / ".claude" / "settings.local.json"
        if d not in out and f.exists() and read_json(f).get("plansDirectory") == ".plans":   # bootstrap writes it in every folder
            out.append(d)
    return out


def project_cwd(d: Path):
    """
    The folder a ~/.claude/projects entry belongs to, read from its transcripts
    """
    for f in d.glob("*.jsonl"):
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"cwd"' not in line:
                    continue
                try:
                    cwd = json.loads(line).get("cwd")
                except Exception:
                    continue
                if isinstance(cwd, str):
                    return cwd
    return None


############################################################ PREFLIGHT ############################################################

def find_conflicts(root: Path, with_caveman: bool, tmp_in_root: bool, with_ponytail: bool = True) -> tuple[list[dict], list[str], dict]:
    """
    Returns (conflicts needing a decision, notes needing none, facts used later)
    """
    conflicts, notes, facts = [], [], {}
    settings = read_json(CLAUDE / "settings.json")
    saved = saved_config(root)   # decisions of a previous install are not asked again

    if tmp_in_root:
        current = settings.get("env", {}).get("CLAUDE_CODE_TMPDIR")
        if current and norm(current) not in (norm(str(lean(root) / "tmp")), norm(str(root / ".tmp"))):
            other_ws = Path(current).name == "tmp" and Path(current).parent.name == LEAN
            conflicts.append({
                "key": "tmpdir", "recommended": "keep" if other_ws else "replace",
                "title": f"CLAUDE_CODE_TMPDIR is already set to {current}" + (" (another lean workspace)" if other_ws else ""),
                "why": ("it is one user setting, so only one workspace per machine can host Claude Code's temp files; "
                        "replacing it moves them out of the other workspace") if other_ws else
                       "--tmp-in-root moves Claude Code's temp files (session scratchpad included) into <root>/.lean/tmp",
                "options": {"replace": f"set it to {lean(root) / 'tmp'}",
                            "keep": "keep your value: temp files stay outside the root"}})
        env_tmp = os.environ.get("CLAUDE_CODE_TMPDIR")
        if env_tmp and norm(env_tmp) not in (norm(str(lean(root) / "tmp")), norm(str(root / ".tmp"))):
            notes.append("CLAUDE_CODE_TMPDIR is also set in your environment: remove it there if temp files still land outside the root")

    if with_caveman:
        others = [k for k, v in settings.get("enabledPlugins", {}).items() if k.startswith("caveman@") and k != PLUGIN and v is True
                  and k not in saved.get("disabled_in_root", [])]
        facts["other_caveman"] = others
        if others:
            conflicts.append({
                "key": "other_caveman", "recommended": "root",
                "title": f"another caveman plugin is enabled: {', '.join(others)}",
                "why": "inside the root only the workspace's caveman should run: two plugins can run hooks twice and share skill names",
                "options": {"root": "turn it off only inside the root (each folder's settings.local.json), outside it stays as it is",
                            "disable": "disable it everywhere in ~/.claude/settings.json (it stays installed; re-enable any time)",
                            "abort": "stop here and change nothing"}})

        mode = read_json(caveman_config()).get("defaultMode")
        if mode not in (None, "off") and "caveman_scope" not in saved:
            conflicts.append({
                "key": "caveman_scope", "recommended": "everywhere",
                "title": f"caveman is already on outside the root (defaultMode={mode!r})",
                "why": "the default setup turns caveman off outside the workspace",
                "options": {"everywhere": "keep caveman on everywhere, as today", 
                            "root": "caveman only inside the root (sets your caveman defaultMode to 'off')"}})

        if (root / ".caveman.json").exists() and read_json(root / ".caveman.json").get("defaultMode") != "caveman":
            notes.append(".caveman.json in the root will be set to defaultMode 'caveman' (old file backed up)")
        plugin_dir = lean(root) / "plugins" / "caveman"
        mods = plugin_dir / "MODIFICATIONS.md"
        if plugin_dir.exists() and not (mods.exists() and MARKETPLACE in mods.read_text(encoding="utf-8", errors="replace")):
            notes.append(f"{plugin_dir} is not ours: it will be moved to {plugin_dir.name}.bak-<time>")
        if "statusLine" in settings and "caveman-statusline" not in json.dumps(settings["statusLine"]):
            notes.append("you already have a status line: kept, so no [CAVEMAN] badge")

    if with_ponytail:
        others = [k for k, v in settings.get("enabledPlugins", {}).items() if k.startswith("ponytail@") and k != PT_PLUGIN and v is True
                  and k not in saved.get("disabled_in_root", [])]
        facts["other_ponytail"] = others
        if others:
            conflicts.append({
                "key": "other_ponytail", "recommended": "root",
                "title": f"another ponytail plugin is enabled: {', '.join(others)}",
                "why": "inside the root only the workspace's ponytail should run: two plugins would inject the rules twice",
                "options": {"root": "turn it off only inside the root (each folder's settings.local.json), outside it stays as it is",
                            "disable": "disable it everywhere in ~/.claude/settings.json (it stays installed; re-enable any time)",
                            "abort": "stop here and change nothing"}})
        pt_dir = lean(root) / "plugins" / "ponytail"
        if pt_dir.exists() and not is_ours(pt_dir, PT_MARKETPLACE):
            notes.append(f"{pt_dir} is not ours: it will be moved to {pt_dir.name}.bak-<time>")

    memories = []
    done = set(saved.get("migrated_memory", []))
    for d in sorted((CLAUDE / "projects").glob("*")):
        files = sorted(p for p in (d / "memory").glob("*.md") if p.name != "MEMORY.md" and str(p) not in done) if (d / "memory").is_dir() else []
        cwd = project_cwd(d) if files else None
        if files and cwd and under(cwd, root):
            memories.append((cwd, files))
    facts["memories"] = memories
    if memories:
        listing = "; ".join(f"{Path(c).name or c} ({len(f)})" for c, f in memories)
        conflicts.append({
            "key": "memory", "recommended": "migrate",
            "title": f"auto-memories exist for projects in the root: {listing}",
            "why": "the setup turns auto-memory off, so they would silently stop loading",
            "options": {"migrate": "copy them into each project's CLAUDE.local.md (git-excluded), then auto-memory off",
                        "keep": "leave auto-memory on in this workspace",
                        "drop": "auto-memory off; the memory files stay on disk, unused"}})

    root_md = root / "CLAUDE.md"
    if root_md.exists() and MARK_START not in root_md.read_text(encoding="utf-8", errors="replace") and saved.get("claude_md") != "keep":
        conflicts.append({
            "key": "claude_md", "recommended": "append",
            "title": "the root already has its own CLAUDE.md",
            "why": "the workspace rules (perimeter, git, caveman style) would be missing",
            "options": {"append": "append the rules block at the end of your file (marked, so re-runs replace only it)",
                        "keep": "leave your CLAUDE.md as it is"}})

    readers = []
    for folder in project_folders(root):
        for name in ("settings.local.json", "settings.json"):
            perms = read_json(folder / ".claude" / name).get("permissions", {})
            dirs = [d for d in perms.get("additionalDirectories", []) if isinstance(d, str) and not under(d, root)]
            rules = [r for r in perms.get("allow", []) if outside_rule(r, root)]
            rel = folder.relative_to(root).as_posix() or "."
            if (dirs or rules) and rel not in saved.get("readers_decided", []):
                readers.append(rel)
                break
    facts["readers"] = readers
    if readers:
        conflicts.append({
            "key": "outside_readers", "recommended": "unguard",
            "title": f"projects already read outside the root: {', '.join(readers)}",
            "why": "the perimeter would block those reads and break their workflow",
            "options": {"unguard": "no perimeter in those folders (listed in .lean/config.json, editable)",
                        "guard": "apply the perimeter anyway"}})

    for e in settings.get("hooks", {}).get("SessionStart", []):
        for h in e.get("hooks", []):
            c = h.get("command", "")
            if "bootstrap.py" in c and "--hook" in c and norm(str(root)) not in norm(c):
                notes.append(f"another workspace is installed ({c}): fine, each acts only inside its own root")
    return conflicts, notes, facts


def decide(conflicts: list[dict], choices: dict, yes: bool, dry: bool) -> dict:
    decisions = {}
    pending = []
    for c in conflicts:
        key = c["key"]
        if key in choices:
            if choices[key] not in c["options"]:
                raise SystemExit(f"--choose {key}={choices[key]}: expected one of {', '.join(c['options'])}")
            decisions[key] = choices[key]
        elif yes or dry:
            decisions[key] = c["recommended"]
        else:
            pending.append(c)
    keys = " ".join(f"--choose {c['key']}={c['recommended']}" for c in pending)
    undecided = f"\nUndecided: {', '.join(c['key'] for c in pending)}. Nothing changed. Re-run with --yes (recommended choices) or: {keys}"
    if pending and not sys.stdin.isatty():
        raise SystemExit(undecided)
    for c in pending:
        names = list(c["options"])
        print(f"\n{c['title']}\n  ({c['why']})")
        for i, (name, text) in enumerate(c["options"].items(), 1):
            print(f"  {i}. {name}{' (recommended)' if name == c['recommended'] else ''}: {text}")
        while True:
            try:
                ans = input(f"  choice [1-{len(names)}, enter = {c['recommended']}]: ").strip()
            except EOFError:   # no real terminal
                raise SystemExit(undecided)
            if not ans:
                decisions[c["key"]] = c["recommended"]
                break
            if ans.isdigit() and 1 <= int(ans) <= len(names):
                decisions[c["key"]] = names[int(ans) - 1]
                break
            if ans in names:
                decisions[c["key"]] = ans
                break
    return decisions


def preflight(root: Path, with_caveman: bool, tmp_in_root: bool, choices: dict, yes: bool, dry: bool,
              with_ponytail: bool = True) -> tuple[dict, dict]:
    conflicts, notes, facts = find_conflicts(root, with_caveman, tmp_in_root, with_ponytail)
    print("\nPreflight:")
    if not conflicts and not notes:
        print("  nothing clashes with the existing setup")
    for n in notes:
        print(f"  note: {n}")
    for c in conflicts:
        print(f"  clash [{c['key']}]: {c['title']}")
    decisions = decide(conflicts, choices, yes, dry)
    for k, v in decisions.items():
        print(f"  decision {k} = {v}")
    if "abort" in (decisions.get("other_caveman"), decisions.get("other_ponytail")):
        raise SystemExit("aborted: nothing changed")
    print()
    return decisions, facts


############################################################ STEPS ############################################################

def rules_block(root: Path, language: str) -> str:
    text = (HERE / "templates" / "CLAUDE.md").read_text(encoding="utf-8")
    text = text.replace("{{ROOT}}", str(root)).replace("{{LANGUAGE}}", language).strip()
    return f"{MARK_START}\n{text}\n{MARK_END}\n"


def copy_tools(root: Path, language: str, decisions: dict, dry: bool) -> None:
    for name in TOOLS:
        say(f"copy {name} -> {LEAN}/{name}")
        if not dry:
            lean(root).mkdir(exist_ok=True)
            shutil.copy2(HERE / "workspace" / name, lean(root) / name)
    if not dry:
        shutil.copy2(HERE / "VERSION", lean(root) / "VERSION")
    say(f"version {(HERE / 'VERSION').read_text(encoding='utf-8').strip()} -> {LEAN}/VERSION")
    target = root / "CLAUDE.md"
    block = rules_block(root, language)
    if not target.exists():
        say("write CLAUDE.md from template")
        if not dry:
            target.write_text(block, encoding="utf-8")
        return
    text = target.read_text(encoding="utf-8")
    if MARK_START in text and MARK_END in text:
        new = re.sub(re.escape(MARK_START) + r".*?" + re.escape(MARK_END) + r"\n?", lambda m: block, text, flags=re.S)
        say("CLAUDE.md: workspace rules block refreshed, the rest untouched")
    elif decisions.get("claude_md") == "append":
        new = text.rstrip() + "\n\n" + block
        say("CLAUDE.md: workspace rules block appended")
    else:
        say("CLAUDE.md: left untouched (your choice)")
        return
    if not dry:
        target.write_text(new, encoding="utf-8")


def git_exclude(folder: Path, root: Path, name: str, dry: bool) -> None:
    """
    Add `name` to .git/info/exclude of the repo holding `folder` (searched up to the root)
    """
    for d in [folder, *folder.parents]:
        if (d / ".git").is_dir():
            exclude = d / ".git" / "info" / "exclude"
            rel = (folder / name).relative_to(d).as_posix()
            current = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
            if rel not in current.splitlines() and not dry:
                exclude.parent.mkdir(parents=True, exist_ok=True)
                lines = current.splitlines()
                if EXCLUDE_END in lines:
                    lines.insert(lines.index(EXCLUDE_END), rel)
                else:
                    lines += [EXCLUDE_START, rel, EXCLUDE_END]
                exclude.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return
        if d == root:
            return


def strip_frontmatter(text: str) -> str:
    return re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S).strip()


def migrate_memories(root: Path, memories: list, dry: bool) -> None:
    for cwd, files in memories:
        folder = Path(cwd)
        if not folder.is_dir():
            say(f"memory of {cwd}: folder gone, skipped (python forget.py removes it)")
            continue
        target = folder / "CLAUDE.local.md"
        parts = [f"### {p.stem}\n\n{strip_frontmatter(p.read_text(encoding='utf-8', errors='replace'))}" for p in files]
        section = f"\n## Migrated auto-memory ({time.strftime('%Y-%m-%d')})\n\n" + "\n\n".join(parts) + "\n"
        say(f"memory of {folder.name or cwd}: {len(files)} file(s) -> {target} (originals left in ~/.claude/projects)")
        if not dry:
            head = target.read_text(encoding="utf-8") if target.exists() else f"# {folder.name} - local notes (private, git-excluded)\n"
            target.write_text(head.rstrip("\n") + "\n" + section, encoding="utf-8")
        git_exclude(folder, root, "CLAUDE.local.md", dry)


def backup(path: Path, dry: bool) -> None:
    if path.exists() and not dry:
        bak = path.with_name(f"{path.name}.bak-{int(time.time())}")
        path.rename(bak)
        say(f"backup {bak}")


def is_ours(path: Path, marketplace: str) -> bool:
    """
    A trimmed copy made by fetch_caveman.py / fetch_ponytail.py (its MODIFICATIONS.md names our marketplace)
    """
    mods = path / "MODIFICATIONS.md"
    return mods.exists() and marketplace in mods.read_text(encoding="utf-8", errors="replace")


def is_our_caveman(path: Path) -> bool:
    return is_ours(path, MARKETPLACE)


def shared_copy(root: Path, marketplace: str):
    """
    Another workspace's copy of a plugin, if the machine already uses one: one plugin per machine, or every session would
    run its hooks twice. Returns its folder, or None
    """
    registered = read_json(CLAUDE / "settings.json").get("extraKnownMarketplaces", {}).get(marketplace, {}).get("source", {}).get("path")
    if registered and not under(registered, root) and is_ours(Path(registered), marketplace):
        return Path(registered)
    return None


def shared_caveman(root: Path):
    return shared_copy(root, MARKETPLACE)


def ponytail_files(root: Path, facts: dict, dry: bool) -> Path:
    """
    The trimmed ponytail: this root's own copy, or another workspace's. Its mode is set per folder by bootstrap.py
    (PONYTAIL_DEFAULT_MODE in each settings.local.json), so the user's ponytail config is never touched
    """
    # ponytail's state already in ~/.claude at the first install: --uninstall keeps it (a re-run keeps the first answer)
    cfg = saved_config(root)
    facts["ponytail_state_before"] = (cfg["ponytail_state_before"] if "ponytail_state_before" in cfg
                                      else [n for n in PT_STATE if (CLAUDE / n).exists()])
    shared = shared_copy(root, PT_MARKETPLACE)
    if shared:
        say(f"ponytail shared with another workspace: {shared} (one copy per machine)")
        return shared
    dest = lean(root) / "plugins" / "ponytail"
    if dest.exists() and not is_ours(dest, PT_MARKETPLACE):
        backup(dest, dry)
    say(f"fetch trimmed ponytail -> {dest}")
    if not dry:
        sys.path.insert(0, str(HERE))
        import fetch_ponytail
        fetch_ponytail.fetch(dest)
    return dest


def caveman_files(root: Path, decisions: dict, facts: dict, dry: bool) -> Path:
    shared = shared_caveman(root)
    if shared:
        say(f"caveman shared with another workspace: {shared} (one copy per machine)")
        dest = shared
    else:
        dest = lean(root) / "plugins" / "caveman"
        if dest.exists() and not is_our_caveman(dest):
            backup(dest, dry)
        say(f"fetch trimmed caveman -> {dest}")
        if not dry:
            sys.path.insert(0, str(HERE))
            import fetch_caveman
            fetch_caveman.fetch(dest)
    if read_json(root / ".caveman.json").get("defaultMode") != "caveman":
        backup(root / ".caveman.json", dry)
        write_json(root / ".caveman.json", {"defaultMode": "caveman"}, dry)
    say("caveman ON inside the root (.caveman.json)")
    cfg_path = caveman_config()
    if decisions.get("caveman_scope") == "everywhere":
        say(f"caveman left as you had it outside the root ({cfg_path})")
        return dest
    cfg = read_json(cfg_path)
    # what it was before the first install, so --uninstall can put it back (a file install created is deleted)
    facts["caveman_config_before"] = saved_config(root).get("caveman_config_before") or {
        "existed": cfg_path.exists(), "defaultMode": cfg.get("defaultMode")}
    cfg["defaultMode"] = "off"
    write_json(cfg_path, cfg, dry)
    say(f"caveman OFF elsewhere ({cfg_path})")
    return dest


def user_settings(root: Path, plugin_dir: Path | None, decisions: dict, facts: dict, tmp_in_root: bool, dry: bool,
                  ponytail_dir: Path | None = None) -> None:
    path = CLAUDE / "settings.json"
    if path.exists() and not dry:
        bak = CLAUDE / "backups" / f"settings.json.pre-lean.{int(time.time())}"
        bak.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, bak)
        say(f"backup {bak}")
    d = read_json(path)

    cmd = hook_command(root)
    ss = d.setdefault("hooks", {}).setdefault("SessionStart", [])
    for e in ss:
        kept = [h for h in e.get("hooks", []) if not stale_hook(h.get("command"), root)]
        if len(kept) != len(e.get("hooks", [])):
            e["hooks"] = kept
            say("old SessionStart hook of this root removed")
    ss[:] = [e for e in ss if e.get("hooks")]
    if not any(h.get("command") == cmd for e in ss for h in e.get("hooks", [])):
        ss.append({"hooks": [{"type": "command", "command": cmd, "timeout": 30, "statusMessage": "workspace bootstrap..."}]})
        say("SessionStart hook added")

    if tmp_in_root and decisions.get("tmpdir") != "keep":
        tmp = lean(root) / "tmp"
        if not dry:
            tmp.mkdir(exist_ok=True)
        d.setdefault("env", {})["CLAUDE_CODE_TMPDIR"] = str(tmp)
        say(f"CLAUDE_CODE_TMPDIR = {tmp} (temp files and session scratchpads now stay in the root, from the next session)")

    if plugin_dir:
        if decisions.get("other_caveman") == "disable":
            for k in facts.get("other_caveman", []):
                d.setdefault("enabledPlugins", {})[k] = False
                say(f"{k} disabled (still installed: `claude plugin enable {k}` restores it)")
        facts["old_marketplace_path"] = d.get("extraKnownMarketplaces", {}).get(MARKETPLACE, {}).get("source", {}).get("path")
        d.setdefault("extraKnownMarketplaces", {})[MARKETPLACE] = {"source": {"source": "directory", "path": str(plugin_dir)}}
        everywhere = facts.get("caveman_scope") == "everywhere"
        d.setdefault("enabledPlugins", {})[PLUGIN] = everywhere
        say(f"plugin {PLUGIN} " + ("enabled everywhere" if everywhere else
                                   "registered, off outside the root (bootstrap turns it on in each folder of the root)"))
        script = plugin_dir / "src" / "hooks" / statusline_script()
        stable = CLAUDE / "hooks" / statusline_script()
        if "statusLine" in d:
            say("you already have a statusLine: left untouched")
        elif script.exists() or dry:
            if not dry:
                stable.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(script, stable)
                stable.chmod(0o755)
            d["statusLine"] = {"type": "command", "command": statusline_command(stable)}
            say("caveman status line set")
    if ponytail_dir:
        if decisions.get("other_ponytail") == "disable":
            for k in facts.get("other_ponytail", []):
                d.setdefault("enabledPlugins", {})[k] = False
                say(f"{k} disabled (still installed: `claude plugin enable {k}` restores it)")
        facts["old_pt_marketplace_path"] = d.get("extraKnownMarketplaces", {}).get(PT_MARKETPLACE, {}).get("source", {}).get("path")
        d.setdefault("extraKnownMarketplaces", {})[PT_MARKETPLACE] = {"source": {"source": "directory", "path": str(ponytail_dir)}}
        d.setdefault("enabledPlugins", {})[PT_PLUGIN] = False
        say(f"plugin {PT_PLUGIN} registered, off outside the root (bootstrap turns it on in each folder of the root)")
    write_json(path, d, dry)


def claude_cli(plugin_dir: Path, facts: dict, dry: bool, plugin: str = PLUGIN, marketplace: str = MARKETPLACE,
               old: str | None = None) -> None:
    if dry:
        say(f"would run: claude plugin marketplace add / plugin install {plugin}")
        return
    if not shutil.which("claude"):
        say("claude CLI not found: install the plugin later with "
            f'`claude plugin marketplace add "{plugin_dir}"` and `claude plugin install {plugin}`')
        return
    steps = [["plugin", "marketplace", "add", str(plugin_dir)], ["plugin", "install", plugin, "--scope", "user"]]
    old = old if plugin != PLUGIN else facts.get("old_marketplace_path")
    if old and norm(old) != norm(str(plugin_dir)):   # moved (flat layout): register the new folder
        steps.insert(0, ["plugin", "marketplace", "remove", marketplace])
    for args in steps:
        r = subprocess.run(["claude", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", shell=os.name == "nt")
        say(f"claude {' '.join(args[:3])}: {'ok' if r.returncode == 0 else 'FAILED ' + (r.stderr or r.stdout).strip()[:200]}")


def save_config(root: Path, decisions: dict, facts: dict, with_caveman: bool, tmp_in_root: bool, language: str, dry: bool,
                with_ponytail: bool = True) -> None:
    path = config_path(root)
    cfg = saved_config(root)
    cfg["source"] = str(HERE)   # doctor.py compares the installed tools with this repo
    cfg["language"] = language   # re-runs without --language keep it
    if facts.get("caveman_config_before"):
        cfg["caveman_config_before"] = facts["caveman_config_before"]
    if "ponytail_state_before" in facts:
        cfg["ponytail_state_before"] = facts["ponytail_state_before"]
    for key in ("other_caveman", "other_ponytail"):
        if decisions.get(key) == "root":
            cfg["disabled_in_root"] = sorted(set(cfg.get("disabled_in_root", [])) | set(facts.get(key, [])))
    cfg["ponytail"] = with_ponytail   # bootstrap.py enables it in each folder only when true
    pt_shared = facts.get("ponytail_dir")
    if pt_shared and not under(pt_shared, root):
        cfg["ponytail_dir"] = pt_shared
    else:
        cfg.pop("ponytail_dir", None)
    if tmp_in_root:
        cfg["tmp_in_root"] = decisions.get("tmpdir") != "keep"
    if with_caveman:
        cfg["caveman_scope"] = decisions.get("caveman_scope", cfg.get("caveman_scope", "root"))
    cfg["auto_memory"] = decisions.get("memory") == "keep" if "memory" in decisions else cfg.get("auto_memory", False)
    shared = facts.get("plugin_dir")
    if shared and not under(shared, root):
        cfg["plugin_dir"] = shared
    else:
        cfg.pop("plugin_dir", None)
    unguarded = set(cfg.get("unguarded", []))
    if decisions.get("outside_readers") == "unguard":
        unguarded |= set(facts.get("readers", []))
    cfg["unguarded"] = sorted(unguarded)
    if "outside_readers" in decisions:
        cfg["readers_decided"] = sorted(set(cfg.get("readers_decided", [])) | set(facts.get("readers", [])))
    if "claude_md" in decisions:
        cfg["claude_md"] = decisions["claude_md"]
    if decisions.get("memory") == "migrate":
        migrated = set(cfg.get("migrated_memory", []))
        migrated |= {str(p) for cwd, files in facts.get("memories", []) if Path(cwd).is_dir() for p in files}
        cfg["migrated_memory"] = sorted(migrated)
    write_json(path, cfg, dry)
    say(f"{LEAN}/config.json: {json.dumps(cfg)}")


def migrate_flat_layout(root: Path, plugin_dir) -> None:
    """
    Clean what an older install left in the root: tools, .lean.json, .plugins/caveman, .tmp
    """
    for name in TOOLS:
        old = root / name
        if old.exists() and any(m in old.read_text(encoding="utf-8", errors="replace")[:400] for m in LEGACY_TOOL_MARKS):
            old.unlink()
            say(f"flat layout: removed {name} from the root (now in {LEAN}/)")
    if (root / ".lean.json").exists():
        (root / ".lean.json").unlink()
        say(f"flat layout: .lean.json merged into {LEAN}/config.json")
    old_plugin = root / ".plugins" / "caveman"
    mods = old_plugin / "MODIFICATIONS.md"
    if plugin_dir and old_plugin.exists() and mods.exists() and MARKETPLACE in mods.read_text(encoding="utf-8", errors="replace"):
        shutil.rmtree(old_plugin, ignore_errors=True)
        say("flat layout: old .plugins/caveman removed")
    if (root / ".plugins").is_dir() and not any((root / ".plugins").iterdir()):
        (root / ".plugins").rmdir()
    old_tmp, new_tmp = root / ".tmp", lean(root) / "tmp"
    if old_tmp.is_dir():
        new_tmp.mkdir(parents=True, exist_ok=True)
        left = 0
        for item in list(old_tmp.iterdir()):
            try:
                shutil.move(str(item), str(new_tmp / item.name))
            except Exception:
                left += 1   # in use by a running session
        try:
            old_tmp.rmdir()
            say(f"flat layout: .tmp moved to {LEAN}/tmp")
        except OSError:
            say(f"flat layout: .tmp moved to {LEAN}/tmp except {left} item(s) in use: delete {old_tmp} when no session runs")


def hide_framework(root: Path) -> None:
    """
    Hide the framework's own entries so the root shows only projects (and CLAUDE.md)
    """
    if hide([root / name for name in (LEAN, ".caveman.json", ".claude")]):
        say(f"hidden: {LEAN}, .caveman.json, .claude")


############################################################ UNINSTALL ############################################################

def our_hook(command, root: Path) -> bool:
    return command == hook_command(root) or stale_hook(command, root)


def other_roots(settings: dict, root: Path) -> list[Path]:
    """
    Roots of the other workspaces installed on this machine, read from their SessionStart hooks
    """
    out = []
    for e in settings.get("hooks", {}).get("SessionStart", []):
        for h in e.get("hooks", []):
            c = h.get("command", "")
            m = re.search(r'"([^"]+)/bootstrap\.py" --hook$', c) if isinstance(c, str) else None
            if m and not our_hook(c, root):
                p = Path(m.group(1))
                out.append(p.parent if p.name == LEAN else p)
    return out


def prune(d: dict) -> None:
    for k in [k for k, v in d.items() if v in ({}, [])]:
        del d[k]


def clean_folder_settings(folder: Path, root: Path, dry: bool) -> bool:
    """
    Take out of <folder>/.claude/settings.local.json what bootstrap.py put there; a file left empty is deleted.
    True if something changed
    """
    path = folder / ".claude" / "settings.local.json"
    data = read_json(path)
    if not data:
        return False
    before = json.dumps(data, sort_keys=True)
    perms = data.get("permissions", {})
    if isinstance(perms.get("additionalDirectories"), list):
        perms["additionalDirectories"] = [d for d in perms["additionalDirectories"] if not (isinstance(d, str) and norm(d) == norm(str(root)))]
    for key in ("blockReadsOutsideWorkingDirectories", "blockWritesOutsideWorkingDirectories"):
        perms.pop(key, None)
    prune(perms)
    if data.get("autoMemoryEnabled") is False:
        del data["autoMemoryEnabled"]
    if data.get("plansDirectory") == ".plans":
        del data["plansDirectory"]
    data.get("extraKnownMarketplaces", {}).pop(MARKETPLACE, None)
    data.get("enabledPlugins", {}).pop(PLUGIN, None)
    data.get("extraKnownMarketplaces", {}).pop(PT_MARKETPLACE, None)
    data.get("enabledPlugins", {}).pop(PT_PLUGIN, None)
    for key in PT_ENV:
        data.get("env", {}).pop(key, None)
    for plugin in saved_config(root).get("disabled_in_root", []):
        if data.get("enabledPlugins", {}).get(plugin) is False:
            del data["enabledPlugins"][plugin]
    prune(data)
    if json.dumps(data, sort_keys=True) == before:
        return False
    if not dry:
        if data:
            write_json(path, data, dry)
        else:
            path.unlink()
            if not any(path.parent.iterdir()):
                path.parent.rmdir()
    return True


def remove_team_block(folder: Path, dry: bool) -> bool:
    """
    Take bootstrap.py's team block out of <folder>/CLAUDE.local.md (the user's notes stay; a file left empty is deleted)
    """
    path = folder / "CLAUDE.local.md"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if TEAM_START not in text or TEAM_END not in text:
        return False
    rest = re.sub(r"\n*" + re.escape(TEAM_START) + r".*?" + re.escape(TEAM_END) + r"\n*", "\n", text, flags=re.S).strip()
    if not dry:
        if rest:
            path.write_text(rest + "\n", encoding="utf-8")
        else:
            path.unlink()
    return True


def remove_exclude_block(folder: Path, dry: bool) -> bool:
    """
    Take leanroot's block out of <folder>/.git/info/exclude (the user's own lines stay)
    """
    exclude = folder / ".git" / "info" / "exclude"
    lines = exclude.read_text(encoding="utf-8").splitlines() if exclude.is_file() else []
    if EXCLUDE_START not in lines or EXCLUDE_END not in lines:
        return False
    i, j = lines.index(EXCLUDE_START), lines.index(EXCLUDE_END)
    if not dry:
        rest = lines[:i] + lines[j + 1:]
        exclude.write_text("\n".join(rest) + ("\n" if rest else ""), encoding="utf-8")
    return True


def restore_caveman_config(root: Path, dry: bool) -> str | None:
    """
    Put caveman's user config back as it was before the first install: deleted if install created it
    """
    before = saved_config(root).get("caveman_config_before")
    path = caveman_config()
    cur = read_json(path)
    if not before or cur.get("defaultMode") != "off":
        return None   # not ours, or changed by the user since
    if not before.get("existed") and set(cur) <= {"defaultMode"}:
        if not dry:
            path.unlink()
            if not any(path.parent.iterdir()):
                path.parent.rmdir()
        return f"{path}: removed (install created it)"
    if before.get("defaultMode") is None:
        cur.pop("defaultMode")
    else:
        cur["defaultMode"] = before["defaultMode"]
    write_json(path, cur, dry)
    return f"{path}: defaultMode back to {before.get('defaultMode')!r}"


def remove_rules_block(root: Path, dry: bool) -> str | None:
    target = root / "CLAUDE.md"
    if not target.exists():
        return None
    text = target.read_text(encoding="utf-8")
    if MARK_START not in text or MARK_END not in text:
        return None
    new = re.sub(r"\n*" + re.escape(MARK_START) + r".*?" + re.escape(MARK_END) + r"\n?", "\n", text, flags=re.S).strip()
    if not dry:
        if new:
            target.write_text(new + "\n", encoding="utf-8")
        else:
            target.unlink()
    return "CLAUDE.md: workspace rules block removed" + ("" if new else " (file was only that: deleted)")


def restore_caveman_json(root: Path, dry: bool) -> str | None:
    """
    Remove the root's .caveman.json if install.py wrote it, putting back the file it had backed up, if any
    """
    path = root / ".caveman.json"
    if read_json(path) != {"defaultMode": "caveman"}:
        return None
    baks = sorted(root.glob(".caveman.json.bak-*"))
    if not dry:
        path.unlink()
        if baks:
            baks[-1].rename(path)
    return ".caveman.json: " + (f"restored from {baks[-1].name}" if baks else "removed")


def uninstall(root: Path, yes: bool, dry: bool, cli: bool = True) -> int:
    """
    Undo install.py for one root. Works also when the root folder is already deleted (only ~/.claude/settings.json then)
    """
    if root.is_dir():
        check_root(root)
    path = CLAUDE / "settings.json"
    settings = read_json(path)
    others = other_roots(settings, root)
    market = settings.get("extraKnownMarketplaces", {}).get(MARKETPLACE, {}).get("source", {}).get("path")
    plugin_ours = under(market, root)
    pt_market = settings.get("extraKnownMarketplaces", {}).get(PT_MARKETPLACE, {}).get("source", {}).get("path")
    pt_ours = under(pt_market, root)
    tmp = settings.get("env", {}).get("CLAUDE_CODE_TMPDIR")
    tmp_ours = under(tmp, root)
    has_hook = any(our_hook(h.get("command"), root) for e in settings.get("hooks", {}).get("SessionStart", []) for h in e.get("hooks", []))
    folders = guarded_folders(root) if root.is_dir() else []
    teams = [f for f in project_folders(root) if TEAM_START in ((f / "CLAUDE.local.md").read_text(encoding="utf-8")
                                                                if (f / "CLAUDE.local.md").exists() else "")] if root.is_dir() else []

    print(f"Uninstall from {root}{'  (dry run: nothing is changed)' if dry else ''}\n")
    plan = []
    if has_hook:
        plan.append("~/.claude/settings.json: remove this root's SessionStart hook")
    if tmp_ours:
        plan.append("~/.claude/settings.json: remove CLAUDE_CODE_TMPDIR (temp files go back to the system temp folder)")
    if plugin_ours:
        plan.append(f"remove plugin {PLUGIN}, its marketplace and the caveman status line")
    if pt_ours:
        plan.append(f"remove plugin {PT_PLUGIN} and its marketplace")
    if folders:
        plan.append("settings.local.json: remove the guard settings in " + ", ".join(f.relative_to(root).as_posix() or "." for f in folders))
    if teams:
        plan.append("CLAUDE.local.md: remove the team block in " + ", ".join(f.relative_to(root).as_posix() or "." for f in teams))
    if root.is_dir():
        plan.append("git excludes leanroot added (marked block in .git/info/exclude); caveman's user config as before the install")
        plan.append(f"remove the rules block from CLAUDE.md, the .caveman.json install.py wrote, and {LEAN}/")
    if not plan:
        print("nothing of this root is installed")
        return 0
    for p in plan:
        print(f"  - {p}")
    if plugin_ours and others:
        print(f"\n  note: {', '.join(map(str, others))} use(s) this caveman copy: run install.py on it afterwards to give it its own")
    print("  kept: projects, your notes in CLAUDE.local.md, .lean-team files, chat history (forget.py), ~/.claude/backups")
    if dry:
        return 0
    if not yes:
        if not sys.stdin.isatty():
            raise SystemExit("\nNothing changed. Re-run with --yes to confirm.")
        if input("\nProceed? [y/N] ").strip().lower() not in ("y", "yes"):
            raise SystemExit("aborted: nothing changed")
    print()

    if path.exists():
        bak = CLAUDE / "backups" / f"settings.json.pre-lean-uninstall.{int(time.time())}"
        bak.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, bak)
        say(f"backup {bak}")
    for ours, plugin, mk in ((plugin_ours, PLUGIN, MARKETPLACE), (pt_ours, PT_PLUGIN, PT_MARKETPLACE)):
        if ours and cli and shutil.which("claude"):
            for args in (["plugin", "uninstall", plugin], ["plugin", "marketplace", "remove", mk]):
                r = subprocess.run(["claude", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", shell=os.name == "nt")
                say(f"claude {' '.join(args[:3])}: {'ok' if r.returncode == 0 else 'FAILED ' + (r.stderr or r.stdout).strip()[:200]}")
        cache = CLAUDE / "plugins" / "cache" / mk
        if ours and cache.is_dir():   # `claude plugin uninstall` leaves its cached copy behind
            shutil.rmtree(cache, ignore_errors=True)
            say(f"plugin cache removed: {cache}")
    if pt_ours and not others:   # ponytail's state in ~/.claude: only what the install did not find, never the status line in use
        before = saved_config(root).get("ponytail_state_before") if root.is_dir() else None
        status = str(settings.get("statusLine", {}).get("command", ""))
        for name in PT_STATE:
            p = CLAUDE / name
            if not p.exists():
                continue
            why = ("your statusLine runs it" if name in status else
                   "installed before leanroot recorded it" if before is None else
                   "there before the install" if name in before else None)
            if why:
                say(f"ponytail state kept: {p} ({why})")
                continue
            try:
                if p.is_dir():
                    shutil.rmtree(p)
                elif p.is_file():
                    p.unlink()
                else:
                    continue
                say(f"ponytail state removed: {p}")
            except OSError:
                pass
    if plugin_ours and not others:   # caveman's own state in ~/.claude: gone when empty (forget.py empties it)
        for p in (CLAUDE / ".caveman-sessions", CLAUDE / ".caveman-history.jsonl", CLAUDE / ".caveman-mode-log.jsonl"):
            try:
                if p.is_dir() and not any(p.iterdir()):
                    p.rmdir()
                elif p.is_file() and p.stat().st_size == 0:
                    p.unlink()
                else:
                    continue
                say(f"empty caveman state removed: {p}")
            except OSError:
                pass

    d = read_json(path)   # again: the CLI may have changed it
    hooks = d.get("hooks", {})
    for e in hooks.get("SessionStart", []):
        e["hooks"] = [h for h in e.get("hooks", []) if not our_hook(h.get("command"), root)]
    if "SessionStart" in hooks:
        hooks["SessionStart"] = [e for e in hooks["SessionStart"] if e.get("hooks")]
        prune(hooks)
    if has_hook:
        say("SessionStart hook removed")
    if under(d.get("env", {}).get("CLAUDE_CODE_TMPDIR"), root):
        del d["env"]["CLAUDE_CODE_TMPDIR"]
        say("CLAUDE_CODE_TMPDIR removed (from the next session)")
    if plugin_ours:
        d.get("extraKnownMarketplaces", {}).pop(MARKETPLACE, None)
        d.get("enabledPlugins", {}).pop(PLUGIN, None)
        say(f"plugin {PLUGIN} removed")
        stable = CLAUDE / "hooks" / statusline_script()
        if d.get("statusLine", {}).get("command") == statusline_command(stable):
            del d["statusLine"]
            stable.unlink(missing_ok=True)
            if stable.parent.is_dir() and not any(stable.parent.iterdir()):
                stable.parent.rmdir()   # install made ~/.claude/hooks for the script: no empty folder left behind
            say("caveman status line removed")
    if pt_ours:
        d.get("extraKnownMarketplaces", {}).pop(PT_MARKETPLACE, None)
        d.get("enabledPlugins", {}).pop(PT_PLUGIN, None)
        say(f"plugin {PT_PLUGIN} removed")
    prune(d)
    write_json(path, d, dry)

    for f in folders:
        if clean_folder_settings(f, root, dry):
            say(f"guard settings removed: {f.relative_to(root).as_posix() or '.'}")
    for f in teams:
        if remove_team_block(f, dry):
            say(f"team block removed: {f.relative_to(root).as_posix() or '.'}/CLAUDE.local.md")
    for f in (project_folders(root) if root.is_dir() else []):
        if remove_exclude_block(f, dry):
            say(f"git excludes removed: {f.relative_to(root).as_posix() or '.'}/.git/info/exclude")
    msg = restore_caveman_config(root, dry) if root.is_dir() and not others else None   # others still want it off outside
    if msg:
        say(msg)
    if root.is_dir():
        for msg in (remove_rules_block(root, dry), restore_caveman_json(root, dry)):
            if msg:
                say(msg)
        if lean(root).exists():
            shutil.rmtree(lean(root), ignore_errors=True)
            say(f"{LEAN}/ removed" if not lean(root).exists() else f"{LEAN}/ partly removed (files in use): delete it when no session runs")

    disabled = [k for k, v in d.get("enabledPlugins", {}).items() if k.startswith(("caveman@", "ponytail@")) and v is False]
    if disabled:
        print(f"\nOther caveman / ponytail plugins are disabled ({', '.join(disabled)}): `claude plugin enable <name>` turns one back on")
    if read_json(caveman_config()).get("defaultMode") == "off":   # set before this version, or changed since: not ours to undo
        print(f"caveman's user config ({caveman_config()}) has defaultMode 'off': change it if you use caveman elsewhere")
    print("\nDone. Open a new session: the change applies from there.")
    return 0


LEAN_SKILLS = {"caveman": 7, "ponytail": 3}   # skills the trimmed copies keep
SKILL_ADVICE = {
    "claude.ai sync": '[manual] rarely used? "skillOverrides": {"<skill>": "name-only"} keeps it usable, drops its description',
    "Built-in": '[manual] rarely used? "skillOverrides": {"<skill>": "name-only"} keeps it usable, drops its description',
    "User": "[manual] move each one from ~/.claude/skills to .claude/skills of the project that uses it",
    "Project": "loads only in this project",
}


def context_md(root: Path) -> str:
    """
    Claude Code's own /context, run headless in the root
    """
    r = subprocess.run(["claude", "-p", "--output-format", "json", "--", "/context"], cwd=root, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, shell=os.name == "nt")
    try:
        return json.loads(r.stdout)["result"]
    except (ValueError, KeyError, TypeError):
        raise SystemExit(f"claude -p /context gave no readable result:\n{(r.stdout + r.stderr).strip()[:2000]}")


def tokens(text: str) -> int:
    t = text.strip().lstrip("~").replace(",", "").lower()
    mult = {"k": 1_000, "m": 1_000_000}.get(t[-1:], 1)
    try:
        return int(float(t[:-1] if mult > 1 else t) * mult)
    except ValueError:
        return 0


def audit_report(md: str) -> list[str]:
    """
    /context's markdown -> what each session pays at startup, most expensive first, each with what to do about it
    """
    tables, section = {}, None
    for line in md.splitlines():
        if line.startswith("### "):
            section = line[4:].strip()
            tables[section] = []
        elif section and line.startswith("|") and not set(line) <= set("|-: "):
            tables[section].append([c.strip() for c in line.strip().strip("|").split("|")])
    tables = {k: rows[1:] for k, rows in tables.items()}   # drop each table's header row
    cats = {r[0]: tokens(r[1]) for r in tables.get("Estimated usage by category", []) if len(r) >= 2}
    if not cats:
        raise SystemExit("/context output not recognized (Claude Code changed its format?):\n" + md[:2000])

    items = []   # (tokens, label, advice)
    for name in ("System prompt", "System tools"):
        if name in cats:
            items.append((cats[name], name, "fixed: Claude Code's own"))
    for kind, path, n in (r[:3] for r in tables.get("Memory Files", []) if len(r) >= 3):
        n = tokens(n)
        if "/memory/" in path.replace("\\", "/"):
            advice = "[leanroot] auto-memory goes off, its notes move into the project's CLAUDE.local.md"
        elif kind == "User":
            advice = "[manual] loads in every session on this machine: keep only what applies everywhere"
        elif n > 512:   # ~2 KB, doctor.py's budget for the root CLAUDE.md
            advice = "[manual] over ~2 KB: keep general rules here, move project notes into <project>/CLAUDE.local.md"
        else:
            advice = "ok, under ~2 KB"
        items.append((n, f"Memory: {path}", advice))
    groups: dict[str, list[int]] = {}
    for _, source, n in (r[:3] for r in tables.get("Skills", []) if len(r) >= 3):
        groups.setdefault(source, []).append(tokens(n))
    for source, ns in groups.items():
        plugin = source[len("Plugin ("):-1] if source.startswith("Plugin (") else None
        if plugin in LEAN_SKILLS:
            keep = LEAN_SKILLS[plugin]
            advice = f"[leanroot] trimmed copy keeps {keep} skills" if len(ns) > keep else "[leanroot] already the trimmed copy"
        elif plugin:
            advice = f'[manual] off where unused: "enabledPlugins": {{"{plugin}@<marketplace>": false}} in that folder\'s settings'
        else:
            advice = SKILL_ADVICE.get(source, "")
        items.append((sum(ns), f"Skills: {source} ({len(ns)})", advice))
    listed = {"System prompt", "System tools", "Memory files", "Skills", "Messages", "Free space", "Autocompact buffer"}
    for name, n in cats.items():   # anything else paid at startup (custom agents, MCP tools not deferred...)
        if name not in listed and "deferred" not in name.lower():
            items.append((n, name, ""))
    items.sort(key=lambda i: -i[0])

    out = ["Paid at every session start, most expensive first (tokens, from Claude Code's /context):", ""]
    for n, label, advice in items:
        out.append(f"  {n:>7,}  {label}")
        if advice:
            out.append(f"           {advice}")
    out += ["", f"  {sum(i[0] for i in items):>7,}  total"]

    servers: dict[str, list[int]] = {}
    for _, server, n in (r[:3] for r in tables.get("MCP Tools", []) if len(r) >= 3):
        servers.setdefault(server, []).append(tokens(n))
    if servers:
        deferred = any(k.startswith("MCP tools") and "deferred" in k for k in cats)
        out += ["", "MCP servers" + (" (deferred: only tool names at startup, full descriptions when a tool is used):" if deferred
                                     else " (loaded at startup, counted above):")]
        for server, ns in sorted(servers.items(), key=lambda s: -sum(s[1])):
            out.append(f"  {sum(ns):>7,}  {server} ({len(ns)} tools)")
        out.append('           [manual] not used here? "disabledMcpjsonServers" for .mcp.json servers, or /mcp -> disable')
    if any(source in ("claude.ai sync", "Built-in") for source in groups):
        out += ["", '"skillOverrides" in ~/.claude/settings.json (or a project\'s .claude/settings.local.json), per skill:',
                '  "name-only"            only its name is listed: the model can still pick it, /name still works',
                '  "user-invocable-only"  hidden from the model, /name still works',
                '  "off"                  gone. All of a source: "syncClaudeAiSkills": false, "disableBundledSkills": true']
    out += ["", "Not measured: claude.ai connectors do not load in headless sessions. Run /context in a session to see them."]
    return out


def audit(root: Path) -> int:
    if not root.is_dir():
        raise SystemExit(f"{root} is not a folder")
    if not shutil.which("claude"):
        raise SystemExit("--audit reads Claude Code's own /context: the claude CLI must be on PATH")
    print(f"Audit of {root} (reads only, changes nothing)\n")
    print("\n".join(audit_report(context_md(root))))
    return 0


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    argv = sys.argv[1:]
    language = None
    choices = {}
    while "--language" in argv or "--choose" in argv:
        flag = "--language" if "--language" in argv else "--choose"
        i = argv.index(flag)
        value = argv[i + 1] if i + 1 < len(argv) else ""
        del argv[i:i + 2]
        if flag == "--language":
            language = value
        elif "=" in value:
            k, v = value.split("=", 1)
            choices[k.strip()] = v.strip()
        else:
            raise SystemExit(f"--choose expects KEY=VALUE, got {value!r}")
    flags = {a for a in argv if a.startswith("--")}
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        print(__doc__)
        return 2
    root = Path(args[0]).resolve()
    dry = "--dry-run" in flags
    if "--audit" in flags:
        return audit(root)
    if "--uninstall" in flags:
        return uninstall(root, "--yes" in flags, dry, cli="--no-cli" not in flags)
    with_caveman = "--no-caveman" not in flags
    with_ponytail = "--no-ponytail" not in flags
    check_root(root)
    # once chosen, --tmp-in-root sticks: re-runs without the flag keep it
    tmp_in_root = "--tmp-in-root" in flags or saved_config(root).get("tmp_in_root") is True
    language = language or saved_config(root).get("language") or "English"
    print(f"Workspace root: {root}{'  (dry run: nothing is changed)' if dry else ''}")

    decisions, facts = preflight(root, with_caveman, tmp_in_root, choices, "--yes" in flags, dry, with_ponytail)
    facts["caveman_scope"] = decisions.get("caveman_scope") or saved_config(root).get("caveman_scope", "root")

    copy_tools(root, language, decisions, dry)
    if decisions.get("memory") == "migrate":
        migrate_memories(root, facts["memories"], dry)
    plugin_dir = caveman_files(root, decisions, facts, dry) if with_caveman else None
    facts["plugin_dir"] = str(plugin_dir) if plugin_dir else None
    ponytail_dir = ponytail_files(root, facts, dry) if with_ponytail else None
    facts["ponytail_dir"] = str(ponytail_dir) if ponytail_dir else None
    user_settings(root, plugin_dir, decisions, facts, tmp_in_root, dry, ponytail_dir)
    shared = plugin_dir is not None and not under(str(plugin_dir), root)
    if plugin_dir and "--no-cli" not in flags and not shared:   # a shared copy is already installed
        claude_cli(plugin_dir, facts, dry)
        if facts["caveman_scope"] != "everywhere":   # `claude plugin install` enables it for the user: back to root only
            s = read_json(CLAUDE / "settings.json")
            if s.get("enabledPlugins", {}).get(PLUGIN) is not False:
                s.setdefault("enabledPlugins", {})[PLUGIN] = False
                write_json(CLAUDE / "settings.json", s, dry)
    if ponytail_dir and "--no-cli" not in flags and under(str(ponytail_dir), root):
        claude_cli(ponytail_dir, facts, dry, PT_PLUGIN, PT_MARKETPLACE, facts.get("old_pt_marketplace_path"))
        s = read_json(CLAUDE / "settings.json")   # `claude plugin install` enables it for the user: back to root only
        if s.get("enabledPlugins", {}).get(PT_PLUGIN) is not False:
            s.setdefault("enabledPlugins", {})[PT_PLUGIN] = False
            write_json(CLAUDE / "settings.json", s, dry)
    save_config(root, decisions, facts, with_caveman, tmp_in_root, language, dry, with_ponytail)
    if dry:
        folders = [f.relative_to(root).as_posix() or "." for f in project_folders(root) if any(c.name != ".claude" for c in f.iterdir())]
        off = ", ".join(facts.get("other_caveman", []) * (decisions.get("other_caveman") == "root") +
                        facts.get("other_ponytail", []) * (decisions.get("other_ponytail") == "root"))
        say("bootstrap.py would merge the guard settings into .claude/settings.local.json of: " + ", ".join(folders) +
            " (git repos among them: .plans/, settings.local.json, CLAUDE.local.md git-excluded)" + (f"; {off} turned off there" if off else ""))
    else:
        migrate_flat_layout(root, plugin_dir)
        hide_framework(root)
        subprocess.run([sys.executable, str(lean(root) / "bootstrap.py")], check=False)
    print(f"\nDone. Check it: {PY} \"{lean(root) / 'doctor.py'}\"   (add --live for a real session test)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
