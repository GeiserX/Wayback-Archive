---
title: "Alternatives to wayback_machine_downloader: maintained forks and tools"
description: "The original Ruby gem had its last release in 2021. Which maintained fork or other tool to use to download a site from the Wayback Machine, and what each does."
---

# Alternatives to wayback_machine_downloader

[wayback_machine_downloader](https://github.com/hartator/wayback-machine-downloader) by hartator is the best-known tool to download a site from the Wayback Machine. Its last release, 2.3.1, is from September 2021. Many users report that it stops with an error on a whole site.

- **You want the same commands:** use the fork [wmd-straw](#wmd-straw-the-maintained-fork). It is maintained, and most commands work as before.
- **You want every version of every file, or you use Python:** use [pywaybackup](#pywaybackup).
- **You want a copy that you can open and click through offline:** use [Wayback-Archive](#wayback-archive), the tool of this site, wmd-straw with `--local`, or [Wayback Machine Downloader JS](#wayback-machine-downloader-js).

We make Wayback-Archive, so read this page with that in mind. The facts about the other tools are from their documentation and code, in December 2026.

## Compared

| | Original | wmd-straw | pywaybackup | Wayback-Archive |
|---|---|---|---|---|
| Last release | September 2021 | December 2026 | December 2026 | December 2026 |
| Needs | Ruby | Ruby 3, or Docker | Python 3.8, or nothing with its ready-made program | Python 3.10, or Docker |
| How it finds files | The archive's list of the site | The archive's list of the site | The archive's list of the site | The links in each saved page |
| Finds pages that nothing links to | Yes | Yes | Yes | No |
| Makes links work offline | No | With `--local` | No option for it | Yes |
| Saves files from other hosts, such as a CDN | No | No, only subdomains | No | Styles, images and fonts |
| Every version of each file | `--all-timestamps` | `--all-timestamps` | `--all` | No, one date for each copy |
| Continues after a stop | Skips files that it has, but asks for the list again | Yes | Yes | Yes |
| License | MIT | MIT | MIT | GPL-3.0 or later |

The third and fourth rows matter most. A tool that uses the archive's list gets old pages that no other page links to. A tool that follows links gets what a visitor could reach, with the files that those pages need.

## wmd-straw, the maintained fork

[StrawberryMaster/wayback-machine-downloader](https://github.com/StrawberryMaster/wayback-machine-downloader) continues the original. Remove the old gem first, because both use the same command name:

```bash
gem uninstall wayback_machine_downloader
gem install wayback_machine_downloader_straw
wayback_machine_downloader https://example.com
```

To browse the copy offline, add `--local --page-requisites`. The first option changes the links to local ones. The second also downloads the styles, scripts and images that a page names on the same host.

It asks the archive's index at most 24 times a minute, and waits after a 429. It downloads several files at the same time. If the archive refuses, use `--concurrency 1`.

## ShiftaDeband's fork

Many answers in the original's issues point to [ShiftaDeband/wayback-machine-downloader](https://github.com/ShiftaDeband/wayback-machine-downloader). It keeps one connection open for many files, which fixed the "connection refused" errors of early 2024. Its last change is from February 2024, and wmd-straw includes parts of it. For a new download, use wmd-straw.

## pywaybackup

[pywaybackup](https://github.com/bitdruid/python-wayback-machine-downloader) is a command and a Python library. It takes the first, the last or every version of each file, and filters by date, file type and status code. Its [releases](https://github.com/bitdruid/python-wayback-machine-downloader/releases) have ready-made programs for Windows, macOS and Linux.

```bash
pipx install pywaybackup
waybackup -u https://example.com --last
```

It downloads one file at a time by default. It has no option to change the links in the pages, so it fits research and recovery of files better than offline browsing.

## Wayback Machine Downloader JS

[birbwatcher/wayback-machine-downloader](https://github.com/birbwatcher/wayback-machine-downloader) needs Node.js 18, or Docker. It asks you for the address, the dates and the options one by one. It can change the links to local ones, and it can save files from other hosts. Its last change is from February 2026. Install it from its repository, as its README explains.

## Wayback-Archive

[Wayback-Archive](index.md) makes a copy of a site as it looked around one date:

```bash
pipx install wayback-archive
wayback-archive example.com --timestamp 2015
```

It starts at the address that you give and follows the links. The links in the copy point to the saved files, and styles, images and fonts from other hosts are saved too. If a file is missing at that date, it looks for the nearest good capture.

It does not find pages that no saved page links to, and it does not save every version of a file. For those, use one of the tools above. It also changes the pages: trackers and ads go, and links to other sites become text. [Configuration](configuration.md) has options to keep them.

## Common errors of the original

| Error | What to do |
|---|---|
| `400 BAD REQUEST` after `Getting snapshot pages` | Users report it [since 2021](https://github.com/hartator/wayback-machine-downloader/issues/182), and [again since 2024](https://github.com/hartator/wayback-machine-downloader/issues/307). Use wmd-straw |
| `503 Service Unavailable` | The archive is down or too busy. Try again later. The original stops at the first one, and wmd-straw tries again |
| `Connection refused`, or `429` | You asked for too much in a short time. [Error 429](wayback-machine-429.md) says how long to wait |
| Only `index.html` is saved | Look at the list with `--list`. If it has only one file, try the address with and without `www.`, or another date range |

All these tools get their files from the same archive, so they cannot save a page that it never captured. Wayback-Archive has one exception: it gets a missing file of Google Fonts, `code.jquery.com` or the Squarespace CDN from that host, as it is today. [Where requests go](how-it-works.md#where-requests-go) has the details, and `--no-external-assets` turns it off.
