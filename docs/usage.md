---
title: "Use the CLI and Python API, resume runs, and handle retries"
description: "Choose a capture date, save one page or folder, resume interrupted crawls, schedule runs, open or share the copy, use Python, and check exit codes."
---

# Usage

```bash
wayback-archive example.com -o my_website
```

This saves the newest good capture of the site in the folder `my_website`. Every option is in [Configuration](configuration.md) and in `wayback-archive --help`.

## Choose a date

```bash
wayback-archive example.com --timestamp 201508 -o august_2015
```

This takes the capture closest to August 1, 2015 at midnight UTC. Each example here has a folder of its own, because a folder holds one copy. Give a year, and add month, day, hour, minute and second if you like, two digits each. What you leave out is read as the earliest value. If the site has no capture near that date, the result can be from another year, and the summary says so under `Captured`.

To see which dates exist, open `https://web.archive.org/web/*/example.com` in a browser. You can paste the address of a capture that you find there:

```bash
wayback-archive "https://web.archive.org/web/20051231235226/http://www.python.org/" -o python_2005
```

Such an address has its date in it, so leave `--timestamp` out. A short date such as `/web/2005/` works too. The archive then gives the capture closest to the end of that year, month or day, while `--timestamp 2005` takes the one closest to January 1.

## Limit the crawl

One page with its files:

```bash
wayback-archive example.com/news/story.html --single-page -o story
```

Only the pages under `/news/`, without drafts and PDF files:

```bash
wayback-archive example.com/news/ --stay-in-path --exclude "/draft/" --exclude "[.]pdf$" -o news
```

End a folder address with `/`. `/news` without it is a page in the root folder. Shared files such as `/styles/main.css` are saved in both cases.

`--exclude` takes a regular expression, and skips every address that matches it, files included. The run prints each address, so you can see which files a page does not need. Links to pages that it skips become text. For example, `--exclude "/images-v6/"` leaves out the icons of the page editor on a Squarespace site.

A first try with 50 files:

```bash
wayback-archive example.com --max-files 50 -o trial
```

`--max-files` counts all files of the copy: failed ones and those of earlier runs too. Styles, scripts and pictures come before further pages, so a low limit can give you a single page with some or all of its files. Until you continue the run, links to files that wait lead to a "file not found" page of your browser.

## Stop and resume

Stop a run with Ctrl-C. Repeat the same command with `--no-fresh`, in place of `--fresh` if it has that, and with the same folder. It goes on where it stopped. The same works after a lost connection, after a refusal by the archive, and with a higher `--max-files` or without it. Without `--no-fresh`, a `--fresh` in the command or `FRESH=true` in the environment or `.env` downloads everything again. In the same way, a limit that `MAX_FILES` sets there ends when you raise or remove it, or with a higher `--max-files`.

- You can change `--max-files`, `--request-delay` and `--quiet` between runs. The other options decide what the copy looks like. If one of them changes, the command stops and names it.
- Files that you deleted from an unfinished copy are downloaded again, a missing start page before everything else. Without its start page a copy is never complete: the run saves what it can, and ends with status 1.
- Files that are already saved stay as they are, also those that you edited. Only `--fresh` replaces them.
- A finished copy is left alone: the same command says that it is complete and sends no request.
- A folder with progress belongs to the copy. The next run can replace a file that you put there in the meantime, if the site has one with that name.
- `--fresh` downloads everything again. Files that the new run does not reach stay, so a new folder gives a cleaner copy.
- Use one folder for each site. The command stops if the folder holds another copy, or has files and no progress. It also stops if another run is using the folder. Windows and some network disks cannot tell it that: there, start only one run in a folder at a time.

The progress is in `.wayback-archive-state.json` in the folder. It is saved every 25 files, less often in a large copy, and whenever a run stops. After a power loss, the files since the last save are downloaded again.

## Open the copy

Paste the path of the summary's `Open` line into the address bar of your browser. You can move or rename the folder. Some browsers block scripts in pages opened from disk. For those, start a small local server from outside the copy, then open `http://localhost:8000`:

```bash
python3 -m http.server 8000 -d my_website
```

Other computers in your network can open the copy too, at `http://` followed by the name or address of this computer and `:8000`. On a server that has only Docker:

```bash
docker run --rm -p 8000:80 \
  -v "$PWD/my_website:/usr/share/nginx/html:ro" nginx:1.28-alpine
```

Both servers run until you close the terminal. To keep the Docker one running, put `-d --restart unless-stopped` in place of `--rm`. For a second copy at the same time, use another port, such as `-p 8001:80`.

Before you share or publish a finished copy, you can delete `.wayback-archive-state.json`. The tool needs it only to resume and to know what the folder is.

