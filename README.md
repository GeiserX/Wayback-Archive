<p align="center">
  <img src="https://raw.githubusercontent.com/GeiserX/Wayback-Archive/main/docs/images/banner.svg" alt="Wayback-Archive banner" width="900"/>
</p>

<p align="center">
  <strong>Rescue whole websites from the Wayback Machine.</strong>
</p>

<p align="center">
  <a href="https://pypi.org/project/wayback-archive/"><img src="https://img.shields.io/pypi/v/wayback-archive?style=flat-square&logo=pypi&logoColor=white" alt="PyPI version"></a>
  <a href="https://github.com/GeiserX/Wayback-Archive/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/GeiserX/Wayback-Archive/ci.yml?style=flat-square&logo=github&label=build" alt="Build"></a>
  <a href="https://github.com/GeiserX/Wayback-Archive/blob/main/LICENSE"><img src="https://img.shields.io/github/license/GeiserX/Wayback-Archive?style=flat-square" alt="License"></a>
  <a href="https://pypi.org/project/wayback-archive/"><img src="https://img.shields.io/pypi/dm/wayback-archive?style=flat-square" alt="PyPI downloads per month"></a>
  <a href="https://github.com/GeiserX/Wayback-Archive/stargazers"><img src="https://img.shields.io/github/stars/GeiserX/Wayback-Archive?style=flat-square" alt="GitHub stars"></a>
  <a href="https://owndata.club/projects/wayback-archive/"><img src="https://owndata.club/assets/badge/member.svg" alt="Member of OwnDataClub"></a>
</p>

---

