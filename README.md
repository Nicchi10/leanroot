<p align="center">
  <img src="images/logo.png" alt="leanroot - a lean, fenced workspace for AI coding agents" width="200" />
</p>

<h1 align="center">leanroot</h1>

<p align="center">
  <em>A folder where every Claude Code session starts small, stays inside its walls and leaves no clutter behind.</em>
</p>

<p align="center">
  <a href="https://github.com/Nicchi10/leanroot/actions/workflows/tests.yml"><img src="https://github.com/Nicchi10/leanroot/actions/workflows/tests.yml/badge.svg" alt="Tests" /></a>
  <a href="https://opensource.org/licenses/MIT"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-5b21b6" alt="Platform: Windows | macOS | Linux" />
  <img src="https://img.shields.io/badge/python-3.9%2B-5b21b6" alt="Python 3.9+" />
  <img src="https://img.shields.io/badge/for-Claude_Code-5b21b6" alt="For Claude Code" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/CLAUDE.md-%E2%88%9262%25-22d3ee?labelColor=2e1065" alt="Root CLAUDE.md 62% smaller" />
  <img src="https://img.shields.io/badge/plugin_skills-24_%E2%86%92_7-22d3ee?labelColor=2e1065" alt="Plugin skills and agents from 24 to 7" />
  <img src="https://img.shields.io/badge/caveman_on_disk-26_MB_%E2%86%92_0.6_MB-22d3ee?labelColor=2e1065" alt="caveman plugin from 26 MB to 0.6 MB" />
  <img src="https://img.shields.io/badge/ponytail_on_disk-13_MB_%E2%86%92_0.1_MB-22d3ee?labelColor=2e1065" alt="ponytail plugin from 13 MB to 0.1 MB" />
  <img src="https://img.shields.io/badge/auto--memory-off-22d3ee?labelColor=2e1065" alt="Auto-memory off" />
</p>

Every session incurs a cost even before anything is launched, due to everything that gets loaded at startup instructions, memory, descriptions, plugins, and so on. The issue is that much of this material is never actually used.
The goal of this repository is to reduce that cost and keep it contained, every statement provided below is based on concrete, documented measurements.

## What you get

