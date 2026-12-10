"""
Fetch ponytail (github.com/DietrichGebert/ponytail) and keep only the lean part.

Why: every skill a plugin ships is listed to the model in every session, and plugin skills cannot be hidden one by one. The full
plugin also ships rules for a dozen other agents, 11 MB of images and a "band" module that writes a cost ledger to
~/.config/ponytail after every turn. This keeps the mode hooks, the status line scripts and three skills

    python fetch_ponytail.py <dest> [--ref v5.3.3] [--commit <sha>]

DEFAULT_REF from the official upstream is pinned to DEFAULT_COMMIT: if upstream moves the tag, nothing is installed.
Another --ref (or LEAN_PONYTAIL_UPSTREAM) is checked only when --commit is given.

<dest> is replaced. Upstream is MIT: its LICENSE is kept and MODIFICATIONS.md states what was removed or changed.
Requires git.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

OFFICIAL = "https://github.com/DietrichGebert/ponytail"
UPSTREAM = os.environ.get("LEAN_PONYTAIL_UPSTREAM") or OFFICIAL   # override: tests only (local fake repo)
DEFAULT_REF = "v5.3.3"
DEFAULT_COMMIT = "7801d061243d7b753bad0e0b3c057cd250b11755"   # the commit DEFAULT_REF points to: change both together
MARKETPLACE = "ponytail-lean"

KEEP_DIRS = [".claude-plugin"]
KEEP_FILES = ["LICENSE"]
# hooks/: the Claude Code hook map and the scripts it runs (the band module and other agents' hook maps are left out)
KEEP_HOOKS = ["claude-codex-hooks.json", "ponytail-activate.js", "ponytail-config.js", "ponytail-instructions.js",
              "ponytail-map.js", "ponytail-mode-tracker.js", "ponytail-runtime.js", "ponytail-subagent.js",
              "ponytail-statusline.ps1", "ponytail-statusline.sh"]
KEEP_SKILLS = ["ponytail", "ponytail-review", "ponytail-help"]   # ponytail = the mode rules, read by the hooks


def pinned(ref: str, expect: str | None) -> str | None:
    """The commit ref must be: the one given, else DEFAULT_COMMIT for DEFAULT_REF from the official upstream"""
    return expect or (DEFAULT_COMMIT if ref == DEFAULT_REF and UPSTREAM == OFFICIAL else None)


def fetch(dest: Path, ref: str = DEFAULT_REF, expect: str | None = None) -> Path:
    dest = dest.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "ponytail"
        r = subprocess.run(["git", "-c", "advice.detachedHead=false", "clone", "--quiet", "--depth", "1", "--branch", ref, UPSTREAM, str(src)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise SystemExit(f"git clone failed: {r.stderr.strip()}")
        commit = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        want = pinned(ref, expect)
        if want and commit != want:
            raise SystemExit(f"upstream {ref} is commit {commit}, expected {want}: the tag moved, nothing installed")
        missing = [s for s in KEEP_SKILLS if not (src / "skills" / s).is_dir()] + [h for h in KEEP_HOOKS if not (src / "hooks" / h).is_file()]
        if missing:
            raise SystemExit(f"upstream {ref} lacks {missing}: update KEEP_SKILLS / KEEP_HOOKS")

        if dest.exists():
            shutil.rmtree(dest)
        (dest / "skills").mkdir(parents=True)
        (dest / "hooks").mkdir()
        for d in KEEP_DIRS:
            shutil.copytree(src / d, dest / d)
        for f in KEEP_FILES:
            shutil.copy2(src / f, dest / f)
        for h in KEEP_HOOKS:
            shutil.copy2(src / "hooks" / h, dest / "hooks" / h)
        for s in KEEP_SKILLS:
            shutil.copytree(src / "skills" / s, dest / "skills" / s)
        dropped = sorted(p.name for p in (src / "skills").iterdir() if p.is_dir() and p.name not in KEEP_SKILLS)

    # plugin.json: only the Claude Code hook map, the band module, its types and its settings (ledger, webhook) go
    pj_path = dest / ".claude-plugin" / "plugin.json"
    pj = json.loads(pj_path.read_text(encoding="utf-8"))
    pj["hooks"] = ["./hooks/claude-codex-hooks.json"]
    pj.pop("types", None)
    pj.pop("userConfig", None)
    pj_path.write_text(json.dumps(pj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    mp_path = dest / ".claude-plugin" / "marketplace.json"
    mp = json.loads(mp_path.read_text(encoding="utf-8"))
    mp["name"] = MARKETPLACE
    mp["description"] = f"Trimmed local copy of ponytail {ref} (mode hooks + review and help skills)."
    mp_path.write_text(json.dumps(mp, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    (dest / "MODIFICATIONS.md").write_text(
        f"# Modifications\n\n"
        f"Derived from {UPSTREAM} at `{ref}` (commit `{commit}`), MIT.\n\n"
        f"- Kept only: {', '.join(KEEP_DIRS + KEEP_FILES)}, hooks {', '.join(KEEP_HOOKS)}, skills {', '.join(KEEP_SKILLS)}.\n"
        f"- Removed from `skills/`: {', '.join(dropped) or 'none'}.\n"
        f"- Removed the band module (`hooks/band`, `claude-band.json`, `ponytail-band-import.js`), commands, other agents' files, "
        f"assets, benchmarks, docs, tests.\n"
        f"- `.claude-plugin/plugin.json`: `hooks` lists only `claude-codex-hooks.json`; `types` and `userConfig` removed.\n"
        f"- `.claude-plugin/marketplace.json`: `name` changed to `{MARKETPLACE}`, `description` changed.\n"
        f"- No source file was edited.\n",
        encoding="utf-8")
    return dest


def main() -> int:
    argv = sys.argv[1:]
    opts = {"--ref": DEFAULT_REF, "--commit": None}
    for o in opts:
        if o in argv:
            i = argv.index(o)
            opts[o] = argv[i + 1]
            del argv[i:i + 2]
    if len(argv) != 1:
        print(__doc__)
        return 2
    ref = opts["--ref"]
    if not pinned(ref, opts["--commit"]):
        print(f"warning: {ref} is not pinned to a commit, pass --commit <sha> to check it", file=sys.stderr)
    out = fetch(Path(argv[0]), ref, opts["--commit"])
    print(f"ponytail {ref} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
