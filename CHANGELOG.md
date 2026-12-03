# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The version lives in `VERSION`: `install.py` copies it into `<workspace>/.lean/`, and `doctor.py` reports when the installed tools differ from the repo they came from.

## 0.2.0

- `bootstrap.py`: team repos. An empty `.lean-team` file in a folder adds a rules block to its `CLAUDE.local.md` (team formats win over caveman, tracked agent files untouched), removing the file removes the block
- `bootstrap.py`: `.claude/settings.local.json` and `CLAUDE.local.md` git-excluded in every repo, like `.plans/`, a copy git tracks is never edited, and the folder is reported as not guarded
- `bootstrap.py`: a session no longer asks for a restart when only git excludes were added
- `doctor.py --live`: checks that the perimeter blocks a read outside the root and that plugin files stay readable (skills open their references there)
- `install.py --uninstall`: removes the team block, keeps your notes and the `.lean-team` files
- `install.py`: another caveman plugin can be turned off only inside the root (new recommended choice, `disabled_in_root` in config); outside it keeps working
- `install.py`: `--language` is saved, re-runs keep it (they used to fall back to English)
- `install.py --dry-run`: lists the folders bootstrap would set up
- the workspace's caveman is off in user settings and on in each folder of the root: outside the root none of its skills are listed, a global caveman works as before (unless `caveman_scope` is `everywhere`)
- `bootstrap.py` hook: a session opened in a deeper folder of the root (not inside a git repo, whose settings already reach it) gets that folder set up; `--uninstall` finds those folders too
- `doctor.py`: caveman's mode is checked with caveman's own resolver (`node`); the live check of the mode is gone, since `claude -p` sessions start caveman in `manual` (off) by caveman's design. Live: the workspace's caveman skills are listed inside the root and not outside
- `install.py --uninstall` leaves no trace: removes the plugin cache `claude plugin uninstall` leaves behind, caveman's empty state files, the git excludes it added (now in a marked block of `.git/info/exclude`, your own lines stay) and puts caveman's user config back as it was before the first install (deleted if install created it)
- `forget.py`: matches the real path too (macOS `/var` and `/tmp` are links, so `doctor --live` left its outside folders behind), forgets empty entries of sub-folders (Claude Code's repo-root `memory/`) and the plugin installs Claude Code records per folder in `installed_plugins.json`

## 0.1.0

First versioned release.

- `install.py`: preflight, hidden `.lean/` folder, trimmed caveman, `--tmp-in-root`, `--uninstall`
- `bootstrap.py`: perimeter, auto-memory off, `.plans`, daily `.lean/tmp` cleanup (also from sessions outside the root when it hosts `CLAUDE_CODE_TMPDIR`), restart warning for folders set up mid-session
- `doctor.py`: static and live checks, tools version check
- `forget.py`: removes what Claude Code keeps about a deleted folder
- Windows, macOS and Linux; tests on all three in CI