| | How |
|---|---|
| **A perimeter** | Agents cannot read or write files outside the workspace root (Claude Code's own `blockReadsOutsideWorkingDirectories` / `blockWritesOutsideWorkingDirectories`), while every project can still read its siblings |
| **Automatic setup of new projects** | A `SessionStart` hook runs [`bootstrap.py`](workspace/README.md#bootstrappy): a folder you create gets the guard settings by itself, and if they are new for the folder you opened, the agent tells you to restart the session. Settings are not inherited by sub-folders in Claude Code, so each project needs its own copy |
| **One small `CLAUDE.md`** | General rules only, in terse "caveman" style, about 1 KB. Project-specific notes go in that project's own file and load only there |
| **No auto-memory** | The memory system prompt costs tokens in every session, notes live in files you control instead |
| **A trimmed caveman, only inside** | [caveman](https://github.com/juliusbrussee/caveman) makes answers shorter. It’s a fantastic repo, but it comes with things that many people don’t use, plugin skills cannot be hidden one by one, so `fetch_caveman.py` keeps only the mode and a few commands. It is on in the workspace and off outside, where a caveman you already use keeps working |
| **A trimmed ponytail, only inside** | [ponytail](https://github.com/DietrichGebert/ponytail) makes the agent write the least code that solves the task (YAGNI, standard library first). `fetch_ponytail.py` keeps the mode hooks and three skills (`ponytail`, `ponytail-review`, `ponytail-help`), and drops the rules for other agents, the images and the "band" cost ledger, which writes outside the workspace after every turn. Its mode is set per folder of the workspace (`full` by default), so a ponytail config you use elsewhere does not change it inside |

## Measured on test workspace

| | Before | After |
|---|---|---|
| Root `CLAUDE.md` | 2,751 bytes (rules + project map) | 1,044 bytes (rules only) |
| Skills listed by the caveman plugin | 21 skills + 3 agents | 7 skills, 0 agents |
| caveman plugin on disk | 26 MB | 0.6 MB |
| Skills listed by the ponytail plugin | 6 skills | 3 skills |
| ponytail plugin on disk | 13 MB | 0.1 MB |
| Auto-memory section in the system prompt | present | gone |

Sizes are bytes, which do not depend on a tokenizer. To see what these changes cost in tokens on your own setup, run `/context` before and after.

## Install

Requirements: Windows, macOS or Linux, Python 3.9+, git, Node.js (for caveman's and ponytail's hooks), Claude Code.

```
git clone --branch v0.4.0 https://github.com/Nicchi10/leanroot
cd leanroot
python install.py <path/to/workspace> --audit
python install.py <path/to/workspace> --language English
python <path/to/workspace>/.lean/doctor.py --live
```

`--audit` no changes: it runs Claude Code's own `/context` in the workspace (headless, no API call, no cost) and lists what every session pays at startup, most expensive first, each item with what to do about it: `[leanroot]` if the install takes care of it, `[manual]` with the setting to change if it is up to you

`v0.4.0` is the latest release when this was written: take the newest from [Releases](https://github.com/Nicchi10/leanroot/releases). `main` can hold changes not released yet.

On macOS / Linux type `python3` (the hook is written with `python3` too).

`install.py` is safe to re-run, and it backs up `~/.claude/settings.json` first. Before changing anything it runs a preflight against your existing setup and stops on every clash until you decide:

| Clash | Choices (recommended first) |
|---|---|
| another caveman plugin is enabled | turn it off only inside the root (outside it stays as it is) / disable it everywhere (it stays installed) / abort |
| caveman is already on outside the workspace | keep it everywhere / workspace only |
| another ponytail plugin is enabled | turn it off only inside the root (outside it stays as it is) / disable it everywhere (it stays installed) / abort |
| auto-memories exist for projects in the workspace | migrate them into each project's `CLAUDE.local.md` / keep auto-memory / drop |
| the workspace already has its own `CLAUDE.md` | append the rules block (marked, refreshed on re-runs) / keep yours untouched |
| projects already read outside the workspace | leave them unguarded / guard them anyway |

Answer at the prompt, pass `--choose KEY=VALUE`, or `--yes` for every recommended choice. Decisions are saved in `<workspace>/.lean/config.json` and not asked again.

Other options:

- `--no-caveman`, `--no-ponytail`: leave that plugin out (both: perimeter and setup only)
- `--dry-run`: print, change nothing
- `--tmp-in-root`: Claude Code's temp files, session scratchpad included, stay in `<workspace>/.lean/tmp` instead of the system temp folder. It sets `CLAUDE_CODE_TMPDIR`, a **user setting**: sessions outside the workspace use that folder too. Only one workspace per machine can host it

Everything the framework adds goes in one hidden folder, so the root shows only your projects and `CLAUDE.md`:

```
workspace/
  CLAUDE.md          workspace rules (loaded by every session in the workspace)
  .caveman.json      hidden - caveman looks for it walking up the folders
  .claude/           hidden - Claude Code's own settings for the root
  .lean/             hidden - the workspace tools, config.json, plugins/caveman, plugins/ponytail, tmp/
  your-project/
```

### Just trying it

Install into a throwaway folder, **without `--tmp-in-root`**. The hook and the plugins go into your user settings, but outside the workspace the hook does nothing. When you are done:

```
python install.py <path/to/workspace> --uninstall
```

This command allows you to remove the entire test installation, as if it had never been installed.

## How to use

| When | Do |
|---|---|
| **New project folder** | 1. create it and put a file in it (a README is enough) - 2. `python .lean/bootstrap.py` - 3. open Claude in it |
| Daily work | open Claude inside any project of the workspace |
| Project notes | `<project>/CLAUDE.local.md` (template: `templates/project-CLAUDE.local.md`), git-excluded |
| Repo shared with a team | empty `.lean-team` file in it, then `python .lean/bootstrap.py`: team formats win over caveman there, the repo's files stay untouched ([details](workspace/README.md#team-repos)) |
| New release | `git fetch --tags` and `git checkout <tag>` in this repo, then `python install.py <path/to/workspace>` again: the tools in `.lean/` are copies (`doctor.py` tells you when they are stale) |
| Something feels off | `python .lean/doctor.py` (add `--live` for a real session test) |
| Deleted a project | `python .lean/forget.py "<path>"` |
| Done with the workspace | `python install.py <path/to/workspace> --uninstall` |

> **Always run `bootstrap.py` before opening Claude in a new folder:** Claude Code reads settings at startup, so without it the first session in that folder runs unguarded. If you forget, the agent tells you to restart, and the second session is guarded (this is the small price to pay for having a closed environment focused on saving tokens ):)

Details: [`workspace/README.md`](workspace/README.md).

## Further savings this doesn't automate (for now)

The largest fixed cost is often outside your files (`install.py <root> --audit` measures them on your setup):

- **MCP connectors**: every server adds all of its tool descriptions to every session
- **Skills synced from claude.ai** and **bundled skills**: `syncClaudeAiSkills`, `disableBundledSkills` and `skillOverrides` (which works for those, not for plugins)
- **Long sessions**: every turn resends the conversation, `/clear` between tasks
- **Big instruction files**: keep a short "start here" that is always read and move the rest into files read on demand

## Limits

- caveman stays silent in headless `claude -p` sessions by its own design: check its mode in an interactive session
- Paths are compared case-insensitively on Windows and macOS, case-sensitively on Linux (a case-sensitive macOS volume may see false matches)
- Several workspaces on one machine work (install each one). They share one caveman and one ponytail copy, and each hook acts only inside its own root. But with `--tmp-in-root`, every workspace's scratchpads land in the one hosting `CLAUDE_CODE_TMPDIR`, and Claude Code always allows scratchpad writes, so a second workspace writes inside the first. Use `--tmp-in-root` only with a single workspace
- Shell commands are not hard-blocked by the perimeter: Claude Code asks before a command that names an outside path, and `CLAUDE.md` tells the agent not to try
- Claude Code's settings change fast: `doctor.py --live` is the way to know it still works on your version
- Don't put the workspace in the system temp folder (`/tmp`, `/var/folders`): Claude Code doesn't load project `CLAUDE.md` / `CLAUDE.local.md` there
- To leave no trace of a workspace: `install.py <root> --uninstall`, delete the folder, then `python workspace/forget.py <root>` from this repo. Backups of your settings stay in `~/.claude/backups`

## Contributing

Issues and pull requests are welcome, see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see `LICENSE`. Free for personal and commercial use.

## Credits

Caveman by Julius Brussee, Apache-2.0, and ponytail by Dietrich Gebert, MIT: both fetched at install time, not redistributed. See `NOTICE`
