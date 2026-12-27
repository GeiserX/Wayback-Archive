---
title: "User journeys: what was tried, what works, what is open"
description: "The goals people bring to Wayback-Archive, how the last test of each one ended, the open points, what was not covered, and how to repeat the test."
---

# User journeys

This page lists what people want to do with Wayback-Archive, and how the last test of each goal ended.

**No person has walked these journeys yet.** Automated testers played the users. They read only the README, this site and `--help`. They typed in a real terminal and looked at the saved pages in a real browser.

- Last test: 27 December 2026, with a development build after 1.6.1
- 56 journeys in 68 walks. A cell with two results comes from two separate walks.
- Many findings were fixed after that test. The journeys were **not walked again** since, so "now" in a note means changed, not walked.

| Result | Meaning | Walks |
|---|---|---|
| done | The goal was reached | 39 |
| minor issue | The goal was reached with extra steps, or after a confusing message | 20 |
| with help | The goal was reached, but the tester took a step that a user would not take, or needed advice that the docs did not give | 7 |
| failed | The goal was not reached | 2 |

The time is the number of seconds until the first useful result. The testers used a shared cache of the archive, so your runs can take longer.

## Start with the tool

A new user on macOS or Ubuntu, with pipx or pip, or from a checkout.

| Goal | Result | Time | Note |
|---|---|---|---|
| Install it on a Mac | done / done | 11 / 12 | |
| Install it on Linux | done / done | 13 / 12 | |
| Install it on a Mac without pipx | minor issue | 83 | Open: Quick start does not say what pipx is |
| Run it from a checkout | done | 74 | |
| Install a checkout with pip | done | 4 | |
| Type a wrong address, then the right one | minor issue / done | 10 / 6 | Open: the error does not say that nothing was saved |

## Save a site and read it

| Goal | Result | Time | Note |
|---|---|---|---|
| Save the python.org of the end of 2005 | done / done | 48 / 43 | |
| Read that copy offline | minor issue / minor issue | 12 / 10 | Open: a link to a page that was not saved ends in an error page of the browser |
| Keep a single page | done / done | 11 / 9 | |
| Save a page from an address in old notes | done / done | 2 / 1 | |
| See a remembered site again | minor issue / done | 200 / 135 | Open: when the picture of a menu is lost, nothing shows the way to the other pages |
| Check from which year the copy is | minor issue / with help | 7 / 16 | Open: files with a distant date are not named, and the docs do not say how to see the date later |
| Save a page in another language | done / minor issue | 46 / 49 | Open: the same links to pages that were not saved |
| Save the front page of W3C Spain | done | 25 | |
| Save all of a very small site | minor issue | 47 | Now the docs say what `Complete` covers, and an empty start page is named |
| Move the copy to another place | done | 18 | |
| Run the command again on a finished copy | done | 2 | |

## Limit, stop and continue

| Goal | Result | Time | Note |
|---|---|---|---|
| Stop in the middle and go on later | done / done | 53 / 50 | |
| Try a few files first, then more | done / done | 12 / 53 | |
| Continue after the file limit | done | 42 | |
| Find out if anything is missing | with help | 35 | Now an empty start page is not called complete |
| Save one section, without a part of it | minor issue | 80 | Open: a low limit can go to lists instead of pages |
| Save just one page | done | 21 | |
| Change an option halfway | done | 27 | |
| Begin again from zero | minor issue | 140 | A low limit gave one page. Now Usage says so |
| Save beside files of your own | done | 72 | |
| Keep your own changes in a saved page | done | 11 | |

## Look at difficult sites

| Goal | Result | Time | Note |
|---|---|---|---|
| WordPress News, 2018 | minor issue | 62 | Open: the summary does not name the pictures and styles that wait |
| A Squarespace front page, 2022 | **failed** | - | The page opened almost white. Now 10 of its pictures show without a script. Three wide ones stay hidden by the site's own stylesheet |
| Bootstrap, 2019 | with help | 47 | A wrong click of the tester lowers the result |
| Keep the links to other sites | done | 58 | |
| Save the same site in less space | minor issue | 91 | Open: `--optimize-images` saves little |
| Read an old phpBB forum | **failed** | - | A limit of 40 files gave only the front page. The behaviour is the same. Now Usage says so |
| Look something up in old Java documentation | minor issue | 138 | Open: the first copy had lists and no class page |

## Docker and home servers

