# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-11-29

First published version.

### Added

- The `ianalyze_web` package: the collection of
  [IAnalyze](https://github.com/deuza/IAnalyze) 5.0.1,
  cut into modules and freed from the terminal. For a same game, the same
  answers and the same settings, it writes the same archive and the same
  prompts as the command line of IAnalyze.
- `collect()`, the whole collection as a function: the game arrives as
  the bytes of a pasted PGN or as a Lichess address or identifier, the
  answers of the player as data, the settings from the server.
- Answers of the player received as data (`answers.py`): an allow list
  of fields, each one checked with the rules of the questions of
  IAnalyze, 255 characters at most, no quote, backslash, bracket or brace
  in a name.
- Server settings in an INI file (`config.py`): depth, threads, hash,
  MultiPV, explorer, with the bounds that the command line of IAnalyze
  checked. An unknown section or setting stops everything.
- Two limits set by the server: the size of the PGN (`max_pgn_bytes`)
  and the length of the game (`max_game_plies`), refused before anything
  is written.
- Two kinds of failure: `Refusal`, whose message is meant for the
  player, and `ServiceError`, whose message is meant for the
  administrator.
- A clean stop on SIGTERM: the engine is stopped, the pause between two
  requests to the explorer is cut short, no file is left half written.
- Progress as data: log lines and steps (phase, plies done, plies
  expected) go to a sink chosen by the caller, so that nothing of a game
  reaches the journal of a service.
- A command line for the worker and the administrator,
  `python3 -m ianalyze_web`: `collect`, `install-catalog` and
  `check-config`.
- The explorer stops at the first HTTP 429, without a second try, and
  reports it to the caller.
- A test suite, `python3 -m unittest`, with a fake UCI engine and a fake
  explorer.
- The worker, `python3 -m ianalyze_web worker`: it serves one analysis
  at a time from an exchange directory, `/run/ianalyze-web` by default.
  The web front drops its request in a single slot, by a link that fails
  when the slot is taken, and reads the state and the result that the
  worker writes.
- Each collection runs in a process and a session of its own. The worker
  stops it with SIGTERM, then kills its process group if it does not
  stop.
- An analysis is stopped and erased when the page gives no heartbeat for
  `heartbeat_timeout` seconds, or when it lasts longer than `job_timeout`
  seconds. A result is erased once fetched, or after `result_ttl`
  seconds.
- After an HTTP 429, the explorer is left alone for `explorer_rest`
  seconds: the next collections skip it.
- A `[worker]` section in the settings file, and a `--no-explorer` option
  for `collect`.
- A lock held by the worker process, never a lock file to remove by
  hand: a second worker on the same directory refuses to start.
- The web front, in `www/`, the only folder to be served: four entry
  points in PHP, without a session, a cookie or a database.
  `submit.php` drops a request, `status.php` gives the state and tells
  the worker that the page is still there, `download.php` serves the
  archive, `release.php` tells that the result is fetched.
- The prompt of a finished analysis comes in the answer of
  `status.php`, to be shown in the page: only the archive is downloaded.
- A deposit answers 503 `busy` while an analysis is under way, and 503
  `unavailable` when the worker is not running.
- Requests sent by the page of another site are refused, on their
  `Origin` and `Sec-Fetch-Site` headers.
- The page, `www/index.php`: the form with the questions of IAnalyze,
  the wait with its progress bar, then the prompt with a button to copy
  it and the archive to save.
- Nothing waits on the server once an analysis is done: the page takes
  the prompt and the archive at once, then has the server erase them.
  The result then only exists in the page, which warns before it is
  closed or reloaded.
- The archive is handed to the browser as a download as soon as the
  analysis is done, without a click; a link saves it again.
- Under the choice of the route, the page says what the trials of
  IAnalyze showed: only Claude made full use of the archive, and the
  short prompt is the fallback for the other AIs. The name links to
  <https://claude.ai/>.
- An nginx configuration, `deploy/nginx/ianalyze-web.conf`, with the
  same headers and the same content security policy as the Apache one.
- The documentation: `README.md`, with screenshots of the three views,
  and `docs/TECHNICAL.md`.
- French versions of the README, of the technical documentation and of
  the installation steps, in `.fr.md` files.
- An icon for the page, the detective emoji, as `www/favicon.svg`. The
  content security policy of both server configurations gains
  `img-src 'self'` for it.
- A Lichess address that ends with `/white` or `/black` gives the side
  of the player, when neither the tags of the game nor the answers do.
- The page says which route suits which AI, and that the annotated game
  is made to be opened in Scid vs. PC.
- The page and the entry points read by GET also answer HEAD, which
  probes and `curl -I` send.
- A refused or failed request is forgotten by the server as soon as the
  page has read its outcome, like a result.
- What it takes to put the application into service, in `deploy/`: the
  Apache configuration (alias `/ianalyze-web`, hardening headers, a
  content security policy without `unsafe-inline`), the systemd unit of
  the worker (dedicated user, runtime directory removed when the service
  stops, hardening), the settings file with every default, and
  `INSTALL.md`, the steps one by one.
- The pasted game is read in the browser by chess.js 1.4.0, which gives
  a summary of it and tells which questions it leaves open: the side,
  the names and the time control are only asked when the game does not
  give them. The server keeps the last word.
- Usernames, rating, usual time control and annotator are kept in the
  browser of the player for the next game, never on the server.
- The page asks for the state every three seconds, warns before it is
  left during an analysis, and takes an analysis back after a reload.
- No inline script and no inline style: the page fits a content security
  policy without `unsafe-inline`.
- A button to open a PGN file instead of pasting the game. The browser
  reads the file and fills the area of the game; nothing more is sent to
  the server than for a pasted game.
- A page that is closed during the wait tells the server
  (`navigator.sendBeacon` on `pagehide`): its analysis is stopped and
  erased `leave_grace` seconds later, 15 by default, instead of after
  `heartbeat_timeout`. A reloaded page comes back within that delay and
  keeps its analysis. The heartbeats remain the safety net.

### Changed

- The label of the archive route puts "(see below)" on a line of its
  own, in italics.
- `release.php` no longer answers 409 while the analysis runs: it takes
  the call as the departure of the page and answers 204.
- The page no longer asks to keep its tab visible: an analysis goes on
  while the tab is in the background, and is only stopped when the tab
  is closed or put to sleep by the browser. The warnings of the form and
  of the wait, and the README, now say so.

### Fixed

- A Lichess address of the form `https://lichess.org/game/<identifier>`,
  the one that Lichess writes in the Site tag of its games, was refused.
- A game written with dots alone between the moves, `1.e4 . c6`, was
  refused.
- "Forget them" only emptied the four answers kept in the browser: it
  now clears the whole form.
- "Analyze another game" came back to the form of the previous game: it
  now starts from an empty one, but for the answers kept in the browser.

[Unreleased]: https://github.com/deuza/ianalyze-web/compare/v0.1.0...dev
[0.1.0]: https://github.com/deuza/ianalyze-web/releases/tag/v0.1.0
