# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The version lives in `VERSION`: `install.py` copies it into `<workspace>/.lean/`, and `doctor.py` reports when the installed tools differ from the repo they came from.

## 0.1.0

First versioned release.

- `install.py`: preflight, hidden `.lean/` folder, trimmed caveman, `--tmp-in-root`, `--uninstall`
- `bootstrap.py`: perimeter, auto-memory off, `.plans`, daily `.lean/tmp` cleanup (also from sessions outside the root when it hosts `CLAUDE_CODE_TMPDIR`), restart warning for folders set up mid-session
- `doctor.py`: static and live checks, tools version check
- `forget.py`: removes what Claude Code keeps about a deleted folder
- Windows, macOS and Linux; tests on all three in CI
