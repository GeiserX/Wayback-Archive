---
title: "Wayback Machine error 429 or connection refused: what to do"
description: "Error 429 means too many requests, and connection refused can be a block of an hour or more. How long to wait, the known limits, and a safe download speed."
---

# Wayback Machine error 429 and "connection refused"

- **`429 Too Many Requests`:** your computer asked web.archive.org for too much in a short time. Stop all requests for at least one minute, then go on more slowly.
- **`Connection refused`, after 429 errors:** the archive probably blocked your IP address. Stop everything, and wait at least one hour.

This page is for every tool that downloads from the Wayback Machine. [The last section](#with-wayback-archive) is about Wayback-Archive.

## Why a 429 becomes a block

A user got this explanation from the Internet Archive in 2023, and [published it](https://github.com/edgi-govdata-archiving/wayback/issues/137):

1. You go over the limit, and the archive answers with 429.
2. You ignore the 429 answers for more than a minute. The firewall then refuses every connection from your IP address for one hour.
3. If it happens again, each new block is twice as long as the one before.

So a script that tries again at once makes the problem worse. A program that is still running in another window counts too, and so do other people behind the same internet connection.

## The known limits

The Internet Archive does not publish these limits on a page of its own that we could find. The best source is [wayback](https://github.com/edgi-govdata-archiving/wayback), a Python library whose authors set its speed after talks with the archive's staff:

| What you ask for | Address | Limit | Speed that the library uses |
|---|---|---|---|
| The list of captures (the CDX index) | `/cdx/` | 30 a minute. It was 60 in 2023 | 24 a minute |
| Archived pages and files | `/web/<date>/` | 600 a minute | 480 a minute |

In 2023 the limits were an average over five minutes. They can change at any time, so stay well below them. The numbers for the index are from version 0.5.1 of the library, of June 2026.

Saving new pages has a limit of its own: [15 a minute](https://archive.org/details/toomanyrequests_20191110), according to a notice of 2019. Above it, the archive blocks new saves from your IP address for five minutes.

## Is it a block, or is the archive down?

Send one request from the computer that has the problem:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' https://web.archive.org/
```

| It prints | What it means | What to do |
|---|---|---|
| `200` | You are not blocked now | Go on, more slowly than before |
| `429` | You still ask for too much | Stop every tool for some minutes |
| `Connection refused` or `Failed to connect` | A block, or the archive is down | Open web.archive.org on a phone, with Wi-Fi off. If it opens there, your IP address is blocked: wait an hour. If not, the archive is down |
| `502`, `503` or `504` | The archive is down or too busy | Try again later |

Do not run this in a loop. Each request counts.

## How to download without a 429

- Send one request at a time. In tools with a setting for parallel downloads, set it to 1.
- Wait between requests. Half a second or more is a good start for pages, and 2.5 seconds for the index.
- At the first 429, stop all requests for a minute, in every window and tool. If the answer has a `Retry-After` header, wait that many seconds.
- Keep one connection open for many files. Users of [wayback_machine_downloader](https://github.com/hartator/wayback-machine-downloader/issues/267) reported that a new connection for each file led to refusals, and that one lasting connection or a pause fixed it.
- Use a tool that can continue. Then a stop costs you only the wait.

With wget, `--wait=1 --random-wait` puts a pause of about a second between files.

## With Wayback-Archive

[Wayback-Archive](index.md) copies a whole site from the Wayback Machine, one request at a time. It keeps to a safe speed without any option:

- It waits 0.5 seconds between requests, and at least 2.5 seconds between searches in the index.
- After a 429 it waits as long as the archive asks for, up to 120 seconds. If the archive names no time, it waits 60 seconds.
- If 5 files in a row are refused, it stops. What it saved stays.

If you still get a 429, wait some minutes. Then repeat the same command with a longer pause and `--no-fresh`. It goes on where it stopped:

```bash
wayback-archive example.com -o my_website --request-delay 2 --no-fresh
```

If your first command had `--fresh`, take it out. Without `--no-fresh`, a `FRESH=true` in the environment or in
`.env` starts the copy again from zero.

[Waits and retries](how-it-works.md#waits-and-retries) has all the times, and [Troubleshooting](troubleshooting.md#nothing-was-saved) explains the other errors.
