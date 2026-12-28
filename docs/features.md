---
title: "Features and comparison with wget and httrack"
description: "Compare Wayback Machine link rewriting, toolbar cleanup, replacement of missing captures, Google Fonts localization, and tracker removal against wget and httrack."
---

# Features

## Core

- **Full website download** -- HTML, CSS, JS, images, fonts, and all linked assets
- **Recursive link discovery** -- Automatically follows links in HTML, CSS, and JS files
- **Smart URL rewriting** -- Converts all links to relative paths for local serving. A reference to another site that the tool does not save (an embedded video, a script, an image the archive lacks) gets its original address back instead of the Wayback one, in HTML attributes, `srcset`, CSS `url()` and `@import`. A `#fragment` in a CSS `url()` (SVG sprites, filters, masks) is kept
- **Wayback artifact cleanup** -- Removes the Wayback toolbar, its scripts and its comments. The site's own comments stay, including IE conditional comments and Knockout `<!-- ko -->` bindings, and so does a site script that only mentions `web.archive.org`. An address that the Wayback Machine rewrote inside a script gets its original form back, so a script in the copy does not ask the archive
- **Other captures** -- A file can be missing at the date of its page, or its capture can be an error or a Cloudflare challenge page. The tool then asks the index of the Wayback Machine once for the nearest good capture (see [How it works](how-it-works.md#other-captures))
- **A summary that says what you have** -- It lists what was saved and from which dates, what failed and why, and what waits for the next run. It also names what needs the Internet, and the file to open
- **Resume** -- Repeat a stopped command and it goes on. A finished copy is left alone (see [Stop and resume](usage.md#stop-and-resume))
- **Progress** -- Prints each file, the queue, and between files the time and the speed. `--quiet` prints only problems and the summary

## Asset handling

- **Files of other hosts** -- Saves the stylesheets, images and fonts that pages load from other hosts, such as a CDN or an image host, so the copy looks right offline. Their scripts stay online. Except for the CDN fallback below, the files come from the Wayback Machine only (see [How it works](how-it-works.md#where-requests-go)); turn it off with `--no-external-assets`
- **Google Fonts support** -- Downloads Google Fonts CSS and font files locally, fixing CORS issues
- **Font corruption detection** -- Identifies corrupted font files (HTML error pages served as fonts) and removes their entries from `@font-face` rules. A font is matched by its whole path, so `fonts/a.woff` and `other/a.woff` are different fonts. Stylesheets and the `<style>` blocks of a page are treated alike
- **Legacy font formats** -- Drops `.eot` and `.svg` entries from an `@font-face` rule when it also lists a modern format (`.woff2`, `.woff`, `.ttf`); a rule with only legacy formats keeps them. Nothing outside `@font-face` changes
- **CDN fallback** -- When the Wayback Machine answers that it has no copy of a file on Google Fonts, `code.jquery.com` or the Squarespace CDN, gets it from that host. A missing jQuery of the site itself comes from `code.jquery.com`, in the version its address names, or 3.7.1. `--no-external-assets` turns that off. Nothing else comes from the live Internet (see [How it works](how-it-works.md#where-requests-go))
- **Data attribute processing** -- Processes `data-*` attributes containing URLs (videos, images, etc.). A picture that waits for a script to show it (`data-src`, `data-lazy-src`, `data-original`) is shown without the script
- **Text stays text** -- Only attributes that load or link to something are rewritten (`href`, `src`, `poster`, `action`, `formaction`, `data-*` and the like, and `<meta content>` for `og:image`, `twitter:image` and `msapplication-TileImage`). A URL written in `alt`, `title`, an input's `value` or a meta description is left as the site wrote it

## Preservation

- **Icon group preservation** -- Keeps the links in icon groups (social media, contact icons), recognised by the class of the group: `icons-group`, `social-links`, `social-icons` or `sqs-svg-icon--list` in its name
- **Button link preservation** -- Keeps the external links on buttons
- **Cookie consent preservation** -- Keeps cookie consent popups and functionality intact

## Optimization

- **HTML minification** -- Optional, with `minify-html`. Off by default: it removes spaces that show between inline elements
- **JS/CSS minification** -- Optional JavaScript and CSS minification via `rjsmin` and `rcssmin`
- **Image compression** -- Optional image optimization with Pillow. Colour profiles, EXIF and progressive JPEG encoding are kept; lossless WebP, animated images and any image that could look different are left as they are
- **Tracker/ad removal** -- Strips analytics and ads by default, and external iframes when asked. Tracking images and frames go too. A script of the site that only reports a click to Google Analytics stays and works; one that also holds the setup of the tracker (`_setAccount`, `gtag('config', ...)`) goes as a whole
- **Link cleanup** -- Links to other sites become text by default, and stay in their place and look. Options keep them, or delete them with their text
- **www/non-www normalization** -- Drops `www.` from the archived site's host by default, or adds it with `MAKE_WWW`

## Why Wayback-Archive?

| Capability | Wayback-Archive | wget | httrack |
|---|:---:|:---:|:---:|
| Wayback Machine URL rewriting | Yes | No | No |
| Wayback artifact cleanup | Yes | No | No |
| Nearest good capture for missing files | Yes | No | No |
| Google Fonts localization | Yes | No | No |
| Font corruption detection | Yes | No | No |
| CDN fallback | Yes | No | No |
| HTML/CSS/JS minification | Yes | No | No |
| Tracker and ad removal | Yes | No | No |
| `data-*` attribute processing | Yes | No | No |

General-purpose tools like `wget --mirror` or `httrack` can download live websites, but they do not understand Wayback Machine URL structures, cannot clean up archive artifacts, and do not look for another capture of a missing file.

For a comparison with other Wayback Machine downloaders, see [Alternatives to wayback_machine_downloader](wayback-machine-downloader-alternatives.md).
