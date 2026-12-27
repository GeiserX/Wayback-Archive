---
title: "CLI flags, environment variables, and .env options"
description: "Reference for every CLI flag, environment variable, and .env setting: output directory, minification, tracker removal, link rules, and request delay."
---

# Configuration

Give an option as a command-line flag, as an environment variable, or in a `.env` file. If you use more than one, the flag wins over the environment variable, and the variable wins over `.env`.

```bash
wayback-archive example.com -o my_website --no-remove-clickable-contacts
```

Each on/off option has two flags: `--minify-css` turns it on and `--no-minify-css` turns it off. As a variable it takes `true`, `false`, `1`, `0`, `yes`, `no`, `on` or `off`. An empty variable means the default. A value that is not valid stops the command before anything is downloaded.

Choose the options before the first run. Most of them change how the saved pages are written, so a copy that is already begun cannot take a new value. A change needs a new download into another folder. Only `--max-files`, `--request-delay` and `--quiet` can change between runs.

## The .env file

A file called `.env` in the folder where you run the command, one setting on each line:

```text
WAYBACK_URL=example.com
OUTPUT_DIR=./my_website
MAX_FILES=50
REMOVE_CLICKABLE_CONTACTS=false
```

Only the variables on this page are read from it. The command warns you about a name that looks like one of them, such as `MAX_FILE`. If it cannot read a line, it stops and gives the number of that line. Set anything else, such as `HTTPS_PROXY` or `REQUESTS_CA_BUNDLE`, in the environment itself.

Read a `.env` that came from someone else before you run the command in its folder. It can choose where the files go, your home folder included, and which site is downloaded.

## Required

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `URL` (first argument) | `WAYBACK_URL` | none | Domain, HTTP or HTTPS URL, or Wayback Machine URL |

