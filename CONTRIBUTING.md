# Contributing

Thanks for helping. Keep changes small and focused: one topic per pull request.

## Issues

Pick one of three types and one area under it. Start the title with both, e.g. `[bug/perimeter] agent reads files outside the root`.

**Bug**: something does not work as documented.

| Area | For |
|---|---|
| `perimeter` | an agent reads or writes outside the workspace root |
| `install` | install.py, the preflight, re-runs, migration from older layouts |
| `bootstrap` | the session-start hook, per-project settings |
| `caveman` | the trimmed plugin, mode on/off, status line |
| `ponytail` | the trimmed plugin, mode, skills |
| `cleanup` | forget.py, `.lean/tmp` cleaning |
| `os` | something that fails on one system only |

Include: OS, Python version, `claude --version`, the steps to reproduce and the output of `doctor.py`.

**New feature**: something the framework does not do yet.

| Area | For |
|---|---|
| `savings` | a new way to cut startup context or tokens |
| `platform` | a new OS or another coding agent |
| `tooling` | new checks, commands or options |

Include: the problem it solves and, for `savings`, how much it saves and how you measured it.

**Update**: something outside the repository changed.

| Area | For |
|---|---|
| `claude-code` | a Claude Code setting or behaviour changed |
| `caveman` | a new caveman version to fetch |
| `ponytail` | a new ponytail version to fetch |
| `docs` | README or CONTRIBUTING out of date, measurements to redo |

Include: what changed, from which version, and a link to the source.

A new caveman or ponytail version changes `DEFAULT_REF` and `DEFAULT_COMMIT` together in its fetch script. Get the commit with `git ls-remote <upstream> 'refs/tags/<tag>*'`: for an annotated tag it is the `^{}` line.

## Branches

Name the branch after the area you change plus a short description:

```
<area>/<short-description>
```

Areas: `install`, `bootstrap`, `doctor`, `forget`, `os` (`lean_os.py`), `caveman` (`fetch_caveman.py`), `ponytail` (`fetch_ponytail.py`), `templates`, `docs`.
Examples: `forget/scratchpads-on-linux`, `docs/install-steps`.

## Pull requests opened with AI agents

Welcome, provided that a human has reviewed every change before opening the pull request. Please specify in the description which agent was used and confirm that you have reviewed the result. Automatically generated pull requests that have not been reviewed will be closed immediately!

## Testing

A pull request is merged only if it was tested with a positive outcome and passes every test in the repository at the time it is opened, including any added after this file was written.

At minimum:

- `python -m unittest discover -s tests -v` passes (CI runs it on Windows and Linux with Python 3.9 and 3.13, on macOS with 3.13). New behaviour comes with a test in `tests/`
- install into a throwaway workspace with a fake home, never your real `~/.claude`:
  set `LEAN_HOME`, `XDG_CONFIG_HOME` and `LEAN_APPDATA` to empty test folders (`LEAN_OS=windows|mac|linux` forces a system), then run
  `install.py <test-root> --yes --tmp-in-root --no-cli` twice (the second run must change nothing)
- `python <test-root>/.lean/doctor.py` passes every check
- for changes to hooks, settings, caveman or ponytail: `doctor.py --live` on a real install
- say in the pull request which OS you tested on and paste the doctor output

## Code

- Python 3.9+. External libraries are fine if listed in `requirements.txt` and documented in the README (what they are for, which script needs them). The hook runs `bootstrap.py` with the system interpreter, so its dependencies must be installed there: prefer the standard library for `workspace/` scripts: let’s not add unnecessary complexity
- Every Windows / macOS / Linux difference goes in `workspace/lean_os.py`, not in the other scripts
- Never write outside the workspace root or `~/.claude`, and back up user files before changing them
- New measurements in the README must be reproducible: say what was measured and how
- caveman and ponytail are fetched at install time, never committed to this repository
- A change users will notice bumps `VERSION` (semver) and adds a line to `CHANGELOG.md`
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`...)

## Writing style

README and other files for people: plain prose. Files read by agents (`templates/CLAUDE.md`, `CLAUDE*.md`): terse caveman style, facts only.

## License

By contributing you agree that your work is released under the MIT license of this repository.
