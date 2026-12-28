---
title: "Fix install errors, missing pictures, broken links, and jQuery"
description: "Solve pip externally-managed-environment and Python 3.9 errors, no usable capture, HTTP 429, missing pictures, dead scripts, fonts and contact links."
---

# Troubleshooting

## command not found

- After `pipx install`: run `pipx ensurepath`, then open a new terminal.
- After an install in a virtual environment: the command works only while the environment is active. In each new terminal, go to the folder where you made it with `cd`, and run `source .venv/bin/activate` again.
- In a cron job: use the full path of the command. See [Scheduled runs](usage.md#scheduled-runs).

## pip refuses to install (externally-managed-environment)

Homebrew Python and the system Python on Debian and Ubuntu refuse a plain `pip install`. Use [pipx](getting-started.md#install-with-pipx) or [a virtual environment](getting-started.md#install-with-pip).

## pip cannot install it (Python 3.9)

Wayback-Archive needs Python 3.10 or newer, and the `python3` that comes with macOS is 3.9. pip then stops with `No matching distribution found` or `ResolutionImpossible`. Install a newer Python, for example with `brew install python`, and install again with pipx or in a new virtual environment.

## Nothing was saved

The end of the error says what to do.

| The error says | What it means | What to do |
|---|---|---|
| `has no usable copy of it` | The archive never captured this address, or has only error pages and redirects | Check the spelling, or start from another page of the site |
| `the archived page is itself an error page` | The archive saved a "not found" page or a refusal | Try another date or page. If the error also says `no good capture of it from any date`, only another page helps |
| `its captures redirect in a circle` | Each capture sends the reader back to itself or to one before it | Try another date or page |
| `asks for fewer requests (HTTP 429)` | The archive limits how much you can ask for | Wait some minutes and run the same command again. A higher `--request-delay` helps. [Error 429](wayback-machine-429.md) has the limits |
| `is unavailable` or `did not answer in time` | The archive is down or slow | Run the same command again later |
| `was cut off` | The answer of the archive stopped in the middle | Run the same command again |
| `could not be reached` | No request got out | Check your own network connection. After many requests, it can also be [a block by the archive](wayback-machine-429.md#is-it-a-block-or-is-the-archive-down) |
| `The copy has no start page` | `index.html` was deleted, and the archive did not give it again. The other files are still there | Run the same command again later, or make a new copy in another folder |
| `gives no access to this site` | The site is excluded from the Wayback Machine | Trying again does not help |

## The folder already holds files

The tool does not begin a copy in a folder that has files, if nothing there says what they are. They can be your own, or a copy that version 1.6.1 or older finished. Choose a new folder with `-o`. If you want to replace the old copy, add `--fresh`. An unfinished copy of version 1.6.1 or older cannot be continued and needs a new folder too.

A folder with progress in it (`.wayback-archive-state.json`) belongs to its copy. If you go on with that copy, it can replace files that you put there in the meantime. Keep your own files somewhere else.

## Pictures are missing or blank

- `no usable capture` beside a failed file means that the archive has no good copy of it. If the reason ends in `at any date`, no other date helps. If not, another `--timestamp` can have it. You can also save the address of the picture on its own.
- `Waiting` in the summary means that the run stopped before it got to all files. Repeat the command to continue, without `--max-files` and `--fresh` if you used them. If the limit comes from `MAX_FILES` in the environment or `.env`, raise or remove it there.
- `Incomplete files` in the summary are files that the archive sends only in part. The copy has that part. `--fresh` asks for them again, with everything else.
- A picture that a script of another site shows stays blank offline, although its file can be in the folder. Open the page while you are online, or open the picture file itself.
- Some pictures are blank in the archive too. Open the page on web.archive.org to compare.

## A saved page is white or empty

- The capture can be empty. If it is the start page, the summary says `the start page is empty`. Save it with another `--timestamp`, in a new folder.
- The page can need scripts of other sites. Open it while you are online.

## Menus, videos or other parts do not work offline

Scripts and frames of other sites are not saved, except the scripts of the Squarespace CDN. The page still loads them when you are online, if they still exist. A library such as jQuery from another host is one of them. `Online only` in the summary names the first three of the sites that they come from.

If the site's own jQuery file is missing in the archive, the tool takes it from `code.jquery.com`. It uses the version in the address. If there is none, or if `code.jquery.com` does not have that version, it takes 3.7.1. When that replaces the version in the address, the run says so. With `--no-external-assets` it takes none. [How it works](how-it-works.md#where-requests-go) lists the hosts that it can ask.

## Links do nothing

By default, links to other sites become text, and phone and mail links point at `#`. [Link handling](configuration.md#link-handling) has the options that keep them. They apply to a new copy.

A link to a page of the same site leads to a "file not found" page of your browser if that page was not saved. If the summary says that files wait, continue the run to get it. If the page failed, the archive has no good copy of it.

## Fonts look different

If the archive has an error page in place of a font, the font is removed from the stylesheet, and the summary counts it under `Corrupted fonts`. A font that the archive does not have at all stays in the stylesheet and is listed under `Failed URLs`. In both cases the browser shows the next font in the list. If a stylesheet names a modern format, its old `.eot` and `.svg` formats are left out.

## Words run together or code blocks lose their indentation

`--optimize-html` causes this. Make the copy again without it.

## Port already in use

Choose another port for the local server, and run it from outside the copy:

```bash
python3 -m http.server 8080 -d my_website
```
