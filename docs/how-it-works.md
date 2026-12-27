---
title: "How Wayback Machine crawling, fallbacks, and paths work"
description: "See how the crawler finds files, replaces missing and bad captures with the nearest good one, fetches live only from listed CDNs, and names the saved files."
---

# How it works

1. **The start page.** The tool asks the Wayback Machine for the address and date that you gave. If the capture redirects to another host, because the site moved, the tool says so and saves the site on that host.
2. **Finding files.** It reads the links, styles, scripts, images, media and frames that each page names. It also reads what stylesheets import, what scripts load by a plain address, and addresses in `data-*` attributes. It does not run scripts, so an address that a script puts together is not found.
3. **The order.** Stylesheets go first, then scripts, the images that pages name, the fonts and images that stylesheets name, and last more pages. A run with `--max-files` therefore has few pages, but with their styles.
4. **Missing and bad captures.** A capture can be missing, an error page (403, 404, 5xx) or a Cloudflare challenge page. Then the tool asks the index of the Wayback Machine once for the nearest good capture, which can be years away. See [Other captures](#other-captures).
5. **Rewriting.** The links in the pages and stylesheets become relative paths to the saved files. What a script loads is saved too, but the addresses in the script stay as the site wrote them. A full address (`http://example.com/data.json`) therefore still leads to the live site. The toolbar and the scripts of the Wayback Machine are removed.
6. **Saving.** Each file is written under a temporary name and then renamed, so a file in the copy is always whole. The progress is in `.wayback-archive-state.json` in the folder. It stays there when the copy is complete, so the next run knows what the folder holds. See [Stop and resume](usage.md#stop-and-resume).

## Other captures

- Files on Google Fonts and `code.jquery.com` are not looked up, because [their host is asked](#where-requests-go) instead.
- When the archive says that it never captured an address, the index is not asked.
- For the site itself, a run looks for at most 25 replacements of captures that are an error other than 404, or a challenge page. Missing files have no such limit. For all other hosts together the limit is 25, missing files included. The Squarespace CDN counts as the site itself.
- After 3 lookups in a row without an answer, the run asks the index no more. A file whose lookup got no answer waits for the next run, and the summary counts it. Until then no live host is asked for it either.
- When the start page is replaced, the rest of the site is taken at the date of that capture.
- A row of redirects is given up as soon as it leads back to an address in that row.

## Where requests go

Every file is requested from the Wayback Machine (`web.archive.org`). If it has no copy, the few hosts listed below are asked, and no others. The tool never contacts the archived site itself: the domain may belong to someone else today, and what it serves now is not the archive. The stylesheets, images and fonts that a page loads from other hosts are asked for in the same way (`EXTERNAL_ASSETS`, on by default). Every request has the date of the copy, which is the one you gave or the one of the start page that replaced it. The archive answers with its nearest capture, so a page can be from another year than the files on it. When the Wayback Machine has no good capture of one, the copy keeps its original address. Trackers and ads are left out. Pages, links, iframes and scripts of other hosts are not fetched, except the scripts of the Squarespace CDN. Neither is a file on a bare IP address or a host without a domain, such as `localhost`. A redirect is followed only to a capture on `archive.org` or its subdomains. With any other redirect, the file counts as failed.

The one exception is a short list of well-known hosts. When the Wayback Machine answers that it has no usable copy of a file on one of them, the tool gets the file from that host itself. It does not do so when the archive was busy or could not be reached, or when its index did not answer. Nor does it when that host is the site being copied. The request always uses HTTPS on the default port, and redirects are not followed:

- Google Fonts: `fonts.googleapis.com`, `fonts.gstatic.com`
- jQuery: `code.jquery.com`. It also replaces the site's own `jquery.js`, `jquery.min.js` or a versioned copy such as `jquery-3.6.0.min.js` when that is missing. It takes the version that the address names, or 3.7.1 if there is none or `code.jquery.com` does not have it. The run says so when it saves another version than the address names. `--no-external-assets` turns this replacement off. A script that a page loads from this host stays online, like any script of another host
- Squarespace: `static1.squarespace.com`, `static.squarespace.com`, `images.squarespace-cdn.com`, `sqspcdn.com` and its subdomains

A host matches only exactly or as a subdomain (`assets.sqspcdn.com`), never by containing the name (`sqspcdn.com.example.net`, `sqspcdn.com@10.0.0.1`), and a host with a backslash, `%`, whitespace, a control or a non-ASCII character never matches, since `requests` would connect somewhere else than the name suggests (`evil.com\.sqspcdn.com` goes to `evil.com`). Anything else the Wayback Machine does not have is reported as failed.

No file is read past 512 MiB. A larger one is skipped and reported as failed.

## Waits and retries

[`--request-delay`](configuration.md#pace) is 0.5 seconds by default, with up to 20% variation before each request. Lookups in the index start at least 2.5 seconds apart.

| What happens | What the tool does |
|---|---|
| The archive asks for fewer requests (429) or is down (its own 502, 503 or 504) | Tries up to five more times, after 0, 2, 4, 8 and 16 seconds plus up to a second. If the answer has a `Retry-After`, it waits that long, up to 120 seconds |
| A 429 without a usable `Retry-After` | Waits 60 seconds before the next request |
| No answer in time, or a transfer that is cut off | Tries twice more |
| The connection cannot be opened | Tries again after 1, 2 and 4 seconds |
| The capture itself is an error page | No retry: that is what was captured. The nearest good capture is looked up |

A file that is still refused waits for the next run. After 5 refusals in a row the run stops.

## Where files go

Each URL is stored at its path under the output directory, and every link in the copy points at that same file, relative to the page that holds it, so the copy opens straight from disk.

- A path ending in `/` is stored as `index.html` inside that directory. A path that ends in a known file type (`.png`, `.pdf`, `.zip` and about 280 more) keeps its name. Any other path gets `.html` added, or `.css` or `.js` when it was referenced as a stylesheet or script: `/about` becomes `about.html`, `/index.php` becomes `index.php.html`, `/release/2.0` becomes `release/2.0.html`, and a stylesheet at `/WebResource.axd` becomes `WebResource.axd.css`. A picture whose address has no file type gets the right one: `/logo` becomes `logo.png`. It gets `.html` if a page links it as a page, or if the copy is made with absolute links. A wiki page about a file is a page too: `/wiki/File:Cat.jpg` becomes `wiki/File_Cat.jpg.html`.
- The fragment (`#section`) never changes the file. The query string does, unless every key in it is a cache-buster. For a URL that ends in a file type, and for a stylesheet or script, those keys are `v`, `ver`, `version`, `rev`, `r`, `t`, `ts`, `_`, `cb`, `cache`, `nocache`, `hash`, `h`, `build`, `timestamp` and `cachebuster`: `style.css?ver=5` is `style.css`. For a page only `_`, `nocache` and `cachebuster` count, because a forum puts the topic in `t` (`viewtopic.php?t=12`). So `/page?id=1` and `/page?id=2` are two pages, stored as `page__q<hash>.html` with a different 10-character hash each. The hash covers the query's other keys and values, sorted, so `?a=1&b=2` and `?b=2&a=1` are one file. The suffix goes before the extension: `/index.php?id=3` becomes `index__q<hash>.php.html`, `/thumb.png?w=200` becomes `thumb__q<hash>.png`.
- Text after a `;` in the last part of a path counts like a query (`/a.jpg;w=100` becomes `a__q<hash>.jpg`), except a `jsessionid`, which is ignored. So is the session number (`sid`) that phpBB forums add to their links. When it ends in a file type it is part of the name: `/a;1.html` stays `a;1.html`.
- A path is stored without its percent escapes, `/a%20b.html` as `a b.html`. A folder or file name whose bytes are not UTF-8, as on old Latin-1 and Cyrillic sites, keeps them: `/caf%E9.html` is `caf%E9.html`.
- A Google Fonts stylesheet is stored as `fonts.googleapis.com/css-<hash>.css`, or `icon-<hash>.css` for an icon font, one file per family set. Every file of another host is stored under a folder named after that host (`cdn.example.net/logo.png`), and its query counts as above: each `?format=` size of a Squarespace photo is a file of its own.
- Names are made valid on Windows, macOS and Linux alike, on every OS, so a copy made on one can be moved to another: the characters `<>:"|?*` and control characters become `_`, trailing dots and spaces are removed, and a name Windows reserves (`CON`, `PRN`, `AUX`, `NUL`, `COM1` to `COM9`, `LPT1` to `LPT9`, with or without an extension) gets `_` after it (`nul.txt` becomes `nul_.txt`).
- An archived file is never stored under a name that starts with a dot, where many tools look for their settings, or as part of a git repository: a file or folder name that starts with a dot gets `_` before it (`.thumbs/a.png` is stored as `_.thumbs/a.png`, `.htaccess` as `_.htaccess.html`). Only `.well-known` keeps its name. Links in pages and stylesheets follow the new name. An address that a script builds does not. Files such as `package.json` or `Makefile` keep their names: see [Treat the copy as untrusted](usage.md#treat-the-copy-as-untrusted). For the same reason, a file whose whole stored name would be `HEAD` becomes `HEAD_`. A page at `/HEAD` is `HEAD.html`, like any other page.
- A very long name keeps its first part and its extension, with `~` and 8 characters of a hash in between, so two long names with the same beginning stay apart.
- `.` and `..` segments are resolved the way a web server does, so no URL can write outside the output directory.
- Two different addresses get two files. When the rules above give both the same name, the first one found keeps it and the other gets `~` and 8 characters of a hash: `/story` is `story.html`, and a separate `/story.html` is then `story~<hash>.html`. The same holds for `/a%3Fb.png` and `/a_b.png`, and for a folder of the site that is called like a CDN host.
- Names keep their case. Two URLs that differ only in case (`/Photo.jpg`, `/photo.jpg`) are one file on a disk that does not tell them apart (the macOS and Windows defaults), and the one saved last wins. On macOS the same is true for two ways of writing an accented letter. `/a//b` and `/a/b` are read as one address.

## Project structure

```text
Wayback-Archive/
  wayback_archive/          # Main package
    __init__.py
    __main__.py
    cli.py                  # CLI entry point
    config.py               # Every option and its environment variable
    downloader.py           # The crawl loop
    result.py               # What download() returns
    base.py                 # The state of one run, and the start URL
    urls.py                 # What a URL is: original address, normal form, whose host
    blocklist.py            # Trackers, ads and files of other hosts
    paths.py                # Where a URL is stored, and the links that point there
    fetch.py                # Requests for one file: Wayback, other captures, CDNs
    content.py              # Decoding, minifying, image recompression
    css.py                  # Stylesheets
    page.py                 # HTML pages
    storage.py              # Whole-file writes and the resume state
    summary.py              # What a run prints when it ends
    terminal.py             # Printed text, without control characters
  config/
    requirements.txt        # Runtime dependencies
    requirements-dev.txt    # Development dependencies
  tests/                    # Test suite
  docs/                     # Documentation
  pyproject.toml            # Package metadata, build and pytest configuration
  LICENSE                   # GPL-3.0
  README.md
```

## Dependencies

| Package | Purpose |
|---|---|
| [requests](https://pypi.org/project/requests/) | HTTP client |
| [idna](https://pypi.org/project/idna/) | Match international site names to their Punycode spelling |
| [urllib3](https://pypi.org/project/urllib3/) | HTTP retry policy and error handling |
| [beautifulsoup4](https://pypi.org/project/beautifulsoup4/) | HTML parsing |
| [lxml](https://pypi.org/project/lxml/) | Fast HTML/XML parser |
| [minify-html](https://pypi.org/project/minify-html/) | HTML minification |
| [rcssmin](https://pypi.org/project/rcssmin/) | CSS minification |
| [rjsmin](https://pypi.org/project/rjsmin/) | JS minification |
| [Pillow](https://pypi.org/project/Pillow/) | Image optimization |
| [python-dotenv](https://pypi.org/project/python-dotenv/) | `.env` file support |
