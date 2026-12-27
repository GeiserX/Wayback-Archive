# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.7.1] - 2026-12-27

You can go on with an unfinished copy of 1.7.0. After that, 1.7.0 itself may not go on with it any more.

### Fixed

- **A Wayback address with a short date is read as the archive reads it.** `/web/2015/` gives the capture closest to the end of 2015, but the run said `Capture date: 1 January 2015`. Now it says `2015`, and the summary has the exact date. If that capture is damaged, the search for another one starts at the end of 2015 too, not in January. `--timestamp 2015` still means January 1, 2015.
- **A copy gets all its links after a run that was killed at a bad moment.** A run could be killed after it linked its pages to files of other hosts, and before it saved its progress. The next run then took those pages for edited ones, and the rest of their files kept their web address. Pages that you edited still stay as they are.
- **`--timestamp` takes the closest good capture also when the closest one is damaged.** The search for another one started at the damaged capture and not at the date you gave, so it could pick one that is further away.
- **The files of a replaced start page come from the right date.** When the replacement of a damaged start page redirected to another date, the run named the wrong date and took the other files from it.
- **A video or other file that the archive has only a piece of is counted under `Incomplete files`.** The copy was called complete.
- **A stylesheet or picture of another host whose address ends in `/?` and a query gets the right file type.** It was saved as `.html`, so browsers could ignore it, and the pictures of such a stylesheet were missing.
- **`--make-www` reads `WWW.` in capital letters.** Links with it led nowhere, and their pictures failed. The same holds for `--make-non-www`.
- **A page that names its old charset with a space, as in `charset = windows-1251`, is no longer garbled.**
- **A site icon without a file type keeps its type with `--single-page` and `--stay-in-path`.** It was saved as `.html`.
- **`-o .` keeps both pages when their names differ only in capital letters.** With `/About.html` and `/about.html`, one replaced the other on most macOS and Windows disks, and the copy was called complete. Other folders had the right names.
- **A missing list of failed files is written later.** If `.wayback-archive-failed.txt` could not be written at the end of a run, for example on a full disk, the same command writes it now, with `--no-fresh` in place of `--fresh`. It still downloads nothing. In the same way it removes an old list.
- **Dates near now are counted in UTC,** as in the archive, and not in the time zone of your computer.

## [1.7.0] - 2026-12-27

### Before you upgrade from 1.6

