[![License: CC0](https://img.shields.io/badge/license-CC0_1.0-lightgrey.svg?style=plastic)](https://creativecommons.org/publicdomain/zero/1.0/)
![Hack The Planet](https://img.shields.io/badge/hack-the--planet-black?style=plastic&logo=Debian&logoColor=white)
![Built With Love](https://img.shields.io/badge/built%20with-%E2%9D%A4%20by%20DeuZa-red?style=plastic)

![GitHub release](https://img.shields.io/github/v/release/deuza/ianalyze-web?label=release&style=plastic)
[![GitHub last commit](https://img.shields.io/github/last-commit/deuza/ianalyze-web?style=plastic)](https://github.com/deuza/ianalyze-web/commits/main)
![GitHub commit activity](https://img.shields.io/github/commit-activity/t/deuza/ianalyze-web?style=plastic)
![GitHub code size in bytes](https://img.shields.io/github/languages/code-size/deuza/ianalyze-web?style=plastic)

# IAnalyze-web

Version française : [README.fr.md](README.fr.md)

IAnalyze-web is a web page that prepares the analysis of one of your chess games by an LLM *(called the analyst in the rest of this document)*, Claude above all.

You paste a game, or give the address of a Lichess game, and you answer a few questions. The server gathers the figures: the Stockfish evaluation of each move, with the best move and its continuation behind each weak move, the statistics of the Lichess explorer and the names of the openings.\
You get them back as a zip archive, with the prompt that goes with it, or as a short prompt alone.

![The form: the game, the questions, the choice of what you get](docs/images/form.png)

You paste the prompt into a new conversation with Claude, you attach the zip file, and you get back your game, annotated move by move, and a summary of your errors.\
The LLM explains, it does not compute: the evaluations come from Stockfish, the theory comes from the explorer and the catalog.

*The page produces no analysis: it gives the analyst reliable figures, and the prompt makes it stick to them.*

What the server checks, queries and writes is described file by file in [docs/TECHNICAL.md](docs/TECHNICAL.md).

The page, its messages, the archive and the prompt are in English, and the analysis is asked for in English.

## Contents

- [1. Using the page](#1-using-the-page)
  - [The game](#the-game)
  - [The questions](#the-questions)
  - [The wait](#the-wait)
  - [What you get](#what-you-get)
- [2. Choosing an LLM](#2-choosing-an-llm)
- [3. What stays on the server](#3-what-stays-on-the-server)
- [4. Installation](#4-installation)
- [5. Settings](#5-settings)
- [6. Going further](#6-going-further)
- [Licenses](#licenses)

---

## 1. Using the page

The page is made for a desktop browser, with JavaScript. Nothing is to be installed on your side, and no account is asked for.

### The game

Two ways to give it:

- **Paste a PGN**: a single game, finished, in standard chess, from the initial position, in English notation (K, Q, R, B, N). The page reads it at once and sums it up in a line: `MyUsername - Opponent, 1/2-1/2, 5 moves`. Instead of pasting, you can open a `.pgn` file with the button below the area: your browser reads it and puts its text there, as if you had pasted it.
- **Lichess game**: its address, `https://lichess.org/AbCdEfGh` or `https://lichess.org/game/AbCdEfGh`, or its identifier of 8 or 12 characters. An address that ends with `/white` or `/black` also tells which side you had.

**Only a finished game is analyzed**: the page is there to learn from a complete game, not to help in one that is still being played. A game is finished when it says so, by its result, `1-0`, `0-1` or `1/2-1/2`, in its Result tag or after its last move, or when it ends on a mate or a stalemate. If your game is over and its text does not say it, write the result at the end of the moves.

The summary under the PGN is a comfort, not a verdict: the server reads the game again, with its own rules, and has the last word in both directions. A game that the page does not manage to read can still be sent.

### The questions

All are optional: an empty field keeps its default, shown in grey.

| About you | |
|---|---|
| Your usernames | your player names, separated by commas: they tell which side you played |
| Your rating | approximate Elo points, from 100 to 3500 |
| Your usual time control | `15+10`, `14 days`, `10 moves in 50 days`, `5 days + 36 hours` |
| Annotator of the final PGN | left empty, the analyst names itself |

These four answers do not depend on a game: they are kept in your browser for the next one, never on the server. A link forgets them and clears the form.

| About this game | |
|---|---|
| Scope | the first N moves, or the whole game |
| What you want to understand | in your own words; left open by default |
| Particular context | time trouble, fatigue, unknown opening, particular opponent |
| Other comments to include in the final PGN | in your own words; none by default |

The side you played, your name, the name of your opponent and the time control of the game are only asked when the game does not give them. A name is asked once the side is known: it goes into the tag of that side.

### The wait

![The wait: the progress bar and the last line of the log](docs/images/wait.png)

An analysis takes from a few seconds to a few minutes, more on a slow machine: it depends on the length of the game and on the server. The page shows the move that Stockfish is evaluating and an estimate of the time left.

**Keep the tab open.** You can switch to another tab or window meanwhile: the analysis goes on. The server only works for a page that keeps asking for news: if you close the tab, the analysis is stopped and erased within seconds; if the browser puts it to sleep, after three minutes.

The server runs one analysis at a time. If another one is under way, the page tells you to try again in a few minutes: there is no queue.

### What you get

![The result: the prompt, to be copied, and the archive](docs/images/result.png)

Two routes, chosen in the form:

- **An archive and its prompt**, for Claude: the zip file is handed to your browser as a download, and the prompt is shown with a button to copy it. You paste the prompt into a conversation and attach the archive.
- **A short prompt alone**, for any other LLM: it carries the game and the evaluations, and is pasted as it is, without an attachment.

Either way, the analyst returns your game annotated move by move, in PGN: a game made to teach, to be opened in [Scid vs. PC](https://scidvspc.sourceforge.net/) or in any other chess program.

From that moment the result only exists in the page: copy the prompt, and check that the archive is saved, before you close or reload it.

What the archive holds is described in [docs/TECHNICAL.md](docs/TECHNICAL.md), section 7.

## 2. Choosing an LLM

**Go for Claude**: this advice comes from the trials of the author, on real games. The other LLMs were only tried on their free plans.

| Route | What the LLM needs | In the trials |
|---|---|---|
| An archive and its prompt | to open a zip file, run code, return a file | only Claude made full use of the archive: each time, it returned an annotated game that passed every check |
| A short prompt alone | a plain conversation | the fallback for the other LLMs, which do rather well with it |

**Trust the figures, check the stories.** Whatever the LLM, the figures it quotes come from Stockfish and from the explorer, not from it. Its stories are another matter: an LLM can put a piece on the wrong square in a sentence. Set up the board and replay what it tells you.

## 3. What stays on the server

Nothing.

- The game, the answers and the result live in memory (`/run`), never on a disk, and only as long as they are needed.
- The page takes the result as soon as the analysis is done, and has the server erase it at once.
- An analysis whose page is closed is stopped and erased within seconds, and so is its result if it had just ended; one whose page stops asking for news without a word, a browser that crashed or fell asleep, after three minutes.
- A result that its page neither takes nor leaves is erased after 15 minutes (`result_ttl`).
- The journal of the service names neither a move, nor a player, nor an address.
- No account, no cookie, no session, no database.

What the web server itself writes in its access log, an address and a time for each request, is its own business: the game is never part of it.

## 4. Installation

For a Debian 13 (Trixie) server that already runs Apache, or nginx, with php-fpm. It was also tried on Ubuntu 24.04, with Python 3.13, where its whole test suite passes; nothing else is aimed at. The steps, one command at a time, are in [deploy/INSTALL.md](deploy/INSTALL.md); the page is then served under `/ianalyze/`. [deploy/uninstall.sh](deploy/uninstall.sh) undoes them.

What it takes:

- Python 3.13, that of Trixie, and [python-chess](https://python-chess.readthedocs.io/en/latest/) in a virtual environment of its own: Debian does not package it
- **Stockfish**, without which nothing is analysed: every figure of an analysis is one of its evaluations. `apt install stockfish`
- PHP 8 through php-fpm, without any extension
- **A Lichess token**, strongly recommended: the opening statistics, hence the move where the game leaves the theory, come from the explorer of [Lichess](https://lichess.org/), which only answers with one. It is free: an account on Lichess, itself free, then a token created without ticking any permission. Only the server holds it; the players need no account. Without one, set `enabled = no` in the settings: the analysis is done on the engine alone

What the installation puts in place:

| What | Where |
|---|---|
| the repository, of which the web server only serves `www/` | `/opt/ianalyze-web/app` |
| the virtual environment | `/opt/ianalyze-web/venv` |
| the settings and the token | `/etc/ianalyze-web/` |
| the catalog of openings | `/var/lib/ianalyze-web/` |
| the worker, a systemd service under a user of its own | `ianalyze-web.service` |

The web server never runs the engine and never reads the token: it drops a request, and the worker does the rest.

## 5. Settings

They live in `/etc/ianalyze-web/ianalyze-web.ini`, and none of them ever comes from the player. [deploy/ianalyze-web.ini](deploy/ianalyze-web.ini) lists them all, at their default. The ones a machine calls for first:

| Setting | Default | |
|---|---|---|
| `depth` | 18 | search depth of Stockfish: the time of an analysis grows very fast with it |
| `threads` | the number of processors | threads of the engine |
| `max_game_plies` | 300 | longest game accepted, in plies |
| `heartbeat_timeout` | 180 | seconds without news of the page before an analysis is stopped |
| `enabled` | yes | `no` skips the opening statistics, and needs no token |

After a change:

```bash
systemctl restart ianalyze-web
```

## 6. Going further

- [deploy/INSTALL.md](deploy/INSTALL.md): the installation, step by step, for Apache and for nginx
- [docs/TECHNICAL.md](docs/TECHNICAL.md): how it works, the exchange between the web front and the worker, the hardening, the tests, and how to take over the code
- [CHANGELOG.md](CHANGELOG.md): the history of the versions
- For the curious: [IAnalyze](https://github.com/deuza/IAnalyze), the command-line tool that served as the proof of concept. It is a tool of its own; its checker, `verify-analysis.py`, reads an archive made here as it is

## Licenses

- Catalog of the openings of Lichess (chess-openings): CC0. It is downloaded at installation, not distributed with this repository.
- python-chess, installed in the virtual environment: GPL-3.0-or-later.
- Stockfish, installed by your system: GPL-3.0.
- chess.js 1.4.0, by Jeff Hlywa, distributed in `www/assets/`: BSD-2-Clause. Its license is in its code.
- All the rest of this repository is under the [CC0](LICENSE) license: do whatever you want with it :)

[![CC0](https://mirrors.creativecommons.org/presskit/buttons/88x31/svg/cc-zero.svg)](https://creativecommons.org/publicdomain/zero/1.0/)

<p align="center">With ❤️ by <a href="https://github.com/deuza">DeuZa</a></p>
