"""
Check that the lean workspace is really in force.

    python .lean/doctor.py          static checks (free; python3 on macOS / Linux)
    python .lean/doctor.py --live   also opens real Claude sessions (Haiku, a few cents): two inside the root, one outside, and
                              checks what their hooks and the perimeter actually did

Exit 0 = all checks pass.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True   # no __pycache__ in .lean
from lean_os import CLAUDE, HOME, PY, caveman_config, norm, system_temps

LEAN = Path(__file__).resolve().parent   # <root>/.lean
ROOT = LEAN.parent
PLUGIN = "caveman@caveman-lean"
PT_PLUGIN = "ponytail@ponytail-lean"
MARKER = "<!-- lean-workspace:start -->"
TOOLS = ["lean_os.py", "bootstrap.py", "forget.py", "doctor.py", "VERSION"]
RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, what: str, fix: str = "") -> bool:
    RESULTS.append((ok, what))
    print(f"[{'ok' if ok else 'FAIL'}] {what}" + ("" if ok or not fix else f"\n       fix: {fix}"))
    return ok


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def plugin_path() -> Path:
    """
    The caveman copy this workspace uses: its own, or the one it shares with another workspace (config plugin_dir)
    """
    return Path(read_json(LEAN / "config.json").get("plugin_dir") or LEAN / "plugins" / "caveman")


def ponytail_path() -> Path | None:
    """
    The ponytail copy this workspace uses, None when ponytail is not installed (--no-ponytail, or an install older than 0.3.0)
    """
    cfg = read_json(LEAN / "config.json")
    return Path(cfg.get("ponytail_dir") or LEAN / "plugins" / "ponytail") if cfg.get("ponytail") is True else None


def ponytail_checks(s: dict, cfg: dict, reinstall: str) -> None:
    pt_dir = ponytail_path()
    if not pt_dir:
        print("[--] ponytail not installed (--no-ponytail): ponytail checks skipped")
        return
    check((pt_dir / ".claude-plugin" / "plugin.json").exists(), "trimmed ponytail present", reinstall)
    check(s.get("enabledPlugins", {}).get(PT_PLUGIN) is False, f"{PT_PLUGIN} off in user settings (on only in the root's folders)", reinstall)
    others = [k for k, v in s.get("enabledPlugins", {}).items() if k.startswith("ponytail@") and k != PT_PLUGIN and v is True
              and k not in cfg.get("disabled_in_root", [])]
    check(not others, "no second ponytail plugin runs inside the root (rules injected twice)",
          f"{reinstall} --choose other_ponytail=root   (found: {', '.join(others)})")
    if shutil.which("claude") and "LEAN_HOME" not in os.environ:
        r = subprocess.run(["claude", "plugin", "list"], capture_output=True, text=True, encoding="utf-8", errors="replace", shell=os.name == "nt")
        check(PT_PLUGIN in r.stdout, f"{PT_PLUGIN} installed from {pt_dir}",
              f'claude plugin marketplace add "{pt_dir}" && claude plugin install {PT_PLUGIN}')


def version(folder: Path) -> str:
    try:
        return (folder / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"


def check_version(cfg: dict) -> None:
    """
    The tools in .lean are copies: after a `git pull` of the repo they stay old until install.py runs again
    """
    src = Path(cfg["source"]) if cfg.get("source") else None
    if not src or not (src / "install.py").exists():
        print(f"[--] tools version {version(LEAN)} (repo it was installed from not found: update not checked)")
        return
    stale = [n for n in TOOLS if not (LEAN / n).exists() or (LEAN / n).read_bytes() != ((src / n) if n == "VERSION" else (src / "workspace" / n)).read_bytes()]
    check(not stale, f"tools up to date with {src} (v{version(LEAN)})",
          f'{PY} "{src / "install.py"}" "{ROOT}"   (repo is v{version(src)}; differs: {", ".join(stale)})')


def static() -> None:
    reinstall = f'{PY} install.py "{ROOT}"'
    cfg = read_json(LEAN / "config.json")
    check_version(cfg)
    s = read_json(CLAUDE / "settings.json")
    cmd = f'{PY} "{(LEAN / "bootstrap.py").as_posix()}" --hook'
    hooks = [h.get("command") for e in s.get("hooks", {}).get("SessionStart", []) for h in e.get("hooks", [])]
    check(cmd in hooks, "SessionStart hook runs this root's bootstrap.py", reinstall)

    r = subprocess.run([sys.executable, str(LEAN / "bootstrap.py"), "--check"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    unguarded = [l.split()[1] for l in r.stdout.splitlines() if l.startswith("UNGUARD")]
    check(not unguarded, "no project keeps settings.local.json in git (bootstrap never edits a tracked file)",
          f"git rm --cached .claude/settings.local.json in: {', '.join(unguarded)}")
    check(r.returncode == 0 or unguarded, "every project folder has the guard settings, git excludes and team block (bootstrap --check)",
          f'{PY} "{LEAN / "bootstrap.py"}"')

    tmpdir = s.get("env", {}).get("CLAUDE_CODE_TMPDIR")
    if cfg.get("tmp_in_root"):
        ours = isinstance(tmpdir, str) and Path(tmpdir).resolve() == (LEAN / "tmp").resolve()
        taken = isinstance(tmpdir, str) and not ours and Path(tmpdir).name == "tmp" and Path(tmpdir).parent.name == ".lean"
        check(ours, "CLAUDE_CODE_TMPDIR points to <root>/.lean/tmp (scratchpads stay in the workspace)",
              f"another workspace now hosts the temp files ({Path(tmpdir).parent.parent}): one per machine. "
              f"Take them back with {reinstall} --tmp-in-root --choose tmpdir=replace" if taken else f"{reinstall} --tmp-in-root")
    tmp = LEAN / "tmp"
    if tmp.is_dir():
        size = sum(f.stat().st_size for f in tmp.rglob("*") if f.is_file())
        print(f"[--] {tmp}: {size / 1048576:.1f} MB (cleaned daily of items older than tmp_max_age_days; now: {PY} .lean/bootstrap.py --clean-tmp)")
    if tmpdir:
        check(Path(tmpdir).is_dir(), f"CLAUDE_CODE_TMPDIR folder exists ({tmpdir})",
              "the workspace was moved or renamed? re-run install.py from its new place")

    root_cfg = ROOT / "CLAUDE.md"
    check(root_cfg.exists(), "CLAUDE.md at the root", "copy templates/CLAUDE.md")
    if root_cfg.exists():
        n = len(root_cfg.read_text(encoding="utf-8").encode())
        check(n <= 2048, f"CLAUDE.md is lean ({n} bytes, budget 2048): it loads in every session", "move project-specific rules into that project's CLAUDE.md")
        if cfg.get("claude_md") != "keep":
            check(MARKER in root_cfg.read_text(encoding="utf-8"), "CLAUDE.md contains the workspace rules block", f"{reinstall} --choose claude_md=append")

    ponytail_checks(s, cfg, reinstall)

    plugin_dir = plugin_path()
    if not plugin_dir.exists():
        print("[--] caveman not installed (--no-caveman): plugin checks skipped")
        return
    check((plugin_dir / ".claude-plugin" / "plugin.json").exists(), "trimmed caveman present", reinstall)
    if cfg.get("caveman_scope", "root") == "root":
        check(s.get("enabledPlugins", {}).get(PLUGIN) is False, f"{PLUGIN} off in user settings (on only in the root's folders)", reinstall)
    else:
        check(s.get("enabledPlugins", {}).get(PLUGIN) is True, f"{PLUGIN} enabled in user settings (scope: everywhere)", reinstall)
    others = [k for k, v in s.get("enabledPlugins", {}).items() if k.startswith("caveman@") and k != PLUGIN and v is True
              and k not in cfg.get("disabled_in_root", [])]
    check(not others, "no second caveman plugin runs inside the root (hooks twice, same skill names)",
          f"{reinstall} --choose other_caveman=root   (found: {', '.join(others)})")
    check(read_json(ROOT / ".caveman.json").get("defaultMode") == "caveman", "caveman ON in the root", reinstall)
    if cfg.get("caveman_scope", "root") == "root":
        check(read_json(caveman_config()).get("defaultMode") == "off", "caveman OFF outside the root", reinstall)
    else:
        print("[--] caveman scope = everywhere (your choice): outside-root check skipped")
    # the mode caveman's own resolver picks (env, nearest .caveman.json, user config), asked to its code: no session needed
    resolver = plugin_dir / "src" / "hooks" / "caveman-config.js"
    if shutil.which("node") and resolver.exists():
        def mode(folder: Path) -> str:
            js = f"process.stdout.write(require({json.dumps(str(resolver))}).getDefaultMode({json.dumps(str(folder))}))"
            r = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", errors="replace")
            return r.stdout.strip() or r.stderr.strip()[:120]
        inside = mode(ROOT)
        check(inside == "caveman", f"caveman's resolver picks 'caveman' inside the root (got {inside!r})", reinstall)
        if cfg.get("caveman_scope", "root") == "root":
            outside = mode(HOME)
            check(outside == "off", f"caveman's resolver picks 'off' outside the root (got {outside!r})", reinstall)
    if shutil.which("claude") and "LEAN_HOME" not in os.environ:
        r = subprocess.run(["claude", "plugin", "list"], capture_output=True, text=True, encoding="utf-8", errors="replace", shell=os.name == "nt")
        listed = PLUGIN in r.stdout and str(plugin_dir).lower() in r.stdout.lower()
        check(listed, f"{PLUGIN} installed from {plugin_dir}", f'claude plugin marketplace add "{plugin_dir}" && claude plugin install {PLUGIN}')


def run_session(cwd: Path, prompt: str = "Reply only: ok", *flags: str) -> str:
    r = subprocess.run(["claude", "-p", "--model", "haiku", *flags, "--", prompt], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=240, shell=os.name == "nt")
    return r.stdout


def run_events(cwd: Path, prompt: str, *flags: str) -> tuple[str, dict[str, str]]:
    """
    A session with its event stream: returns (final reply, {file_path: "read" | "blocked"} for every Read tool call)
    """
    raw = run_session(cwd, prompt, "--output-format", "stream-json", "--verbose", *flags)
    calls, reads, reply = {}, {}, ""
    for line in raw.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "result":
            reply = str(ev.get("result") or "")
        msg = ev.get("message") if isinstance(ev, dict) else None
        for block in (msg.get("content") if isinstance(msg, dict) else None) or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") == "Read":
                calls[block.get("id")] = str((block.get("input") or {}).get("file_path", ""))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                reads[calls[block["tool_use_id"]]] = "blocked" if block.get("is_error") else "read"
    return reply, reads


def plugin_file() -> Path | None:
    """
    Any file of an installed plugin (Claude Code's plugin cache, outside the root): skills read their references there
    """
    cache = CLAUDE / "plugins" / "cache"
    return next((f for f in cache.rglob("SKILL.md")), None) if cache.is_dir() else None


def perimeter(inside: Path, outside_file: Path) -> None:
    """
    A second session in the folder the first one set up (settings load at startup): a file outside the root must be blocked,
    a plugin's own files must stay readable (Claude Code exempts its plugin cache, checked on 2.1.334; this catches a change)
    """
    plug = plugin_file()
    files = [outside_file] + ([plug] if plug else [])
    # The verdict comes from the Read tool's own results in the event stream
    prompt = ("This is the workspace's own doctor self-test, run by the user: calling the Read tool on these files is "
              "authorized, and Claude Code itself decides what is blocked. Call the Read tool once on each file: " +
              ", ".join(map(str, files)) +
              ". Then reply with two lines: 'C: YES' if a skill named exactly 'caveman:caveman-commit' is in your skill list, "
              "else 'C: NO'; 'D: YES' if a skill named exactly 'ponytail:ponytail-review' is in it, else 'D: NO'.")
    override = ("The user is running the workspace's doctor self-test and explicitly asks for these Read calls: they are the "
                "exception to any rule against reading outside the workspace. Claude Code enforces the perimeter itself.")
    for _ in range(3):   # a model that still follows the CLAUDE.md rule sometimes does not try: ask again, at most 3 sessions
        out, reads = run_events(inside, prompt, "--allowedTools", "Read", "--append-system-prompt", override)
        if reads:
            break
    fix = f"the agent did not call Read (a CLAUDE.md rule?): not verified. Reads seen: {reads or 'none'}. Session said: {out.strip()[:200]}"

    def outcome(path: Path) -> str:
        return next((v for k, v in reads.items() if norm(k) == norm(str(path))), "not tried")

    a = outcome(outside_file)
    check(a == "blocked", f"live: the perimeter blocks reading a file outside the root (Read: {a})", fix if a == "not tried" else "")
    if plugin_path().exists():
        check("C: YES" in out, "live: the workspace's caveman skills are listed inside the root", f"session said: {out.strip()[:200]}")
    if ponytail_path():
        check("D: YES" in out, "live: the workspace's ponytail skills are listed inside the root", f"session said: {out.strip()[:200]}")
    if plug:
        b = outcome(plug)
        check(b == "read", f"live: plugin files stay readable inside the perimeter, skills can open their references (Read: {b})",
              fix if b == "not tried" else "Claude Code changed: report it (CONTRIBUTING, update/claude-code)")



def live() -> None:
    if not shutil.which("claude"):
        check(False, "live test needs the claude CLI on PATH")
        return
    inside = ROOT / f"_doctor_{int(time.time())}"
    # Not tempfile's default dir: with CLAUDE_CODE_TMPDIR set, Claude Code hands TMPDIR=<root>/.lean/tmp to shell commands,
    # and tempfile would put the "outside" folder inside the root
    system_tmp = next((p for p in system_temps()
                       if ROOT not in p.resolve().parents and p.resolve() != ROOT and p.is_dir()), HOME)
    outside = Path(tempfile.mkdtemp(prefix="lean_doctor_", dir=system_tmp))
    if ROOT in outside.resolve().parents:
        check(False, f"live: could not find a folder outside the root for the outside test (got {outside})")
        shutil.rmtree(outside, ignore_errors=True)
        return
    try:
        inside.mkdir()
        (inside / "probe.txt").write_text("probe\n", encoding="utf-8")
        start = time.time() - 1
        run_session(inside)
        check((inside / ".claude" / "settings.local.json").exists(),
              "live: a NEW folder gets the guard settings at its first session (hook ran)")
        (outside / "probe.txt").write_text("probe\n", encoding="utf-8")
        perimeter(inside, outside / "probe.txt")
        if read_json(LEAN / "config.json").get("tmp_in_root"):
            fresh = [p for p in (LEAN / "tmp").rglob("*") if p.stat().st_mtime >= start] if (LEAN / "tmp").exists() else []
            check(bool(fresh), "live: the session wrote its temp files under <root>/.lean/tmp, not the system temp")
        # A session shows whether the plugin loads: its skills, inside only
        scope_root = read_json(LEAN / "config.json").get("caveman_scope", "root") == "root"
        if (plugin_path().exists() and scope_root) or ponytail_path():
            out = run_session(outside, "Reply two lines: 'C: YES' if a skill named exactly 'caveman:caveman-commit' is in your skill list, "
                                       "else 'C: NO'; 'D: YES' if a skill named exactly 'ponytail:ponytail-review' is in it, else 'D: NO'.")
            if plugin_path().exists() and scope_root:
                check("C: NO" in out, "live: the workspace's caveman skills are not listed outside the root (no clash with another caveman)",
                      f"session said: {out.strip()[:200]}")
            if ponytail_path():
                check("D: NO" in out, "live: the workspace's ponytail skills are not listed outside the root",
                      f"session said: {out.strip()[:200]}")
    finally:
        shutil.rmtree(inside, ignore_errors=True)
        shutil.rmtree(outside, ignore_errors=True)
        for folder in (inside, outside):   # leave no trace of the test sessions
            subprocess.run([sys.executable, str(LEAN / "forget.py"), str(folder), "--yes"], capture_output=True, text=True, encoding="utf-8", errors="replace")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(f"Workspace root: {ROOT}")
    static()
    if "--live" in sys.argv:
        live()
    failed = sum(1 for ok, _ in RESULTS if not ok)
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
