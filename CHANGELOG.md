# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The version lives in `VERSION`: `install.py` copies it into `<workspace>/.lean/`, and `doctor.py` reports when the installed tools differ from the repo they came from.

## Unreleased

- `install.py --audit`: changes nothing, runs `/context` headless in the root and lists the startup cost item by item (skills by source, memory files, system prompt and tools), most expensive first, each with advice: `[leanroot]` or `[manual]` with the setting to change. Skills you rarely use: `skillOverrides` `name-only` keeps them usable and drops their description. MCP servers in their own section: their tools are deferred, only names are paid at startup. claude.ai connectors are not measured (they do not load headless)
- README: Linux checked on a real distribution with a live Claude Code (`doctor.py --live` 26/26). Note that caveman does not activate in `claude -p` sessions
- `fetch_caveman.py`, `fetch_ponytail.py`: the default tag is pinned to its commit (`DEFAULT_COMMIT`). If upstream moves the tag, the fetch stops and nothing is installed. `--commit <sha>` checks another `--ref`
- caveman v4.1.0 -> v5.1.0. v5's new parts (Go compression engine, proxy, other agents) are not in the trimmed copy. In the kept part: `/caveman-init` runs the plugin's own script instead of downloading it from `main`, subagent injection can be scoped (`CAVEMAN_SUBAGENT_MATCHER`), `caveman-compress` validates its output. Same skills, 0.65 MB
- `install.py --uninstall`: removes the `~/.claude/hooks` folder install made for caveman's status line when it is left empty
- `lean_os.py`: caveman's user config is looked up in caveman's own order (`$XDG_CONFIG_HOME`, then `%APPDATA%` on Windows only, then `~/.config`). With `LEAN_APPDATA` set on macOS / Linux, install wrote it where caveman does not read and `doctor` failed
- tests: caveman comes from a fake local repo (`LEAN_CAVEMAN_UPSTREAM`), so install, status line and uninstall run with caveman too
- CI: `upstream` workflow, every Monday and on pull requests that touch the fetch scripts, `install.py` or `workspace/`: fetches the real caveman and ponytail at their pinned commits, installs them into a fake home, runs `doctor.py` and `--uninstall`, and reports newer upstream releases
- `install.py --uninstall`: ponytail's files in `~/.claude` (`.ponytail-active`, `ponytail-modes/`, the status line copy...) are removed only if the install did not find them (`ponytail_state_before` in `config.json`), and never the script your `statusLine` runs. Before, an uninstall deleted a ponytail you already used: its status line script and per-folder modes. Installs made before this keep all of them

## 0.3.0

- ponytail: `fetch_ponytail.py` fetches a trimmed copy (v5.3.3: mode hooks, skills `ponytail`, `ponytail-review`, `ponytail-help`; band ledger, other agents' files and assets dropped, 13 MB to 0.1 MB) into `.lean/plugins/ponytail`
- `install.py`: ponytail registered off in user settings and on in each folder of the root, `--no-ponytail`, preflight clash `other_ponytail` (root / disable / abort), `--uninstall` removes it with its cache and state files
- `bootstrap.py`: ponytail's mode and codebase map set per folder (`PONYTAIL_DEFAULT_MODE`, `PONYTAIL_MAP` from `ponytail_mode`, `ponytail_map` in `config.json`; map off by default)
- `doctor.py`: ponytail checks; live: its skills are listed inside the root and not outside
- `doctor.py --live`: the perimeter checks read the Read tool's real results from the session's event stream (`stream-json`), not the agent's reply: a refusal (a workspace `CLAUDE.md` forbidding outside reads) is reported as not verified instead of passing as blocked, and the session is asked again, at most 3 times
- `forget.py`: removes ponytail's per-folder mode (`~/.claude/ponytail-modes`)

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
