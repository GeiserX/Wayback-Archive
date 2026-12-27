# Security Policy

## Reporting a vulnerability

Do not report security vulnerabilities through public GitHub issues. Use
GitHub's private vulnerability reporting instead:

1. Go to the **Security** tab of this repository.
2. Click **Report a vulnerability**.
3. Describe the issue, the version, and the steps or the archived page that triggers it.

You get a first answer within a week. A confirmed issue is fixed in a new
release, and the advisory is published once that release is on PyPI.

## Supported versions

Only the [latest release](https://github.com/GeiserX/Wayback-Archive/releases/latest)
gets security fixes. Versions before 1.6.1 have the holes listed in the
[changelog](CHANGELOG.md), so upgrade.

## What counts as a security issue

The tool downloads pages written by strangers and follows the links in them,
so the archived content is untrusted input. These are vulnerabilities:

- A request to any host other than `archive.org`, its subdomains and the fixed
  list of CDNs the tool fetches live (Google Fonts, `code.jquery.com`, the Squarespace
  CDN), for example through a crafted URL in an archived page.
- A file written, overwritten or deleted outside `OUTPUT_DIR`, for example
  through `..` or an absolute path in an archived URL.
- Code from an archived page running on the machine that runs the tool.
- A stored file that makes the copy a git repository, or one whose name starts
  with a dot and that a tool reads as its settings (`.npmrc`, `.htaccess`).

A script in an archived page that runs in your browser when you open the
offline copy is not one of them: the copy reproduces the site as it was.
Open copies of sites you do not trust with care, and
[treat the files as untrusted](docs/usage.md#treat-the-copy-as-untrusted).