Wayback-Archive saves a website from the [Wayback Machine](https://web.archive.org/) in a folder that you can open offline. Give it the address of the site to get its newest good capture, or add a date. At the end it names the file to open.

## Quick start

You need Python 3.10 or newer and [pipx](https://pipx.pypa.io/stable/installation/).

```bash
pipx install wayback-archive
wayback-archive --version
```

If the command is not found, run `pipx ensurepath` and open a new terminal. Then save a whole site:

```bash
wayback-archive example.com -o my_website
```

Save one page and its files:

```bash
wayback-archive example.com/about --single-page -o page
```

Try 50 files first, then resume without the limit:

```bash
wayback-archive example.com --max-files 50 -o trial
wayback-archive example.com -o trial
```

### Run with Docker

On macOS or Linux, this tries 50 files of one capture without installing Python:

```bash
mkdir -p output
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/output:/output" \
  drumsergio/wayback-archive:1.6.1 \
  "https://web.archive.org/web/20051231235226/http://www.python.org/" --max-files 50
```

Then open `output/index.html`. See [Docker tags and permissions](https://geiserx.github.io/Wayback-Archive/getting-started/#with-docker).

<p align="center">
  <img src="https://raw.githubusercontent.com/GeiserX/Wayback-Archive/main/docs/images/screenshots/restored.png" alt="The python.org homepage of 31 December 2005, rescued and opened from the local copy: original layout, stylesheet and images, no Wayback Machine toolbar" width="900"/>
</p>

### Choose a date or folder

```bash
wayback-archive example.com/blog/ --timestamp 2015 --stay-in-path --exclude "/draft/" -o blog
```

This takes the capture closest to January 1, 2015, follows only pages under `/blog/` and skips addresses that contain `/draft/`. The dates of a site are listed at `https://web.archive.org/web/*/example.com`. You can also paste a Wayback address, which has its date in it.

### Stop and resume

Press Ctrl-C to stop. To resume, repeat the command with `--no-fresh`, in place of `--fresh` if it has that. A finished copy made with 1.7.0 or later stays as it is when you repeat its command. `--fresh` downloads it again. Use one folder (`-o`) for each site, and keep your own files out of it.

### From Python

For scripts, [install with pip in a virtual environment](https://geiserx.github.io/Wayback-Archive/getting-started/#install-with-pip). pipx installs only the command.

```python
import wayback_archive

result = wayback_archive.download("example.com", output_dir="copy", single_page=True)
print(result.start_page)
```

Every option of the command is also an environment variable or a line in a `.env` file. `download()` does not read `.env`. See [Configuration](https://geiserx.github.io/Wayback-Archive/configuration/).

## Features

- It saves pages with their styles, scripts, images and fonts, and points the links at the saved files. The toolbar and the addresses of the Wayback Machine are removed.
- When a file is missing at the date of its page, it takes the nearest good capture. The summary says from when the files are.
- Styles, images and fonts of other hosts are saved too. Their scripts are not, so some parts of a page can need the Internet.
- By default it removes ads and trackers, and turns most links to other sites, phone numbers and mail addresses off. Use `--no-remove-external-links-keep-anchors` and `--no-remove-clickable-contacts` to keep them.
- It waits between requests, and slows down when the archive asks for it.

## Upgrade safely

Use 1.6.1 or later. In earlier releases a crafted page could plant files that run commands on your computer. Treat downloaded files as untrusted. If you use 1.6, first read what to do with your unfinished copies in [Before you upgrade from 1.6](https://github.com/GeiserX/Wayback-Archive/blob/main/CHANGELOG.md#before-you-upgrade-from-16).

```bash
pipx upgrade wayback-archive
```

With pip, run `pip install --upgrade wayback-archive` in the same environment. For a pipx install made with Python 3.9, run `pipx reinstall --python python3.10 wayback-archive`.

## Documentation

The full documentation is at https://geiserx.github.io/Wayback-Archive/.

- [Getting started](https://geiserx.github.io/Wayback-Archive/getting-started/): pipx, pip or a checkout, and the first run
- [Configuration](https://geiserx.github.io/Wayback-Archive/configuration/): every environment variable and its default
- [Usage](https://geiserx.github.io/Wayback-Archive/usage/): resume, limits, scheduled runs, opening and sharing the copy, exit status
- [Features](https://geiserx.github.io/Wayback-Archive/features/): the full list and the comparison with wget and httrack
- [How it works](https://geiserx.github.io/Wayback-Archive/how-it-works/): the crawl steps, the fallbacks and the project layout
- [Troubleshooting](https://geiserx.github.io/Wayback-Archive/troubleshooting/): install errors, error messages, missing pictures and scripts
- [Development](https://geiserx.github.io/Wayback-Archive/development/): tests and contributing
- [Related projects](https://geiserx.github.io/Wayback-Archive/related/): the other Wayback tools
- [Tools & Discounts](https://geiserx.github.io/Wayback-Archive/tools/): encrypted off-site storage, hosting for long crawls

## Related projects

[Wayback-Diff](https://github.com/GeiserX/Wayback-Diff), [Way-CMS](https://github.com/GeiserX/Way-CMS), [web-mirror](https://github.com/GeiserX/web-mirror), [media-download](https://github.com/GeiserX/media-download), [n8n-nodes-way-cms](https://github.com/GeiserX/n8n-nodes-way-cms) (archived).

## Useful tools & discounts

If you are keeping the sites you rescue or running long crawls, these tools and discounts pair well with Wayback-Archive:

- **[pCloud](https://partner.pcloud.com/r/159820)** — off-site encrypted cloud storage for a backup of your archived sites; up to 10 GB free to start.
- **[Hostinger VPS](https://www.hostinger.com/vps-hosting?REFERRALCODE=ZETQINFOOMAB)** — a Linux server for long crawls or the Docker image; **up to 20% off** your first 12+ month plan (code `ZETQINFOOMAB`).
- **[Railway](https://railway.com?referralCode=QfZlHJ)** — run the container as a managed service; **$20 credit** when you upgrade to a paid plan.
- **[Unraid](https://unraid.net/pricing?via=b4de8c)** — NAS and Docker/VM OS to run long crawls with the Docker image and keep the rescued sites on your own homelab server.
- **[CashPilot](https://github.com/GeiserX/CashPilot)** — another project by the same author: a self-hosted dashboard that puts idle homelab hardware to work.
- More tools and discounts across GeiserX projects: **[geiserx.github.io/referrals](https://geiserx.github.io/referrals/)**, and the [Tools & Discounts page](https://geiserx.github.io/Wayback-Archive/tools/) has the details.

<sub>Some links above may be affiliate links — if you use them, the author may earn a small commission at no extra cost to you, which helps keep Wayback-Archive maintained. Direct support: [GitHub Sponsors](https://github.com/sponsors/geiserx) · [Buy Me a Coffee](https://www.buymeacoffee.com/geiser).</sub>

## License

[GPL-3.0-or-later](https://github.com/GeiserX/Wayback-Archive/blob/main/LICENSE)
