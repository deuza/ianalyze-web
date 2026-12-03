# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- The annotated PGN carries the evaluation of each move of the main line
  in an `[%eval]` command, the form of Lichess and of python-chess:
  `[%eval 0.23]`, `[%eval #3]`. The figures are those of section 3 of
  the summary, copied. Chess software that draws the evaluation of a
  game, as a graph or a bar, reads them. The move that gives mate, a
  null move and the moves of a variation get no command. The commands
  that a site left in the notes of the player are still dropped. Both
  prompts ask for it; the archive does not change.

- The language of the analysis: a list in the page, English by default,
  then Arabic, Chinese, Dutch, French, German, Italian, Portuguese,
  Russian and Spanish. The choice is kept in the browser with the other
  answers about the player. It is a closed list and not a free text:
  the prompt receives a name written in the code, never a text typed in
  the form. In English the prompt does not change; the archive is the
  same in every language.

- Three more choices about the analysis, closed lists too, kept in the
  browser like the language: how the AI addresses the player, informal
  or formal, asked for a language other than English; how much
  commentary, light, standard or detailed; the tone, friendly or
  direct. Each default leaves the prompt as it was.

- The page says under the game, as soon as it is pasted, that a game
  which is not finished is not analyzed, and does not send it.

- `deploy/INSTALL.md` shows what the test suite prints when all is
  well, and what the skipped tests are.

### Changed

- For a game of Lichess the page no longer asks what Lichess gives: the
  names of the players, their ratings and the time control of the
  game. The side is not asked either when a username is given or when
  the address ends with `/white` or `/black`.

- A game that is not finished is refused, pasted or fetched from
  Lichess: the page is there to learn from a complete game. A game is
  finished when its result is `1-0`, `0-1` or `1/2-1/2`, in its Result
  tag or after its moves, or when it ends on a mate or a stalemate. The
  refusal does not say what would make the game pass.

### Fixed

- The test suite wrote a line of the log of a collection among its
  dots, "Result repeated at the end of the file", which looked like a
  fault and was none.

## [1.0.0] - 2026-11-29

The first version whose number commits to something: the application
runs in production, its code was audited as a whole, and
`docs/TECHNICAL.md` now says what a version guarantees. An installation
of 0.1.2 copies the unit of the worker again and runs
`systemctl daemon-reload` before it restarts the worker; nothing else
is to be copied.

### Added

- `docs/TECHNICAL.md`, section 12: what a version guarantees, and what
  stays internal.
- `check-config` also says whether the engine, the Lichess token and
  the catalog of openings are there, one line each, and ends with 1 if
  something is missing: what a collection would only meet at the first
  analysis. `deploy/INSTALL.md` runs it after the catalog, and shows
  what it prints.
- `docs/TECHNICAL.md` describes the collection itself: the checks of
  the game, the requests to the explorer, the engine, each file of the
  archive and the prompt templates.
- What to set on a web server that sits behind a reverse proxy or a
  CDN, tried with `mod_remoteip` and with `real_ip_header`.
- The detective of the icon next to the title of the page.
- The deposit and the requests for news give up after a delay, 60 and
  30 seconds, as the fetch of the archive already did: the page says
  that the server could not be reached, or asks again, instead of
  waiting for ever without a word.
- The unit of the worker stops starting it again after five failures in
  a minute, on a wrong settings file for example. An installation takes
  it by copying the unit again, then `systemctl daemon-reload`.

### Changed

- The documentation stands on its own: it no longer sends the reader to
  the repository of IAnalyze, the command-line tool that came first,
  which is named once, for the curious.
- Stockfish is presented as what it is, the one thing nothing works
  without, and the Lichess token as strongly recommended: free, created
  without any permission, held by the server alone.
- `release.php` tells two things apart. With `leaving=1`, sent by a page
  that goes away, it marks a departure whatever the state of the
  analysis. Without it, the page says that it holds the result, which is
  refused with 409 while the analysis runs. The origin of the request is
  no longer looked at there: the identifier is the key.
- A page that leaves also has a result that waits erased `leave_grace`
  seconds later, where only a running analysis was stopped.
- The archive no longer carries paths of the server: `collection.json`
  names the token file, the catalog and the engine by their last
  component, and `summary.md` the engine likewise.
- During the rest that follows an HTTP 429, `summary.md` says that the
  explorer was left alone after it, no longer that it is disabled in
  the configuration.
