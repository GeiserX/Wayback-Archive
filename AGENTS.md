# Agent Instructions

Keep credentials in environment variables or a vault. Never commit them.

## Project

- `wayback_archive/cli.py`: the `wayback-archive` entry point; loads `.env` from the working directory and runs the download.
- `wayback_archive/config.py`: every setting, read from environment variables (`WAYBACK_URL`, `OUTPUT_DIR`, `MAX_FILES`, ...).
- `wayback_archive/downloader.py`: `WaybackDownloader` and the crawl loop, `download()`. It is one object made of layers, one class per module, and a layer calls only those below it. From the bottom:
  - `address.py`: functions that read an address, for every layer.
  - `base.py`: every attribute a run keeps, the session, the start URL.
  - `urls.py`: what a URL is. `_normalize_url()`, `_is_internal_url()`; `_crawl_url()` resolves a reference. `blocklist.py`: trackers, ads, and which files of other hosts are saved.
  - `paths.py`: `_get_local_path()` chooses where to save each file, `_get_relative_link_path()` writes the link to it. `storage.py`: whole-file writes and the resume state. `summary.py`: what a run prints when it ends.
  - `fetch.py`: `download_file()` fetches one URL, and `_wayback_get()` makes every request to the archive.
  - `content.py`: decoding, minifying, image recompression, URLs in scripts.
  - `css.py`: `_rewrite_css_urls()` rewrites stylesheets. `page.py`: `_process_html()` rewrites pages.
- `wayback_archive/result.py`: `DownloadResult`, what `download()` returns to Python.
- `wayback_archive/terminal.py`: the `print` of the package, which spells out control characters. A module that prints imports it: the built-in one lets an archived page act on the terminal.
- `tests/`: pytest. `tests/conftest.py` has an autouse guard that refuses every connection that is not to localhost, so a test needs mocked responses or a local server.
- `docs/`: the Zensical site (`zensical.toml`), built with `--strict` and checked by `.github/scripts/site-check.py`, so a broken link or a page missing from `nav` in `zensical.toml` fails CI.

Lint, format and test exactly as CI does:

```bash
ruff check wayback_archive tests
ruff format --check wayback_archive tests
mypy wayback_archive
pytest tests/ -q --cov=wayback_archive --cov-fail-under=85
```

`ruff format wayback_archive tests` (without `--check`) fixes the formatting in place.

`wayback_archive/__init__.py` holds `__version__` and must import nothing: the release workflow reads it with no dependencies installed.

## Non-Interactive Shell Commands

**ALWAYS use non-interactive flags** with file operations to avoid hanging on confirmation prompts.

Shell commands like `cp`, `mv`, and `rm` may be aliased to include `-i` (interactive) mode on some systems, causing the agent to hang indefinitely waiting for y/n input.

**Use these forms instead:**
```bash
# Force overwrite without prompting
cp -f source dest           # NOT: cp source dest
mv -f source dest           # NOT: mv source dest
rm -f file                  # NOT: rm file

# For recursive operations
rm -rf directory            # NOT: rm -r directory
cp -rf source dest          # NOT: cp -r source dest
```

**Other commands that may prompt:**
- `scp` - use `-o BatchMode=yes` for non-interactive
- `ssh` - use `-o BatchMode=yes` to fail instead of prompting
- `apt-get` - use `-y` flag
- `brew` - use `HOMEBREW_NO_AUTO_UPDATE=1` env var

External contributors can skip bd and use [GitHub issues](https://github.com/GeiserX/Wayback-Archive/issues).

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:6cd5cc61 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/SYNC_CONCEPTS.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->

## Where the tracker syncs

This repo is public, so its tracker syncs only to the private remote named by `sync.remote` in `.beads/config.yaml`. The block above says sync uses "your git remote". Here that never means this GitHub repo. Don't add it as a Dolt remote and don't push `refs/dolt/*` to it.
