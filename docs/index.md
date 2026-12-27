---
title: "Wayback Machine downloader: save archived sites offline"
description: "Command-line tool to download archived websites from archive.org into a local folder, rewriting links for offline browsing without the Wayback toolbar."
hide:
  - navigation
---

# Wayback-Archive { .wa-visually-hidden }

<p align="center">
  <img src="images/banner.svg" alt="Wayback-Archive" width="100%">
</p>

<p align="center">
  <a href="https://pypi.org/project/wayback-archive/"><img alt="PyPI version" src="https://img.shields.io/pypi/v/wayback-archive?style=flat-square&logo=pypi&logoColor=white"></a>
  <a href="https://pypi.org/project/wayback-archive/"><img alt="PyPI downloads per month" src="https://img.shields.io/pypi/dm/wayback-archive?style=flat-square"></a>
  <a href="https://github.com/GeiserX/Wayback-Archive/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/GeiserX/Wayback-Archive?style=flat-square&logo=github"></a>
  <a href="https://github.com/GeiserX/Wayback-Archive/releases"><img alt="Release" src="https://img.shields.io/github/v/release/GeiserX/Wayback-Archive?style=flat-square"></a>
  <a href="https://github.com/GeiserX/Wayback-Archive/blob/main/LICENSE"><img alt="License: GPL-3.0" src="https://img.shields.io/github/license/GeiserX/Wayback-Archive?style=flat-square"></a>
</p>

---

**Wayback-Archive** is a command-line tool that saves a website from the [Wayback Machine](https://web.archive.org/). Give it the address of the site and, if you want, a date. You get a folder that opens in a browser, with the pages and files that the archive has from around that date. The links point at the saved files, and the toolbar of the Wayback Machine is gone.

```bash
pipx install wayback-archive
wayback-archive example.com
```

<div class="grid cards" markdown>

-   :material-download: **[Install](getting-started.md)**

    ---

    `pipx install wayback-archive`, or pip, or a checkout. Python 3.10 or newer.

-   :material-play-circle-outline: **[Usage](usage.md)**

    ---

    Choose a date, save one page or a whole site, stop and resume, open and share the copy.

-   :material-tune: **[Configuration](configuration.md)**

    ---

    Every flag, environment variable and default: output folder, minification, trackers, links, www or not.

-   :material-cogs: **[How it works](how-it-works.md)**

    ---

    The crawl steps, what happens when a capture is missing, and what the tool talks to.

</div>

## The result

A snapshot of python.org from 31 December 2005, saved with `--max-files 50` and opened from the copy. No Wayback toolbar, no `web.archive.org` in the links, the stylesheet and images served from the folder on disk.

![The rescued python.org homepage of 31 December 2005, opened from the local copy: the original layout, stylesheet and images, with no Wayback Machine toolbar](images/screenshots/restored.png)

<div class="wa-gallery" markdown>
<figure markdown>
![The same page on web.archive.org, with the Wayback Machine toolbar across the top and archive.org prefixes in every link](images/screenshots/wayback-original.png)
<figcaption>Before: the snapshot on the Wayback Machine</figcaption>
</figure>
<figure markdown>
![A second page of the rescued site, reached by clicking a link inside the copy, with its own stylesheet and images loaded locally](images/screenshots/restored-inner.png)
<figcaption>Links inside the copy lead to rescued pages</figcaption>
</figure>
<figure markdown>
![The end of a run in a terminal: numbered download lines for HTML, CSS and image files, then a summary with the files downloaded, failed and skipped](images/screenshots/terminal.png)
<figcaption>The end of a run, in version 1.6. The summary now says more</figcaption>
</figure>
<figure markdown>
![The output folder listed one level deep: index.html next to the folders that hold the site's pages, stylesheets and images](images/screenshots/output-tree.png)
<figcaption>The folder you get</figcaption>
</figure>
</div>

## What it saves

- The pages that it can reach by links from the address you give, with their styles, scripts, images, media and fonts. The full list is on [Features](features.md), with the comparison against `wget --mirror` and `httrack`.
- Styles, images and fonts that the pages load from other hosts.
- The nearest good capture of a file that is missing or broken at the date of its page. The archive keeps each file with a date of its own, so a copy can mix files from some weeks, or from years when captures are rare. The summary says from when they are.

Analytics and ads are removed by default. Links to other sites become text, and phone and mail links do nothing when clicked. [Configuration](configuration.md) has an option for each.

## How it runs

```mermaid
flowchart LR
    WB[Wayback Machine<br/>web.archive.org]
    CLI[wayback-archive]
    Q[Queue of addresses found]
    OUT[(Your folder<br/>./output by default)]
    FB[Google Fonts, code.jquery.com,<br/>the Squarespace CDN]

    WB --> CLI
    CLI --> Q --> CLI
    CLI --> OUT
    CLI -. only when the archive has no copy .-> FB
```

The tool saves the start page, reads which files and pages it names, and goes on until nothing is left or `--max-files` is reached. Then it prints a summary: what was saved, what failed and why, what waits for the next run, and the file to open. [How it works](how-it-works.md) has the steps in detail.

## What it does not do

- It does not download the live site. For that, use `wget`, `httrack` or [web-mirror](https://github.com/GeiserX/web-mirror).
- It cannot save what the archive never captured. Such a file is listed under `Files failed`, and links to it stay broken.
- It does not find pages that no saved page links to. If you know the address of one, save it with a command of its own, in another folder.
- It does not run JavaScript. Content that a page loaded from a server while it was open is not in the copy, unless its address is in the page or in a script.
- It does not save scripts and frames of other hosts, except the scripts of the Squarespace CDN. Parts of a page that need them, such as an embedded video, work only online, if they still exist.

## Privacy

- While it downloads, the tool talks to the Wayback Machine. Only when that has no copy of a file on Google Fonts, `code.jquery.com` or the Squarespace CDN, it asks that host. It has no telemetry, and it uploads nothing.
- When you open the copy online, your browser can contact other sites. Scripts and frames of other hosts load from there. So do files of other hosts that wait for the next run, or that the archive lacks. A form of another site still sends what you type to its live address. A saved script can load data from the live site by its full address. To be sure that nothing goes out, open the copy without a connection.

## Getting help

- If a page looks wrong, read [Troubleshooting](troubleshooting.md) first.
- Open an [issue](https://github.com/GeiserX/Wayback-Archive/issues) with your command, the summary at the end of the run, and the output of `wayback-archive --version`.
- [Releases](https://github.com/GeiserX/Wayback-Archive/releases) list what changed in each version.
- To send a fix, read [Development](development.md).

## Useful tools & discounts

Looking for encrypted off-site storage for the sites you rescue, or a server for long crawls? See [Tools & Discounts](tools.md).

## License

Wayback-Archive is released under the [GPL-3.0-or-later](https://github.com/GeiserX/Wayback-Archive/blob/main/LICENSE) license.