- The name of the opponent given by the player fills an empty tag also
  when the side was read in the tags of the game.
- The wait tells its progress in moves, no longer in plies under the
  name of moves.
- The page asks for the names of the players once a side is known: a
  name goes into the tag of a side.
- The README names Ubuntu 24.04 next to Debian 13: the application was
  tried there too.
- `deploy/INSTALL.md` shows, under each check of its step 9, what the
  command must print, says how to install without a Lichess token, and
  what an update must copy again.
- `deploy/uninstall.sh` shows in its plan the reload of systemd and the
  removal of the group.
- The Apache configuration loses a line that had no effect; nothing is
  to be copied again for it.

### Removed

- Code that nothing used, most of it inherited from the command line of
  IAnalyze: what was specific to macOS, four conditions of the prompt
  templates that no template tested or that were always true, with the
  branch of the full template for a collection without the answers of
  the player, and defaults and branches that no caller reached. The
  prompts rendered do not change.

### Fixed

- A game whose result is written twice at the end, as chess-mail.com
  exports them, was called unreadable by the page, in red, and every
  question was asked again, although the server reads such a game and
  so do the usual chess programs. The page now reads it too; what is
  sent stays the text as it was given.
- A page reloaded just as its analysis ended, before it knew, lost its
  result: its departure was taken for "the result is fetched".
- A page closed just before its analysis ended left the result on the
  server for `result_ttl` seconds.
- Two rare errors of the worker, a state or a folder that cannot be
  written, put the identifier of the analysis in the journal, and the
  first left the page reading the progress of a collection that was
  over.
- With an engine that misbehaves, python-chess could write a position
  on the standard error, hence in the journal.
- The page asked for names that the server then ignored: that of the
  opponent when the side came from the tags, both when no side was
  known.
- When the archive could not be taken into the page, the page still
  said that the browser was saving it and that the result had left the
  server.
- A request larger than PHP accepts was told to give a game or an
  address; it is now told that it is too large.
- A purge between two calls could make `download.php` log a path.

### Security

- A game given by its Lichess address made the server ask Lichess for
  it at each deposit, without a pause, and an HTTP 429 of that export
  was not heeded: a visitor could make the server hammer Lichess. Two
  such downloads are now spaced by `pause` seconds, and a 429 of the
  export rests Lichess for `explorer_rest` seconds, like one of the
  explorer; meanwhile the page asks for the PGN instead.

## [0.1.2] - 2026-11-29

### Added

- `docs/TECHNICAL.md` says how to run the browser tests: Node.js,
  Playwright and its Chromium, and the screenshots.
- A notice for a browser without JavaScript: the page does not work
  without it, and now says so.
- `deploy/uninstall.sh` undoes the installation, the worker first and
  its user last. It shows what it will do and asks first; `--dry-run` only shows, and the
  settings and the Lichess token are kept unless `--purge` is given,
  which removes the settings and moves the token to `/root`.

### Changed

- The page is served under `/ianalyze/` instead of `/ianalyze-web/`, in
  both server configurations. An existing installation copies its
  configuration again and reloads the web server; the old address is
  not redirected. The names of the repository, of the service and of
  the directories do not change.
- The nginx configuration limits its three hardening headers to
  `/ianalyze/`, like the content security policy: a site that shares
  the `server` block keeps its own.
- "Analyze another game" waits for the archive to be in the page.

### Fixed

- A request for news already on its way when the tab was closed could
  cancel the departure of the page: the analysis then went on until
  `heartbeat_timeout`. A reloaded page now says that it is back
  (`status.php?back=1`), and only that, or a heartbeat seen well after
  the departure, cancels it.
- The archive that the page fetches is given two minutes: past that,
  the link falls back on the server instead of waiting for ever.
- A step of the system clock could stop an analysis in progress, or
  keep one that nobody waited for: the worker no longer compares the
  dates of the files with the time.
- An HTTP 429 of the Lichess explorer was forgotten when the collection
  failed or was stopped afterwards: the next analysis queried the
  explorer again.
- A directory in place of the request held the single slot until the
  worker was restarted.

## [0.1.1] - 2026-11-29

### Changed

- `pyproject.toml` names Python 3.13 as the target of the formatter, the
  version the project is tested on, and `docs/TECHNICAL.md` says what
  this file is for.