- **Use a new folder for each new copy.** Many files have a new name in the copy, so a new run does not fit into an old copy. The names are listed under Changed.
- **A folder that already holds files stops the command with status 2.** The tool now writes only into an empty folder, or into one that its progress file knows. 1.6.1 and older deleted that file at the end. So a finished copy of theirs stops the command too. Choose a new folder with `-o`, or use `--fresh` to write into the old one. This includes the default folder `./output`.
- **Finished copies of 1.6.1 can stay.** They open as before. Make a copy again if it has garbled text, pages without styles or missing forum topics, which are fixed now. You can also keep a copy made with 1.6.0 or older, after the check in the Security section of 1.6.1.
- **Unfinished copies cannot be continued.** The command stops with status 2 and leaves the old copy as it is. You can finish a run of 1.6.1 before you upgrade. Do not finish a run of 1.6.0 or older: start again in a new folder.
- **Repeating the command of a finished copy does nothing now.** It used to download everything again. A scheduled job that relies on that needs `--fresh`, or a new folder each time.
- **Seven more variables count, from the environment and from `.env`:** `TIMESTAMP`, `EXCLUDE`, `FRESH`, `QUIET`, `SINGLE_PAGE`, `STAY_IN_PATH` and `EXTERNAL_ASSETS`. Look if you set one of them for another program. The run names the variables that it uses.
- **A bad start address ends with status 2 instead of 1.** See [Exit status](https://geiserx.github.io/Wayback-Archive/usage/#exit-status).
- **Other options stop an unfinished copy.** A run with other options than the first one used to go on, and the copy got a mix of both. Now the command stops with status 2 and names the options to set.
- **The summary has new lines.** Change scripts that read `Download Complete!`, `Files successfully downloaded` or `Files skipped`. In Python, use the result of `download()` instead.
- **A copy takes longer and is larger,** because the tool waits 0.5 seconds between requests and saves files of other hosts. `REQUEST_DELAY` and `EXTERNAL_ASSETS` change that.

### Added

- **Start with the address of the site.** `wayback-archive example.com` takes the newest good capture. `--timestamp 201508` takes the one closest to August 1, 2015. Pasted Wayback addresses work as before.
- **Styles, images and fonts that pages load from other hosts are saved**, in a folder named after the host. They come from the Wayback Machine. Only a file on Google Fonts, `code.jquery.com` or the Squarespace CDN that the archive does not have comes from the live host. Any other missing file keeps its original address. Scripts, frames and pages of other hosts stay online, except the scripts of the Squarespace CDN. These files count toward `--max-files`. Turn it off with `--no-external-assets`. Then Google Fonts and Squarespace files are not saved either, and a missing jQuery of the site is not replaced from `code.jquery.com`.
- `--single-page` saves one page with its files, frames and media. `--stay-in-path` follows only the pages in the start folder and its subfolders. `--exclude REGEX` skips the addresses that match.
- `--fresh` downloads everything again. `--quiet` prints only warnings, errors and the summary.
- **The summary says what you have.** Its title says if files failed, are incomplete or wait. It has the capture date, the range of dates of the files, how many pages and other files were saved, and their size. It says what waits for the next run, and names the sites whose scripts and frames need the Internet. It also says when the start page is empty, and what to do then. Its last line names the file to open. Each failed file has its reason. If more than 50 fail, the full list is in `.wayback-archive-failed.txt`.
- `wayback_archive.download()` returns a `DownloadResult` with `downloaded`, `failed`, `waiting`, `timestamp` and `start_page`.
- The command suggests the right name for a mistyped option, and warns about a name in `.env` that looks like a setting. A line of `.env` that cannot be read stops it, with the number of the line.
- A run prints the elapsed time and the speed between files, and says why and how long it waits.
- After a stop, the advice names what to type: without `--fresh`, with `--no-fresh`, or where `MAX_FILES` is set.

### Changed

- **New file names.** Links in pages and stylesheets follow them.
  - An address without a known file type gets one. A page gets `.html`: `/release/2.0` is `release/2.0.html`, `/old.php3` is `old.php3.html`, and a wiki page about a file is `wiki/File_Cat.jpg.html`. A stylesheet gets `.css`, and a picture gets its own type: `/logo` is `logo.png`.
  - Two addresses with the same name get two files. The first keeps the name and the other gets `~` and 8 characters: `/story` is `story.html`, and a separate `/story.html` is `story~<hash>.html`. The same holds for names that differ only in letter case, or in the way an accent is written, which are one file on most macOS and Windows disks.
  - A name that starts with a dot gets `_` before it: `.a.png` is `_.a.png`. The dot used to be replaced.
  - The session numbers of phpBB (`sid`) are ignored, so each file is saved once.
  - The list of known file types is part of the tool, so the names are the same on every machine.
- **A missing or broken file is looked up once in the index of the Wayback Machine.** Three guessed dates used to be tried. The nearest good capture is found even when it is years away, and the run says from which day it is. For files of other hosts the limit is 25 lookups in a run. Files on Google Fonts and `code.jquery.com` are not looked up.
- The live copy of a file on Google Fonts, `code.jquery.com` or the Squarespace CDN is used only when the archive answered that it has none. If the archive is busy, or its index does not answer, the file waits for the next run. When the version of jQuery that an address names is not on `code.jquery.com` and 3.7.1 is saved in its place, the run says so, also with `--quiet`.
- Stylesheets, scripts and images are fetched before more pages. A short run with `--max-files` saves fewer pages, with their styles.
- `REQUEST_DELAY` is 0.5 seconds by default, applies between redirects too, and is at most 3600. The client identifies itself by name, version and project address. A 429 without a usable `Retry-After` pauses requests for 60 seconds. `Retry-After` counts on a 503 too, up to 120 seconds. A connection that cannot be opened is tried three times more.
- A resumed run downloads files that you deleted, and every file that the archive refused. A missing start page comes first, and without it the copy is not complete and the run ends with status 1. It accepts another way of writing the start address, such as `https://example.com/` for `example.com`. If an option that shapes the copy differs, it stops and names it.
- Only one run at a time can use a folder. Windows and some network disks have no lock for that: there, take care of it yourself.
- A removed link to another site keeps its element and its look, and loses only its address. Links on image maps (`<area>`) follow the same options.
- A script of the site that also reports to Google Analytics stays and works. Only a script that loads or sets up a tracker is removed.
- The Python function `download()` uses `OUTPUT_DIR` when you leave out the output folder. Pass `"./output"` to keep the old location. A `~` at the start of the path means your home folder.
- `idna` 3.22 or newer is now a direct requirement.

### Fixed

Copies that open and read correctly:

- **A copy works when you open it from disk.** Browsers refuse `crossorigin` files there, so many pages had no styles or scripts. `crossorigin`, `integrity`, an old `charset` and a content security policy are removed where they block a saved file.
- **Pages in old Chinese, Japanese, Korean, Thai, Turkish and Hebrew charsets are readable.** One unusual character could turn a whole page into garbled text.
- **Different pages no longer share one file.** Pages that differ only in `t`, `v`, `r`, `h` or another short key, or after a `;`, are separate. A forum with `viewtopic.php?t=12` lost all topics but one. Each size of a Squarespace photo and each Google icon font is a file of its own.
- The links of a page that redirects are read from the address it redirects to. `/docs` that answers as `/docs/` lost every page below it.
- Links to a section of a page work with `www.`, an index page or a base address. The `name` or `id` of a removed link stays, so links that jump to it work.
- Saved scripts and stylesheets no longer hold code of the Wayback Machine, and no longer ask it for files.
- Pages no longer stop with a script error because a tracker was removed. Tracking pixels and frames, Quantcast, StatCounter and the old `urchin.js` are removed too.
- A page keeps the styling of its body when its head ends early.
- Pictures that wait for a script to show them are shown without it. Before, they stayed blank offline when that script came from another site.
- Links that are no web address, such as `te:`, keep the address that the site wrote.

Files that are found:

- Images, media, image maps, Flash films, SVG symbols, lazy-loaded images and fonts with a relative address are saved and linked. So are the images of rollover menus and slide shows. What a script loads by a plain address is saved too, but the address in the script stays as the site wrote it.
- Addresses with a backslash, a line break, spaces, brackets or accented letters are read as a browser reads them, in pages and in stylesheets. One malformed link no longer makes the whole page fail.
- A page is recognised by its content. A PDF, an icon, a feed or JSON at an address without a file type is saved as it is.
- A web font is requested once, and only if the copy uses it. A font recovered from another date keeps its place in the stylesheet.
- A plugin such as `chosen.jquery.min.js` is no longer replaced with a second copy of jQuery. A page's own copy of jQuery, for when the remote one fails, is saved.
- The links of social icons made with WordPress blocks, Elementor or Squarespace are kept.
- An empty file counts as saved. A compressed file that ends early is asked for twice more, and then kept as far as it goes and listed in the summary.

Runs that end well:

- Ctrl-C no longer loses the file in progress. SIGTERM saves the progress too, and ends with status 143. Both print the summary, or one line if nothing was saved yet.
- The next run asks again for files that the archive refused. A streak shorter than five could leave them out for good.
- A full or read-only disk stops the run with status 1 and keeps the last progress. A closed pipe or an output folder that cannot be opened no longer prints a traceback.
- When the archive gives no answer, the error says why: too many requests, unavailable, no answer in time, an answer that was cut off, no connection, or no access to the site. It also says if trying again helps.
- Captures that redirect in a circle are noticed at the first address that comes again, where 31 requests used to follow. If the start page is one, the error says so. An address that the archive never captured is not looked up.
- `--minify-js`, `--minify-css` and `--optimize-images` damage fewer files. They leave a script with a regular expression after `=>` alone, keep the spaces in the file names of a stylesheet, and keep an image that could look different. `--minify-js` can still damage a `//` inside nested template literals: leave it off for such a site. `--optimize-html` no longer ends the run on a page of thousands of nested tags.
- Output works with a limited character set such as Windows cp1252.
- Very long addresses, unusual scripts and fonts of some MB inside a stylesheet no longer hold up a run or fill the memory.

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

[Unreleased]: https://github.com/GeiserX/Wayback-Archive/compare/v1.7.1...HEAD
[1.7.1]: https://github.com/GeiserX/Wayback-Archive/compare/v1.7.0...v1.7.1
[1.7.0]: https://github.com/GeiserX/Wayback-Archive/compare/v1.6.1...v1.7.0
[1.6.1]: https://github.com/GeiserX/Wayback-Archive/compare/v1.6.0...v1.6.1
[1.6.0]: https://github.com/GeiserX/Wayback-Archive/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/GeiserX/Wayback-Archive/compare/v1.4.6...v1.5.0
[1.4.6]: https://github.com/GeiserX/Wayback-Archive/compare/v1.4.5...v1.4.6
[1.4.5]: https://github.com/GeiserX/Wayback-Archive/compare/v1.4.4...v1.4.5
[1.4.4]: https://github.com/GeiserX/Wayback-Archive/compare/v1.4.3...v1.4.4
[1.4.3]: https://github.com/GeiserX/Wayback-Archive/releases/tag/v1.4.3
