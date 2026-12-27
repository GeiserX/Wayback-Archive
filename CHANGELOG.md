# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.6.1] - 2026-12-27

### Security

- **Copies made with 1.6.0 or older are not cleaned, and running 1.6.1 over them does not clean them either.** A file called `HEAD` or a `.git` folder inside such a copy came from the archived site. Delete the copy, or that file, before you run git in it. Do not finish an interrupted 1.6.0 run: start again in a new folder.
- The documentation told you to run `cd my_website && python3 -m http.server`. That runs a file such as `http.py` if the archived site had one. Run `python3 -m http.server -d my_website` from outside the copy. [Usage](https://geiserx.github.io/Wayback-Archive/usage/#treat-the-copy-as-untrusted) lists the other things not to run in a copy you do not trust.
- A link with `..` in it (`http://site/../../../save/http://other/`) no longer reaches another page of web.archive.org or another site's capture. The dots are resolved first, as a browser does.
- A crafted link to a Google Fonts or Squarespace host can no longer place a file outside that host's folder, or replace an output folder that is a symbolic link.
- An archived page can no longer turn the copy into a git repository, whose settings can make `git status` run a command, or change the `.git` folder of a copy you keep in git. It can no longer plant the settings of another tool either (`.hg`, `.npmrc`, `.vscode`, `.htaccess`). A dot at the start of a file or folder name becomes `_`, except in `.well-known`, and a file whose whole name would be `HEAD` is stored as `HEAD_`. A site page called `/HEAD` or `/config` keeps its name. Links in pages and stylesheets follow the new names. An address that a script builds does not, and neither does a relative address in an attribute that the tool leaves as written, such as `data-src` or `poster`.
- Only this tool's own settings are read from `./.env`. A `.env` that came with a downloaded folder could set the proxy or the certificates of every request. **If your `.env` sets `HTTPS_PROXY`, `REQUESTS_CA_BUNDLE` or another variable that is not on the [Configuration](https://geiserx.github.io/Wayback-Archive/configuration/) page, set it in the environment instead.** The command prints a note when it ignores a proxy or certificate setting.
- An archived file can no longer replace the saved progress of a run. A name that differs only in letter case (`.WAYBACK-ARCHIVE-STATE.JSON`) got past the check on macOS and Windows. Names of the tool's temporary `.wayback-archive-*.part` files are covered too.
- A page, stylesheet or script of a few KB can no longer stall a run for minutes. Several patterns took time that grew with the square or the cube of a run of spaces, brackets or unclosed comments. The search for the charset of a page is one of them, and a page can no longer name `punycode` as its charset. Links in deeply nested tags, an external link around thousands of elements and a `<base href>` of thousands of characters are others. A base over 2,048 characters is ignored. A page stored about a thousand folders deep took minutes on Linux too.
- A redirect from the Wayback Machine to another host is no longer followed. The request used to go out first, and only its answer was refused. The body of a redirect is no longer read whole, so it cannot get around the 512 MiB limit. A redirect to a page of the archive that is not a capture, such as `/save/` or a notice, is not followed either.
- A login in your `~/.netrc` is no longer sent with the requests, not even one under `default`. `HTTPS_PROXY` and `REQUESTS_CA_BUNDLE` work as before.
- A URL or an error text from an archived page can no longer send control characters to your terminal, where they could clear the screen or fake a line of the summary. They are printed spelled out, such as `\x1b`.

### Changed

- The minimum versions of four dependencies are higher: `urllib3` 2.8.1, `requests` 2.33.0, `Pillow` 12.3.0 (13.0.0 from Python 3.11 on) and `beautifulsoup4` 4.12.3. With `beautifulsoup4` 4.12.0 a start page of deeply nested tags ended the run, and 4.12.1 and 4.12.2 leave an empty `<a>` around the text of a removed link. With `urllib3` 2.0.0 an answer of 658 bytes could take 940 MB of memory, past the limit on the size of a file.

### Fixed

- Every refusal by the Wayback Machine now counts toward the stop after 5 in a row. A refusal at another timestamp after a 404, of a better capture, or in the middle of a transfer used to mark the file as missing, so an outage could end as a "complete" run with files lost for good. When 5 requests in a row are refused, the run stops and the next run tries those files again, after the rest of the queue. They used to go first, so 5 damaged captures next to each other stopped every run at the same place.
- A transfer cut off halfway is tried again, up to two times.
- The check for broken fonts in a stylesheet stops at the first refusal. A stylesheet with 40 fonts used to send 40 refused requests before the run could stop. The check also respects `MAX_FILES`, and no longer downloads images named in the stylesheet.
- A refused request is also retried, with the same waits, after a redirect to `archive.org` or to an `http://` address of the Wayback Machine.
- A CDN address that ends in `/` is stored as `index.html` in its folder. It used to take the folder's name, and then no file in that folder could be stored.
- A page or stylesheet that names something other than a text encoding as its charset (`hex`, for example) is processed instead of failing.
- A relative `url()` in a stylesheet follows its file when the file is stored under another name. `url(i.png?abc)` pointed at `i.png`, but the file is `i__q<hash>.png`.
- A `./.env` that is not UTF-8 text is a usage error with exit code 2, not a Python traceback.
- A folder named like the tool's temporary files (`.wayback-archive-1.part`), which 1.6.0 could store, no longer stops every later run in that folder.
- With `REMOVE_EXTERNAL_LINKS_REMOVE_ANCHORS` on, a page with a link nested inside a deleted link is processed instead of failing.
- A `Retry-After` header that is neither a number nor a date no longer switches the retries off.
- A `<meta http-equiv="refresh">` whose address holds a line break is followed, as browsers do.

## [1.6.0] - 2026-10-27

### Added

- Command-line flags for every option: `wayback-archive URL [options]` with `-o/--output-dir`, `--max-files`, `--request-delay`, `--version` and an on/off pair for each boolean (`--minify-css` / `--no-minify-css`). A flag wins over the environment, the environment over `./.env`. `--help` works without a URL (#75).
- A Python API: `wayback_archive.download(wayback_url, output_dir="./output", **options)` (#75).
- `REQUEST_DELAY` / `--request-delay`: seconds to wait, give or take 20%, before every Wayback request (default 0) (#74, #75).
- Resume: an interrupted run (Ctrl-C, the Wayback Machine throttling, a `MAX_FILES` stop) saves its progress to `OUTPUT_DIR/.wayback-archive-state.json`, and running the same command again carries on where it stopped instead of starting over (#76).
- The final summary lists the failed URLs, up to 50 (#76).
- Docker image on Docker Hub: `drumsergio/wayback-archive:<version>` and `:<major>.<minor>`, for amd64 and arm64. It runs as a non-root user and writes to `/output`. There is no `:latest` tag (#73). Its Docker Hub page follows README.md.
- Python 3.13 and 3.14 are supported and tested; the test suite also runs on Windows and macOS (#73).
- Each release attaches its wheel and sdist to the GitHub release (#73).

### Changed

- **Behaviour change: `OPTIMIZE_HTML` now defaults to off.** minify-html removed the visible space between inline elements and collapsed text styled `white-space: pre`, and no minify-html option avoids it. Set `OPTIMIZE_HTML=true` (or `--optimize-html`) to minify as before (#77).
- CSS minification (`MINIFY_CSS`) uses `rcssmin` instead of `cssmin`, which broke `calc()` and `@supports` rules (#77).
- Exit statuses: 0 done, 1 the run failed, 2 bad arguments or settings (a missing URL, a misspelled boolean such as `REMOVE_ADS=ture`), 130 on Ctrl-C. A misspelled boolean used to run silently with the wrong setting, and Ctrl-C used to exit 1. Only `./.env` is read, not one in a parent directory (#75).
- A page whose URL has a query string (`page?id=1`, `index.php?id=3`) gets its own file (`page__q<hash>.html`) instead of overwriting the first variant; a query of cache-busters only (`v`, `ver`, `_`, `t`, ...) still maps to the plain name (#72).
- File names are valid on every filesystem: `<>:"|?*` and control characters become `_`, trailing dots and spaces go, names Windows reserves (`CON`, `nul.txt`) get `_` after the stem, and an over-long name is shortened instead of failing (#72).
- `WAYBACK_URL` is matched case-insensitively and trimmed, and `https:/host` is accepted (#72).
- Wayback's own 502, 503 and 504 are retried like a 429: up to 5 times, waiting 0, 2, 4, 8 and 16 seconds plus jitter, or as long as `Retry-After` asks, up to 120 seconds. A brief outage no longer loses files (#74).
- Rewrite fidelity: a reference to another site (a CDN image, an embedded video, a CSS `url()`) points at its real address instead of a Wayback path; HTML comments are kept, IE conditional comments included, and only Wayback's own are removed; only Wayback's own inline scripts are removed; text attributes such as `alt` and `title` are left as written; CSS `url()` keeps its `#fragment`; font clean-up touches only `@font-face` blocks and leaves a legacy-only font its source (#77).
- `OPTIMIZE_IMAGES` keeps ICC profiles, EXIF and progressive JPEG encoding, and leaves lossless WebP and animated images alone (#77).
- Every file is written to a temporary name and renamed into place, so a run killed mid-write never leaves a truncated file (#76).
- Dependency floors are the oldest versions the tool works with (for example `requests>=2.32.0`, `Pillow>=10.0.0`), so installing it no longer forces upgrades of packages you already have (#73).
- PyPI metadata: Internet and Archiving topics instead of Build Tools, keywords, and links to the documentation, this changelog and the issue tracker (#73).

### Fixed

- SVG images that start with `<!DOCTYPE svg` are kept instead of being dropped as corrupted fonts, and old latin-1 pages keep characters they used to lose (#74).
- A run whose start page was saved raw but could not be processed now exits 1 instead of reporting success (#76).
- `Files skipped (duplicates)` counts duplicates; it was always 0 (#76).

### Security

- Every file the tool saves comes from web.archive.org or the live-CDN allowlist (Google Fonts, `code.jquery.com`, the Squarespace CDN): a Wayback answer that redirected to another host is refused, a host such as `evil.com\.fonts.gstatic.com` no longer passes the allowlist, and a live CDN fetch goes over HTTPS on the default port only (#74).
- No response body larger than 512 MiB is read (#74).
- Every GitHub Actions workflow runs with a read-only token by default and uses actions pinned to a commit (#73).
- A manual run of the release workflow builds and checks the package but never publishes it (#73).
- PyPI releases use Trusted Publishing with attestations: no PyPI token is stored anywhere.

## [1.5.0] - 2026-09-30

### Security

- A page could make the tool fetch an arbitrary host directly, for example `http://web.archive.org@169.254.169.254/`, and save the response (#55). Every 1.4.x version is affected; upgrade to 1.5.0.

### Changed

- The live site is no longer used to fill gaps: a file the Wayback Machine does not have is reported as failed. Only Google Fonts, `code.jquery.com` and the Squarespace CDN are ever fetched live.
- Python 3.10 or newer is required.
- The command exits 1 when nothing was saved, when `WAYBACK_URL` is malformed, and when the Wayback Machine refuses 5 requests in a row.
- `MAX_FILES` bounds attempts, and a value that is not a positive integer is an error.
- Server-side pages are stored as `<name>.php.html`.

### Removed

- `KEEP_REDIRECTIONS`, which never did anything.

### Fixed

- Relative links were requested as hostnames, so many sites archived as a mix of unrelated pages and failures (#56).
- A capture that is a Cloudflare challenge or a server error is replaced by the nearest capture with status 200 (#48, #57).
- Pages that are not UTF-8 keep their accented characters (#56).
- The font clean-up no longer deletes neighbouring CSS rules, and runs in linear time (#55).
- The site's own scripts and images are no longer removed as ads, trackers or toolbar code; `srcset`, fragment links, `data-*` JSON, `<base href>`, SVG sprites and media elements are handled, and the files they point at are downloaded (#58).
- A missing file costs at most 5 requests instead of 15, and HTTP 429 is retried with backoff (#57).
- Ctrl-C stops the run, and `.env` is read from the directory the command runs in (#57).
- `OPTIMIZE_IMAGES` keeps transparency, animation and icons (#58).

## [1.4.6] - 2026-08-20

### Fixed

- The sdist on PyPI contained no code, so `pip install --no-binary :all: wayback-archive` failed on every earlier release. Metadata moved to a root `pyproject.toml`, and the release workflow installs the sdist in a clean environment before uploading.

## [1.4.5] - 2026-08-20

### Fixed

- A stylesheet imported without `url()` (`@import "theme.css";`) was downloaded but the reference still pointed at the live site.
- A resource whose URL has no file extension was requested in the wrapped replay form; it now gets the `cs_`, `js_` or `im_` form that matches what referenced it.

## [1.4.4] - 2026-08-19

### Fixed

- Stylesheets and scripts served from a URL without a file extension were saved as HTML, wrapped in `<body>`, and their `@import` targets were never downloaded. The element that references a resource now decides its kind, its saved extension and its content type.

## [1.4.3] - 2026-08-19

### Fixed

- Directory-style pages (`/blog/`, `/about/`) all wrote to the root `index.html`, so a multi-page site could archive down to one file. Re-archive any site saved with an earlier version.
- Inline `style="...url(...)"` references kept pointing at the live site.
- Links to files whose names hold `#` or `?`, stylesheet `url()` paths, CDN root URLs and extensionless assets could point at a file that was never written.

This changelog omits releases before 1.4.3.

[Unreleased]: https://github.com/GeiserX/Wayback-Archive/compare/v1.6.1...HEAD
[1.6.1]: https://github.com/GeiserX/Wayback-Archive/compare/v1.6.0...v1.6.1
[1.6.0]: https://github.com/GeiserX/Wayback-Archive/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/GeiserX/Wayback-Archive/compare/v1.4.6...v1.5.0
[1.4.6]: https://github.com/GeiserX/Wayback-Archive/compare/v1.4.5...v1.4.6
[1.4.5]: https://github.com/GeiserX/Wayback-Archive/compare/v1.4.4...v1.4.5
[1.4.4]: https://github.com/GeiserX/Wayback-Archive/compare/v1.4.3...v1.4.4
[1.4.3]: https://github.com/GeiserX/Wayback-Archive/releases/tag/v1.4.3