### Fixed

- A page closed within milliseconds of the start of its analysis was
  not seen as gone: the analysis went on until `heartbeat_timeout`. The
  mark of the departure was compared with a time read on another clock
  than that of the files. Seen as a test that failed now and then on a
  fast machine.

## [0.1.0] - 2026-11-29

First published version: [IAnalyze](https://github.com/deuza/IAnalyze)
5.0.1 behind a web page.

### Added

For the player:

- A page with the questions of IAnalyze. The game is pasted in PGN,
  opened from a PGN file that the browser reads itself, or given as a
  Lichess address or identifier; `https://lichess.org/game/<identifier>`
  and the addresses that end with `/white` or `/black` are read, the
  latter giving the side of the player.
- Two results to choose from: an archive and its prompt, or a short
  prompt alone. The page says which one suits which AI, on what the
  trials of IAnalyze showed, in a note folded by default.
- The pasted game is read in the browser by chess.js 1.4.0, which sums
  it up and tells which questions it leaves open: the side, the names
  and the time control are only asked when the game does not give them.
  The server keeps the last word on the game.
- A wait with a progress bar and an estimate of the time left. The
  analysis goes on while the tab is in the background, and is taken back
  after a reload.
- The prompt shown in the page, with a button to copy it; the archive
  handed to the browser as a download, with a link to save it again.
- Usernames, rating, usual time control and annotator kept in the
  browser for the next game, never on the server, with a link that
  forgets them and clears the form.
- An icon for the page.

For the privacy of the player:

- Nothing waits on the server once an analysis is done: the page takes
  the prompt and the archive, then has the server erase them. The page
  warns before it is closed or reloaded with a result that only exists
  there.
- A page that is closed during the wait tells the server: its analysis
  is stopped and erased `leave_grace` seconds later, 15 by default. An
  analysis whose page gives no news is stopped and erased after
  `heartbeat_timeout` seconds, a result that is not fetched after
  `result_ttl` seconds.
- No session, no cookie, no database. Nothing of a game goes to the
  journal of the service: no move, no name, no identifier, no address.

For the administrator:

- The `ianalyze_web` package: the collection of IAnalyze 5.0.1, cut into
  modules and freed from the terminal. For a same game, the same answers
  and the same settings, it writes the archive and the prompts of the
  command line of IAnalyze, apart from the lines that name the program
  and the source of the game.
- The worker, `python3 -m ianalyze_web worker`: one analysis at a time,
  no queue, each collection in a process and a session of its own,
  stopped by SIGTERM, then by the kill of its process group. A lock held
  by the process keeps a second worker from starting.
- The web front, in `www/`, the only folder to be served: four entry
  points in PHP without any extension. `submit.php` drops a request,
  `status.php` gives the state, `download.php` serves the archive,
  `release.php` tells that the result is fetched or that the page is
  leaving. Requests sent by the page of another site are refused.
- An exchange directory between the two, `/run/ianalyze-web` by default,
  where the front writes in one folder only.
- Server settings in an INI file, every one checked: depth, threads,
  hash, MultiPV, explorer, timers, and two limits refused before
  anything is written, the size of the PGN (`max_pgn_bytes`) and the
  length of the game (`max_game_plies`).
- The Lichess explorer stops at the first HTTP 429, without a second
  try, and is left alone for `explorer_rest` seconds.
- A command line, `python3 -m ianalyze_web`: `worker`, `collect`,
  `install-catalog` and `check-config`.
- What it takes to put the application into service, in `deploy/`: an
  Apache and an nginx configuration with the same hardening headers and
  the same content security policy, without `unsafe-inline`; the systemd
  unit of the worker, with a dedicated user and its hardening; the
  settings file with every default; `INSTALL.md`, the steps one by one.
- The documentation, in English and in French: `README.md`, with
  screenshots of the three views, `docs/TECHNICAL.md` and
  `deploy/INSTALL.md`.
- A test suite, `python3 -m unittest`, with a fake UCI engine, a fake
  explorer, the front under `php -S` and the page in a browser.

[unreleased]: https://github.com/deuza/ianalyze-web/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/deuza/ianalyze-web/compare/v0.1.2...v1.0.0
[0.1.2]: https://github.com/deuza/ianalyze-web/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/deuza/ianalyze-web/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/deuza/ianalyze-web/releases/tag/v0.1.0