## Capture date

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `--timestamp` | `TIMESTAMP` | latest | Take the good capture closest to this date, for example `20051231`, or `2005` for 1 January 2005. Not for a Wayback Machine URL, which has its own date. [How to see the dates of a site](usage.md#choose-a-date) |

## Output

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `-o`, `--output-dir` | `OUTPUT_DIR` | `./output` | Folder for the copy. Use one for each site |
| `--fresh` | `FRESH` | `false` | Download everything again, also when the copy is complete or the folder holds something else. Files with the same name are replaced and the others stay. Leave it out when you resume |
| `--quiet` | `QUIET` | `false` | Print only warnings, errors and the summary |

## Crawl limits

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `--single-page` | `SINGLE_PAGE` | `false` | Save the start page with its files and frames. Links to other pages of the site become text |
| `--stay-in-path` | `STAY_IN_PATH` | `false` | Follow pages only in the start folder and its subfolders. Files that those pages use, and documents such as PDFs that they link, can come from elsewhere on the site |
| `--exclude` | `EXCLUDE` | none | Skip addresses that match a [Python regular expression](https://docs.python.org/3/howto/regex.html), pages and files. Repeat the flag for more, write one per line in the variable, or give a list in Python. A pattern for the site matches with and without `www.` |
| `--max-files` | `MAX_FILES` | unlimited | Stop after trying this many files. The number is for the whole copy: failed files and those of earlier runs count too |

## Optimization

These make the copy smaller. On a modern site, whose files are already compressed, the gain can be about 1%.

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `--optimize-html` | `OPTIMIZE_HTML` | `false` | Minify HTML with `minify-html`. It changes how pages look: it drops the space between inline elements such as `<span>a</span> <span>b</span>` and collapses text styled `white-space: pre`. It also removes HTML comments |
| `--optimize-images` | `OPTIMIZE_IMAGES` | `false` | Recompress still images in their own format. The original stays when the new file is not smaller or could look different, as for animated images, CMYK JPEGs and some transparent PNGs |
| `--minify-js` | `MINIFY_JS` | `false` | Minify JavaScript with `rjsmin`. A script with a regular expression right after `=>` is left as it is. `rjsmin` can damage a `//` inside a template literal nested in another one; leave the option off for a site with such scripts |
| `--minify-css` | `MINIFY_CSS` | `false` | Minify CSS with `rcssmin`, which keeps `calc()` and `@supports` valid |

## Content removal

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `--remove-trackers` | `REMOVE_TRACKERS` | `true` | Remove analytics and trackers of other hosts |
| `--remove-ads` | `REMOVE_ADS` | `true` | Remove ads that come from known ad hosts |
| `--remove-clickable-contacts` | `REMOVE_CLICKABLE_CONTACTS` | `true` | Point `tel:` and `mailto:` links at `#`, keeping their text. Links in icon groups, and in elements with the class `botonesflotantes` or the id `sp-footeredu`, are left alone |
| `--remove-external-iframes` | `REMOVE_EXTERNAL_IFRAMES` | `false` | Remove frames of other sites, such as embedded videos |

Search boxes and other forms stay in the page, but nothing in the copy answers them. A form of another site still sends what you type to its live address when you are online. The address of a form of the site itself is changed like a link, and can lead to a file that does not exist.

## Link handling

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `--remove-external-links-keep-anchors` | `REMOVE_EXTERNAL_LINKS_KEEP_ANCHORS` | `true` | Turn links to other sites off: the text or image stays and keeps its look, but does nothing |
| `--remove-external-links-remove-anchors` | `REMOVE_EXTERNAL_LINKS_REMOVE_ANCHORS` | `false` | Delete links to other sites together with their text or image. Wins over the option above, and deletes contact links too, unless `REMOVE_CLICKABLE_CONTACTS` is off |
| `--make-internal-links-relative` | `MAKE_INTERNAL_LINKS_RELATIVE` | `true` | Point the links of the site at the saved files. When `false` they get the full address on the original site |

To keep links to other sites working, use `--no-remove-external-links-keep-anchors`.

Some links always stay: those in icon groups (an element whose class contains `icons-group`, `social-links`, `social-icons` or `sqs-svg-icon--list`) and external links on buttons (`btn` or `sppb-btn`). Contact links on buttons follow `REMOVE_CLICKABLE_CONTACTS`. A link that is turned off keeps its `name` or `id`, so links that jump to it work. With `--remove-external-links-remove-anchors` it is deleted, and they do not.

## Files of other hosts

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `--external-assets` | `EXTERNAL_ASSETS` | `true` | Save the styles, images and fonts that pages load from other hosts. A file that the archive does not have keeps its original address. They count toward `MAX_FILES` |

With `--no-external-assets` no file of another host is saved, Google Fonts and Squarespace included. The pages then load them from the live Internet, or show without them. A missing jQuery of the site itself is not replaced from `code.jquery.com` either.

These files come from the Wayback Machine. If it has no copy of a file on Google Fonts, `code.jquery.com` or the Squarespace CDN, the tool gets that file from the live host. If the version of a jQuery file is not there, it saves 3.7.1 under the old name and says so. See [Where requests go](how-it-works.md#where-requests-go).

Scripts, frames and pages of other hosts are not saved. The one exception is Squarespace: its CDN holds the scripts and images of the sites built with it, so they are saved. With `MAKE_INTERNAL_LINKS_RELATIVE=false`, only files on Google Fonts and the Squarespace CDN are saved from other hosts.

## Domain

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `--make-non-www` | `MAKE_NON_WWW` | `true` | Drop `www.` from the archived site's host |
| `--make-www` | `MAKE_WWW` | `false` | Add `www.` to the archived site's host; when `true`, the `MAKE_NON_WWW` default is ignored |

Both apply to the archived site's own host only; other hosts such as `www.gstatic.com` keep their name. Setting both to `true` explicitly is an error.

## Pace

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `--request-delay` | `REQUEST_DELAY` | `0.5` | Seconds between requests to the Wayback Machine, from 0 to 3600. Fractions are fine |

## From Python

The same options are arguments of [`wayback_archive.download()`](usage.md#from-python), named like the flags with underscores.
