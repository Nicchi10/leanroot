# Workspace tools

`install.py` copies these files into `<workspace>/.lean/`. You run them from there. On macOS / Linux type `python3` instead of `python`.

| File | What it does |
|---|---|
| `bootstrap.py` | Writes the guard settings into every project folder. It runs on its own at the start of every session |
| `doctor.py` | Checks that the setup really works |
| `forget.py` | Removes everything Claude Code keeps about a folder you deleted |
| `lean_os.py` | Everything that differs between Windows, macOS and Linux. The other three import it |

## bootstrap.py

Claude Code does not inherit `settings.json` from parent folders. So each of these folders gets its own `.claude/settings.local.json` (git-ignored), merged with what is already there:

- the root
- every non-empty direct subfolder
- every git repo one level deeper

What it sets:

| Setting | Effect |
|---|---|
| `blockReadsOutsideWorkingDirectories`, `blockWritesOutsideWorkingDirectories` | File tools can't read or write outside the root. Not set in folders listed as `unguarded` |
| `additionalDirectories` = root | Every project can read its siblings |
| `autoMemoryEnabled: false` | Notes live in each project's `CLAUDE.local.md` instead. Not set when `auto_memory` is true |
| `plansDirectory: .plans` | Plan-mode files stay in `<project>/.plans` (git-excluded) instead of `~/.claude/plans` |
| caveman and ponytail marketplaces + plugins | Enabled in each folder (ponytail only when installed) |
| `env` `PONYTAIL_DEFAULT_MODE`, `PONYTAIL_MAP` | ponytail's mode (`ponytail_mode`, default `full`) and codebase map (`ponytail_map`, default off: about 500 tokens per session) from `config.json`, so your own ponytail config does not decide inside the root |
| plugins in `disabled_in_root` (config) | Disabled in each folder, e.g. another caveman you keep using outside the root: inside, only the workspace's tools run |

`CLAUDE.md` is inherited by sub-folders, so it lives once, in the root.

In every git repo it also adds `.plans/`, `.claude/settings.local.json` and `CLAUDE.local.md` to `.git/info/exclude` (local, never committed), so `git add .` can't pick them up. If git already tracks `settings.local.json` or `CLAUDE.local.md`, bootstrap never edits it: the file belongs to the repo. A tracked `settings.local.json` leaves the folder unguarded, and `--check`, `doctor.py` and the session-start message say so.

### Team repos

A repo shared with others has its own `CLAUDE.md`, `.claude/` and formats. To mark it, put an empty `.lean-team` file in its folder (git-excluded, the team never sees it):

```
touch <project>/.lean-team          # Windows: type nul > <project>\.lean-team
python .lean/bootstrap.py
```

bootstrap then puts a short rules block at the top of that folder's `CLAUDE.local.md`, which Claude Code loads only there:

- what others read (tracked files, commits, PRs, review reports) follows the repo's language, style and formats, not caveman
- tracked agent files (`CLAUDE.md`, `AGENTS.md`, `.claude/`) change only when asked
- personal notes go in `CLAUDE.local.md`, never in tracked files

Your notes below the block are kept. Delete `.lean-team` and the next run removes the block. Nothing in the repo itself changes, and other folders pay no tokens for it.

```
python .lean/bootstrap.py              apply to every folder
python .lean/bootstrap.py --check      report only (exit 1 if something is pending)
python .lean/bootstrap.py --clean-tmp  clean .lean/tmp now
```

### New project folders

Claude Code reads settings at startup, before the session-start hook runs. So the best order is:

1. create the folder and put a file in it (a README is enough: a manual run skips empty folders)
2. `python .lean/bootstrap.py`
3. open Claude in it: it is guarded from the first session

If you skip step 2, the hook sets the folder up during the first session, even if the folder is empty. The same happens for a deeper folder: inside a git repo Claude Code reads the repo's `.claude/`, so nothing is needed; elsewhere the hook sets up the folder the session opened in. The agent then tells you, in its first reply, to exit and reopen Claude Code. The guards apply from the second session.

### Temp folder cleanup

With `install.py --tmp-in-root`, `CLAUDE_CODE_TMPDIR` points to `.lean/tmp`. Claude Code puts its session scratchpads there. Shell commands get the same folder as `TEMP`/`TMPDIR`, so pip, npm, Python's `tempfile` and other tools write there too. Claude Code only cleans its own session folders, with each chat's transcript (30 days by default).

So the hook also cleans `.lean/tmp`, at most once a day:

- it deletes anything untouched for `tmp_max_age_days` (default 7)
- a folder counts as touched if anything inside it was touched
- it keeps a session scratchpad while that chat still exists
- it cleans even when the session runs outside the workspace, because `CLAUDE_CODE_TMPDIR` is a user setting and every session on the machine fills that folder

`doctor.py` shows how big the folder is.

## doctor.py

```
python .lean/doctor.py          static checks (free)
python .lean/doctor.py --live   also opens two real Claude sessions (Haiku, a few cents):
                                one inside the root, one outside, and checks what their hooks did
```

Exit 0 means every check passed. Claude Code's settings change fast, so `--live` is the way to know the setup still works on your version. Among other things it reports a broken `CLAUDE_CODE_TMPDIR`, for example after you move or rename the workspace (to fix it, run `install.py` again from the new place).

## forget.py

Run it after deleting a folder, inside the workspace or anywhere else. Sub-folders count too: forgetting `a/` also forgets `a/b`.

```
python .lean/forget.py <folder>           list what would go, then ask
python .lean/forget.py <folder> --yes     no question
python .lean/forget.py <folder> --force   also if the folder still exists (keeps the folder, forgets the rest)
```

It removes chat transcripts, titles and memory, edit checkpoints, saved environments, scratchpads, prompt-history lines, `~/.claude.json` project entries and the permission rules that name the folder. `~/.claude.json` is backed up to `~/.claude/backups` first. Everything else is deleted for good, with no Recycle Bin / Trash.

## .lean/config.json

`install.py`'s preflight writes it. `bootstrap.py` and `doctor.py` read it. You can edit it by hand.

| Key | Meaning |
|---|---|
| `auto_memory` | `true` keeps Claude's auto-memory on |
| `unguarded` | Folders (relative to the root) that legitimately read outside it: no perimeter there |
| `tmp_max_age_days` | Age after which `.lean/tmp` items are deleted (default 7) |
| `tmp_in_root` | Set by `--tmp-in-root` |
| `plugin_dir` | The caveman copy in use, when it belongs to another workspace (one copy per machine) |
| `ponytail` | `true` when ponytail is installed (`--no-ponytail` sets `false`) |
| `ponytail_dir` | The ponytail copy in use, when it belongs to another workspace |
| `ponytail_mode` | `lite`, `full` (default) or `ultra` |
| `ponytail_map` | `true` adds ponytail's codebase map (function and class names) to every session: about 500 tokens, off by default |
| `ponytail_state_before` | ponytail's files already in `~/.claude` at the first install: `--uninstall` keeps them. Missing (installs before 0.4.0): it keeps them all |