| Goal | Result | Time | Note |
|---|---|---|---|
| Run the Docker example on a Mac | done | 29 | |
| Find the result | done | 3 | |
| Continue where it ended | done | 22 | |
| Save a first site on a home server | with help | 81 | A wrong click of the tester lowers the result |
| Show the copy to others at home | minor issue | 27 | Now Usage says how to keep the server running |
| Add a second site | minor issue | 53 | Now Usage says to take another port |
| Save a site once a week | with help | 97 | Now Usage has a Docker line for this. That line was not run |

## Settings, scheduled runs and Python

| Goal | Result | Time | Note |
|---|---|---|---|
| Keep the settings in `.env` | with help | 65 | A wrong click of the tester lowers the result |
| Run at night with a short log | minor issue | 82 | Open: with `--quiet` the log has no progress until the run ends, only problems and notes on the folder |
| React to the exit status in a script | minor issue | 26 | Open: a mistyped name in `.env` only gives a warning |
| Save one page from Python | done | 72 | |
| Save the start of a site from Python | done | 22 | |
| Handle errors in Python | done | 9 | |
| Tell the user which file to open | done | 49 | |
| Understand a refusal of the archive | with help | 58 | Open: "some minutes" has no figure |
| Handle that refusal in a script | done | 54 | |

## Upgrade

| Goal | Result | Time | Note |
|---|---|---|---|
| Upgrade from 1.6.0 | minor issue | 55 | Open: the upgrade notes name a section of the changelog without a link |
| Continue an unfinished copy of 1.6.0 | minor issue | 42 | Now the command stops and asks for a new folder |
| Decide about a finished copy of 1.6.0 | minor issue | 20 | Now the changelog says that it can stay, after a check |
| End up with a good copy | done | 52 | |
| Upgrade from 1.6.1 | done | 25 | |
| Repeat the old command after that | done | 4 | |

## Open points

The test gave 103 findings: 1 blocker, 8 major, 72 minor and 22 cosmetic. Of these, 52 led to a change. The other 51 are open: 38 minor and 13 cosmetic. The notes above have some of them. These two need more than a small change:

- **Pages that need scripts.** Scripts of other sites are not saved, except those of Squarespace. A page that builds itself with them can stay partly empty offline. The summary names these sites under `Online only`.
- **Low file limits.** The files of a page come before further pages. On a site with many styles and pictures, a limit of 40 can give one page. `--exclude` can leave out files that you do not need.

Other open points that more than one tester met:

- A mail address that was turned off still looks like a link.
- After `--single-page`, the summary does not count the menu links that became text.
- A link that became text can still look like a link, and nothing shows where it led.
- After `--fresh`, the summary does not say what was replaced and what stayed.

## What held

- A folder with a user's own files was refused, and the files stayed as they were.
- A repeat of the command left a finished copy alone and sent no request.
- After Ctrl-C, or after the process was killed, the same command finished the copy. A command with `--fresh` began again. The advice now says what to write instead.
- The numbers in the summary matched the files on disk.
- `--help`, the configuration page and the program agreed on all options and defaults.
- Every shell command in the README and on the main docs pages worked in zsh and bash.

## Not covered

- Windows. The commands for it were only read.
- A large site from start to end, and a disk that fills up during a walk.
- Phones and screen readers.
- The Squarespace page on a computer with Internet access.
- Links from the docs to other sites. None was opened.
- The published packages. The testers installed the build from a local index, and a local test server played the archive that refuses.
- Chance. Most journeys were walked once, and all testers were of the same kind. They can miss the same problem.

## Repeat the test

1. Choose the build, and note its commit and the date.
2. Give the tester one goal from the tables. Do not give the command. The tester may read the README, this site and `--help`, but not the source code.
3. Start in a new, empty folder. Use a small `--max-files` and the default `--request-delay`, because the archive is a public service.
4. Let the tester open the copy in a browser with the network off.
5. Write down the result, the time to the first useful result, and the exact text that confused the tester.
6. Repeat each problem once from a clean start before you list it.
7. After a fix, walk the same goal again with a new tester. Then change its row here. Begin with the two failed journeys and the weekly Docker run.

A tester that is a program cannot say how a journey feels. If you walk one yourself, open an [issue](https://github.com/GeiserX/Wayback-Archive/issues) and tell us where you paused, guessed, waited, or saw a result you did not trust.