### Treat the copy as untrusted

The files in a copy are what the archived site served, and some of them can be programs. If you do not trust the site:

- Do not start Python with `-m` from inside the copy. Python looks in the current folder first, so it would run a file such as `http.py` that came with the site. This is also true for `python -m wayback_archive`: run `wayback-archive` there instead.
- Do not run build tools or package managers in the copy. They run what files such as `package.json` or `Makefile` tell them to.
- To put a copy online, use a server that only sends files. Turn PHP, CGI and `.htaccess` off for that folder, or the server can run a file of the archived site.

The tool renames files that start with a dot, and files called `HEAD`, for the same reason. See [How it works](how-it-works.md#where-files-go). Copies made with 1.6.0 or older still have them.

## Scheduled runs

A cron job does not know the folder where pipx puts the command, so give the full path. `command -v wayback-archive` prints it. This line runs every Sunday at 3:00 and keeps a log:

```text
0 3 * * 0 $HOME/.local/bin/wayback-archive example.com --quiet -o $HOME/site >> $HOME/site.log 2>&1
```

A repeat continues an unfinished copy and leaves a finished one alone. For a new copy each time, use a new folder. This line does that with Docker, in a folder named after the date. Run `mkdir -p ~/sites` once before, and keep the `\` that cron needs before `%`:

```text
0 3 * * 0 docker run --rm --user "$(id -u):$(id -g)" -v "$HOME/sites:/output" drumsergio/wayback-archive:1.7.1 example.com --quiet -o "/output/$(date +\%F)" >> $HOME/sites.log 2>&1
```

`--quiet` prints only problems, each with its address, and the summary. The last lines then have the time too, also after an error during a run or when the copy was finished already.

If more than 50 files fail, the summary shows the first 50, and `.wayback-archive-failed.txt` in the folder has all of them. If that file could not be written, repeat the command with `--no-fresh` when the folder is writable again.

## Settings without flags

Every option is also an environment variable. On macOS and Linux:

```bash
export WAYBACK_URL="example.com"
export MAX_FILES=50
wayback-archive
```

In PowerShell:

```powershell
$env:WAYBACK_URL = "example.com"
$env:MAX_FILES = "50"
wayback-archive
```

In the Windows command prompt:

```cmd
set WAYBACK_URL=example.com
set MAX_FILES=50
wayback-archive
```

Or put them in [a `.env` file](configuration.md#the-env-file).

## From Python

[Install the package with pip](getting-started.md#install-with-pip) in a virtual environment. An install with pipx has only the command.

```python
import wayback_archive

result = wayback_archive.download(
    "example.com",
    output_dir="./my_website",
    max_files=50,
)
print(result.downloaded, result.waiting, result.failed)
print(result.start_page)
```

The options are the names of the flags with underscores (`single_page`, `request_delay`, `minify_css`). One that you leave out comes from its environment variable, then its default.

The result has:

- `downloaded`: how many files the copy has, those of earlier runs included
- `failed`: a dictionary from address to reason
- `waiting`: how many files the next run asks for
- `timestamp`: the capture date of the saved start page, as the Wayback Machine writes it. It is empty when an older version began the copy and did not note the date
- `start_page`: the path of the file to open, or `None`. It is relative if `output_dir` is

| Exception | When |
|---|---|
| `ValueError` | The address or the value of an option is not valid |
| `TypeError` | An option does not exist |
| `OSError` | The folder cannot be written, or the disk is full |
| `RuntimeError` | Nothing was saved, the archive kept refusing, the folder holds something else or is in use, or an option differs from the first run |

## Exit status

- **0**: the start page was saved, or the copy was complete already. Some files can have failed, can be incomplete, or can wait for the next run. The summary says so.
- **1**: the run failed. The start page has no good capture, or the archive refused it or could not be reached. The copy has lost its start page, and could not get it again. The archive refused 5 files in a row. The folder cannot be written, the disk is full, or another run is using the folder. The program that read the output closed it.
- **2**: something in the command is wrong, and nothing was downloaded or changed. An address, an option or a setting is not valid, an option differs from the first run, or the folder holds something else.
- **130**: stopped with Ctrl-C. The next run resumes.
- **143**: stopped by SIGTERM on Unix. The next run resumes.

### When the Wayback Machine refuses

The archive limits how much one computer can ask for, and it is sometimes down. The tool waits and tries again, and says so. [How it works](how-it-works.md#waits-and-retries) has the times.

When 5 files in a row are refused, the run stops with status 1. What was saved stays, and the next run asks for the rest, those 5 at the end. Wait some minutes before you repeat the command.

A few captures are damaged in the archive and are refused every time. If every new run ends at the same 5 files, the copy is as complete as it can get.
