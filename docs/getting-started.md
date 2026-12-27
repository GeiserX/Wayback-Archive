---
title: "Install and download your first Wayback Machine site"
description: "Install with pipx, pip, Docker, or from source on Python 3.10+, run a 50-file test download from archive.org, and open the saved site locally."
---

# Getting started

You need Python 3.10 or newer, or Docker. On Python 3.9, see [Troubleshooting](troubleshooting.md#pip-cannot-install-it-python-39).

## Install with pipx

pipx gives the command an environment of its own. Get it from [the pipx site](https://pipx.pypa.io/stable/installation/), with `brew install pipx` on macOS or `sudo apt install pipx` on Debian and Ubuntu. Then:

```bash
pipx install wayback-archive
wayback-archive --version
```

If the shell says `command not found`, run `pipx ensurepath` and open a new terminal.

## Install with pip

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install wayback-archive
```

On Windows, the second line is `.venv\Scripts\activate`. The command works only while this environment is active. In each new terminal, go to the same folder with `cd` and run the second line again.

## First run

Give it a domain, the address of a page or a Wayback Machine address. This one is the homepage of Python on the last day of 2005:

```bash
wayback-archive --max-files 50 \
  "https://web.archive.org/web/20051231235226/http://www.python.org/"
```

On Windows, write it on one line without the `\`.

The copy goes to the folder `output`. `-o DIR` names another one. `--max-files 50` keeps the first try to about a minute. Run the same command without it to get the rest of the site.

At the end, the summary says what you have:

```text
======================================================================
Stopped at the file limit (10)
======================================================================
Site: http://www.python.org/
Captured: 31 December 2005. The files are from 29 October 2005 to 2 January 2006
Saved: 2 pages and 8 other files, 33.6 KB
Files failed: 0
Waiting: 30 files. Links to them do not open yet. To continue, run the
same command with a higher --max-files, or without it
  Files that saved pages need: 1. The pages can look incomplete
Links to other sites: 39 turned into text. To keep them, make a new copy
with --no-remove-external-links-keep-anchors
Open: /home/you/output/index.html
======================================================================
```

This one is from a run with `--max-files 10`. Its long lines are broken here to fit the page. The archive keeps each file with a date of its own, so a copy can mix files from some weeks or months. `Complete` in the title means that all linked pages were saved. The tool does not find pages that no saved page links to.

Paste the path of the `Open` line into the address bar of your browser. If the page looks wrong, see [Troubleshooting](troubleshooting.md). [Usage](usage.md) shows how to choose a date, save a part of a site, resume, and open the copy from another computer.

## With Docker

On macOS or Linux:

```bash
mkdir -p output
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD/output:/output" \
  drumsergio/wayback-archive:1.6.1 --max-files 50 \
  "https://web.archive.org/web/20051231235226/http://www.python.org/"
```

Then open `output/index.html`. The first line and `--user` make the files yours. Without them, Docker on Linux makes a folder that the container cannot write to.

Settings can also be environment variables, such as `-e MAX_FILES=50`. Tags are the release version (`1.6.1`) and its minor line (`1.6`). There is no `latest`.

## From source

```bash
git clone https://github.com/GeiserX/Wayback-Archive.git
cd Wayback-Archive
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
wayback-archive --version
```
