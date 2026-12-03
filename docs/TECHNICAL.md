# IAnalyze-web: technical documentation

Version française : [TECHNICAL.fr.md](TECHNICAL.fr.md)

The [README](../README.md) is enough to use the page and to know what an installation takes. [deploy/INSTALL.md](../deploy/INSTALL.md) gives the installation, one command at a time.

This document goes further. It is meant for whoever wants to understand how the page, the web front and the worker fit together, to harden or move an installation, or to take over the code.

## Contents

- [1. The parts](#1-the-parts)
- [2. An analysis, step by step](#2-an-analysis-step-by-step)
- [3. The exchange directory](#3-the-exchange-directory)
- [4. The web front](#4-the-web-front)
- [5. The page](#5-the-page)
- [6. The worker](#6-the-worker)
- [7. The collection](#7-the-collection)
- [8. Settings](#8-settings)
- [9. Hardening](#9-hardening)
- [10. Tests](#10-tests)
- [11. Taking over the project](#11-taking-over-the-project)
- [12. What a version guarantees](#12-what-a-version-guarantees)

## 1. The parts

```text
browser                 web server + php-fpm           worker (systemd)
-------                 --------------------           ----------------
index.php, app.js  -->  submit.php   --writes-->  /run/ianalyze-web/incoming/
                        status.php   <--reads---  /run/ianalyze-web/jobs/<id>/
                        download.php                     |
                        release.php                      v
                                                  python3 -m ianalyze_web collect
                                                  (one process per game: Stockfish,
                                                   Lichess explorer, archive, prompt)
```

| Part | Where | Runs as | Role |
|---|---|---|---|
| the page | `www/index.php`, `app.js`, `style.css` | the browser | the form, the wait, the result |
| the web front | `www/*.php`, `www/lib/` | the user of php-fpm | drops the request, reads the state and the result |
| the worker | `ianalyze_web/worker.py` | `ianalyze-web` | takes the request, runs the collection, watches over it, erases |
| the collection | `ianalyze_web/collect.py` and the modules it calls | `ianalyze-web` | everything that is done for one game |

The web front never runs the engine and never reads the Lichess token. The worker never listens on the network. The two only meet in the exchange directory.

## 2. An analysis, step by step

1. The page sends the form to `submit.php`, which checks its shape, draws an identifier and drops the request in the single slot of the exchange directory. A slot already taken answers "busy".
2. The worker takes the request at its next round, a quarter of a second later at most, and starts the collection in a process of its own.
3. The page asks `status.php` for the state every three seconds. Each question is also a heartbeat: the worker stops and erases an analysis that gives none for `heartbeat_timeout` seconds. A page that is closed says so on its way out (`release.php` with `leaving=1`, sent by `navigator.sendBeacon`): its analysis is stopped, or its result erased, `leave_grace` seconds later, without waiting for a longer delay.
4. The collection writes its progress, then its outcome. The worker frees the slot.
5. The page reads the prompt in the answer of `status.php`, takes the archive from `download.php` and keeps it in memory, then calls `release.php`: the worker erases everything at its next round.
6. The browser saves the archive. The result now only exists in the page.

A request refused by the collection, a game that is not one for example, follows the same path: its message comes back through the state, the page shows it and has the server forget it.

## 3. The exchange directory

`/run/ianalyze-web` by default, the setting `exchange_dir`. It lives in memory, is created when the service starts and removed when it stops. Moving it takes three changes that agree: `exchange_dir` for the worker, the environment variable `IANALYZE_WEB_EXCHANGE` for the front, to be set in the pool of php-fpm, and the unit, whose `RuntimeDirectory` is the only place where the worker may write. This was not tried elsewhere than at its default.

| Path | Written by | Role |
|---|---|---|
| `worker.lock` | worker | lock held as long as the worker lives |
| `incoming/request.json` | front | the single slot: the request being served |
| `incoming/beat.<id>` | front | heartbeat, touched each time the page asks for the state |
| `incoming/done.<id>` | front | the page holds the result |
| `incoming/gone.<id>` | front | the page is leaving, whatever the state of its analysis |
| `incoming/back.<id>` | front | the page is back, after a reload |
| `jobs/<id>/state.json` | worker, collection | progress, then outcome |
| `jobs/<id>/*.zip`, `*.prompt.txt` | collection | the result |
| `work/<id>/` | worker, collection | input and outcome of the collection, for the worker alone |

**The slot.** The front writes the whole request under a temporary name, then links it to `request.json`: the link fails if the slot is taken. The worker therefore never reads a request half written, and two deposits at the same instant cannot both win. The worker leaves `request.json` in place until the collection ends: this is what makes the machine serve one game at a time, without a queue.

**The request** is a JSON object: `id`, `ip`, `pgn_base64` or `source`, `prompt_only`, `answers`. The identifier is 32 hexadecimal digits drawn by the front with `random_bytes(16)`: it is the only key to the state and to the result. The PGN travels in base64, because it may not be UTF-8, which JSON cannot carry. The worker checks everything again: allow list of the keys, form of the identifier, size, and a regular file opened without following a symbolic link.

**The state** is a JSON object, whose `status` is one of:

| `status` | Other keys | |
|---|---|---|
| `running` | `phase`, `done`, `total`, `message` | `phase` is `starting`, `explorer` or `stockfish` |
| `done` | `archive`, `prompt` | file names; `archive` is null on the prompt-only route |
| `refused` | `message` | the request of the player; the message is meant for them |
| `failed` | | the server; the reason is in the journal of the service |

No folder `jobs/<id>` means no such analysis: wrong identifier, analysis abandoned, result expired or fetched.

**Rights.** The directory belongs to the user and the group `ianalyze-web`. The user of php-fpm joins that group: this is its only gain.

| Path | Mode | The front can |
|---|---|---|
| `/run/ianalyze-web/` | 0750 | enter |
| `incoming/` | 2770 | write: the only place |
| `jobs/`, `jobs/<id>/` | 0750 | read |
| `work/` | 0700 | nothing |
| `worker.lock` | 0600 | nothing |

The setgid bit of `incoming/` gives the group `ianalyze-web` to the files that the front creates there, in mode 0640: the worker reads them through its group.

## 4. The web front

Four entry points in `www/`, without a session, a cookie or a database. Everything answers in JSON, without caching, except the archive and the empty answer of `release.php`.

| File | Method | Answers |
|---|---|---|
| `submit.php` | POST | 202 `{"status": "queued", "id"}`; 503 `busy` with `Retry-After`; 503 `unavailable` when the worker is not running; 400 with a message; 413 for a body larger than PHP accepts |
| `status.php` | GET `id`, and `back=1` from a reloaded page | the state, `queued` while the request still waits for the worker; at `done`, the text of the prompt and `archive`, true or false, never a file name; 404 `unknown` |
| `download.php` | GET `id` | the archive; it erases nothing; 404 `unknown` |
| `release.php` | POST `id`, and `leaving=1` from a page that goes away | 204: without `leaving`, the page holds the result, which can be erased; with it, the page is leaving. 409 for a result claimed while the analysis runs; 404 `unknown` |

`index.php` is the page. The entry points read by GET also answer HEAD. Every refusal is `{"status": "error", "message"}`: 400 for a field or an identifier badly formed, 403 for a deposit sent from another site, 405 for another method, 404 for anything after the name of a script.

**What `submit.php` checks** is the shape, not the substance:

- an allow list of fields: `pgn` or `source`, `route` (`zip` or `prompt`), and the thirteen answers of `ANSWER_FIELDS` in `ianalyze_web/answers.py`. An unknown field refuses the request
- strings only: `pgn[]=x` makes PHP build an array, which is read as a missing field for the game, and refused for an answer
- 255 characters per answer, in valid UTF-8, and a PGN of 200 000 bytes at most. This last bound is a wide guard: the real one, `max_pgn_bytes`, is a setting that only the worker reads

The game and the answers themselves are judged by the collection.

**Deposits from another site** are refused, on their `Origin` and `Sec-Fetch-Site` headers: a form elsewhere must not start an analysis here in the name of a visitor. A client that sends neither, curl for example, is served. The three other entry points ask for the identifier, which is the key: whoever knows it can read the analysis, keep it and let go of it, wherever the request comes from.

**Files.** A path is only ever built from a checked identifier, and the two file names that the state gives are checked against the form that a collection writes before anything is read. The files of `lib/` stop at once unless an entry point has defined `IAW_ENTRY`: this lock does not depend on the web server.

The front needs nothing beyond the core of PHP: neither mbstring nor any other extension.

## 5. The page

Three views, the form, the wait and the result, one visible at a time. No framework and no dependency, except chess.js.

**No inline script, no inline style.** A view is shown or hidden with the `hidden` attribute, and the values coming from PHP travel in `data-*` attributes. The page therefore fits a content security policy without `unsafe-inline` (section 9).

**chess.js** reads the pasted game, gives a summary of it, and tells which questions it leaves open: the side, the names and the time control are only asked when the game does not give them, and a name only once a side is known, read in the tags or chosen: it goes into the tag of that side. It is a comfort and nothing more. It refuses games that the collection reads, a game with comments from another site for example, and accepts some that the collection refuses, a game that starts from a position: the page lets a game it could not read be sent, and the collection decides. One case is smoothed over: a result written twice at the end of the game, as chess-mail.com does, which the usual chess programs read, and the collection too. chess.js reads a copy without the second one; what is sent stays the text given.

**What the browser keeps.** `localStorage` holds the five answers that do not depend on a game, under `ianalyze-web.settings`. `sessionStorage` holds the identifier of the analysis under way, under `ianalyze-web.job`: a reload of the page takes it back. Neither is required.

**Background tabs.** Browsers slow down the timers of a hidden tab, down to one wake-up per minute in Chrome after five minutes. The default `heartbeat_timeout`, 180 seconds, leaves room for that: a tab left in the background keeps its analysis, and the page says so. Only a tab that is closed, or that the browser puts to sleep altogether, loses it.

**Opening a file.** The file button is not an upload: it has no `name` attribute, and the browser reads the file itself (UTF-8 when its bytes allow it, Windows-1252 otherwise, UTF-16 when a byte order mark announces it, the mark removed) and puts its text in the area of the game. The server receives the same `pgn` field as for a pasted game, under the same bounds and the same checks: nothing new reaches it. A file larger than the bound of the front is refused in the page.

**Closed tabs.** On `pagehide`, a page whose analysis is still on the server, running or done, posts its identifier to `release.php` with `leaving=1`, which leaves the mark `gone.<id>`. "I am leaving" is never "I hold the result": that is the same entry point without `leaving`, called once the page really holds its result, and it leaves `done.<id>`. A reload goes through the same event: the page comes back and says so with its first request for news (`back=1`), which leaves the mark `back.<id>`; a return that is not older than the departure cancels it. A plain heartbeat cancels it as well, in case the return was lost or overtaken by the departure, but only when the worker sees it more than a second after the mark: a request for news already on its way when the page closed may be served after the mark is left, and is not a page that came back. Without either after `leave_grace` seconds, the analysis is stopped and erased, or its result is, if it had ended meanwhile. A page that has its result no longer asks for news: for a result that waits, only the mark of return cancels a departure, and a reload whose departure reaches the server after its return loses the archive if the page has not taken it within `leave_grace` seconds. The heartbeats remain the safety net for what sends no signal: a browser that crashes, a network that drops, a machine that goes to sleep.

**Clocks.** For the heartbeat and the two marks, the worker never reads the date of a file as a time. From one round to the next, it notes that the date of the heartbeat or of the mark has changed, and counts from that round on its own monotonic clock: a step of the system clock neither stops an analysis nor keeps one that nobody waits for. Only the cleanup of stray files compares a date with the time, and no analysis depends on it.

**The icon** is `favicon.svg`, an emoji drawn by the font of the visitor: the only image of the page, and the reason for `img-src 'self'` in the policy.

**The archive** is fetched into the memory of the page, then handed to the browser by a click made by the script. The link stays, to save it again. Whether the browser asks where to save the file depends on its settings.

**No request waits for ever.** The deposit gives up after 60 seconds, a request for news after 30, the fetch of the archive after 120: the page then says that the server could not be reached, asks for news again, or lets the link fall back on `download.php`, the result staying on the server for `result_ttl`.

**The progress** is told in moves, as a player counts them; the server counts plies, and the bar follows the plies.

## 6. The worker

`python3 -m ianalyze_web worker` serves the exchange directory until SIGTERM. One round, every quarter of a second:

1. watch the collection under way: has it ended, is the page still there, has it lasted too long
2. if none is under way, take the request in the slot
3. erase the results that their page holds, those whose page has left, and those nobody came for

| Timer | Setting | Default | When it runs out |
|---|---|---|---|
| no news of the page | `heartbeat_timeout` | 180 s | the collection is stopped, everything is erased |
| the page left and did not come back | `leave_grace` | 15 s | the collection is stopped, or its result erased |
| longest analysis | `job_timeout` | 4 h | likewise: a safeguard against an engine that hangs |
| result that its page neither takes nor leaves | `result_ttl` | 900 s | the result is erased |
| Lichess left alone | `explorer_rest` | 900 s | the explorer is queried again, and games are fetched again |

**The collection runs in a session of its own.** To stop it, the worker sends SIGTERM, which the collection handles by stopping its engine and removing its partial files. After `stop_grace` seconds, the whole process group is killed. The group is killed after every collection anyway, against an engine that would have outlived it.

**The outcome** comes back as an exit code and a JSON object on standard output, which the worker sends to a file of `work/<id>/` (a pipe would block a collection that writes more than it holds): 0 done, 3 request refused, 4 failure of the server, 143 interrupted.

**Lichess** is asked two things from this server: the opening statistics of its explorer, and the game itself when the player gives an address. At the first HTTP 429 of the explorer a collection stops querying it, without a second try, and goes on without it; at one of the export the game cannot be had, and the collection is refused. Either way it says so in its outcome, whether it then ends, is refused, fails or is stopped because the page left. For `explorer_rest` seconds the worker then starts the next collections with `--no-explorer`, their summary saying why, and refuses at once a game given by its address, asking for its PGN instead. Two games are never fetched less than `pause` seconds apart either, the same pause as between two requests to the explorer: a form open to everyone must not make this server hammer Lichess. An HTTP 401, a refused token, stops the collection: the page says that the server could not complete the analysis, and the journal says why.

**The lock** is held by the process, not by a file: a second worker on the same directory refuses to start, and no stale lock ever has to be removed by hand.

**When it starts and when it stops**, the worker empties the exchange directory.

**The journal.** The worker and its collections never write a move, a name, an identifier or an address on standard error, which systemd sends to the journal. The log of a collection names the moves and the players: it goes to the state file, for the page of that player alone.

## 7. The collection

`ianalyze_web/` reads one game, queries the explorer, runs the engine, then writes the summary, the archive and the prompt. It analyses nothing itself: it gathers.

| Module | Content |
|---|---|
| `text.py` | decoding of the bytes, cleaning, atomic writing, redaction of the token |
| `source.py` | Lichess address or identifier, download of the PGN |
| `pgn.py` | lexical check and reading of the game |
| `timecontrol.py` | time controls |
| `answers.py` | answers of the player as data, side, headers, `context.md` |
| `config.py` | settings of the server and their bounds |
| `template.py` | prompt templates, in `templates/` |
| `catalog.py` | catalog of openings |
| `explorer.py` | token, client and collection of the explorer |
| `engine.py` | Stockfish |
| `summary.py` | `summary.md`, table of the short prompt |
| `archive.py` | checked zip |
| `collect.py` | `collect()`, the whole collection as a function |
| `progress.py` | log lines and steps, sent to a sink chosen by the caller |
| `worker.py`, `__main__.py` | the worker, the command line |

Two failures are told apart: `Refusal`, whose message is meant for the player and shown in the page, and `ServiceError`, meant for the administrator and written in the journal. A prompt that cannot be written fails the whole collection.

### The game and its checks

**The answers** come from the form, all at once. An empty field is a default. The settings come from the server, never from the player.

**A Lichess game** is given by its address or by its identifier, exactly 8 or 12 alphanumeric characters. An address must target lichess.org and carry the identifier at the head of its path, or after `/game/`, `/embed/game/`, `/embed/` or `/game/export/`; `https://lichess.org/game/<identifier>` is the form that Lichess writes in the Site tag of its games. An address that ends with `/white` or `/black` gives the side of the player when neither the tags nor the answers do. Another host, or another page of the site (study, analysis, puzzles), is refused without anything being sent to Lichess. The game is downloaded from `https://lichess.org/game/export/<identifier>`, which requires no token.

**A PGN** must hold a single game of standard chess, from the initial position: several games, or a FEN tag, are refused. It must also be finished: its result, read by python-chess in the Result tag or after the moves, is `1-0`, `0-1` or `1/2-1/2`, or its last position is a mate or a stalemate. A game whose result is `*` is refused, pasted or fetched from Lichess: the analysis is there to learn from a complete game. As soon as chess.js reads such a game the page says so under the area and does not send it: no analysis is started. Neither the page nor the server says what would make the game pass. The server still decides for a request that does not come from the page. A result repeated at the end of the text is not a second game. A pasted game is named `game` in the name of the archive, and its source reads `pasted PGN`.

The notation is checked before python-chess reads the game, because python-chess refuses nothing: it silently skips what it does not know. The moves must be written in English notation, K, Q, R, B, N: in another language, "Cf3" would be read "f3", and the analysis would be about another game. Allowed outside the comments: the tags, alone on their line and before the moves, the move numbers, the moves, dots alone between them (`1.e4 . c6`), the null move `--`, the NAGs, the annotation signs, the parentheses of the variations and the result. Refused, with the first word that was not understood: a comment or a variation that is never closed, free text outside the braces, a malformed tag line, a null move played in check. An illegal move is refused too, and named: python-chess would stop reading there, and the game would be analysed truncated.

**The side of the player** comes from the usernames compared with the White and Black tags, otherwise from the answer, otherwise from the address. A name given for the player or for the opponent fills an empty tag, never a tag that already holds a name; the game is then rewritten with its new tags.

### The explorer

One request per ply, to `https://explorer.lichess.org/lichess` or `https://explorer.lichess.org/masters` according to `database`. The position is given by the moves played since the start (`play`, in UCI notation), with `moves=256` and `topGames=0`; the `lichess` database also receives `variant=standard`, `speeds`, `ratings`, `since=2017-01` and `recentGames=0`. Each request carries the agent header `ianalyze-web/<version> (+https://github.com/deuza/ianalyze-web)` and the token, in the Authorization header. Each answer is kept as it is in `explorer/NNN-<uci>.json`: it is the answer about the position before that move.

The collection waits `pause` seconds between two requests. It queries the position before each move, which gives the rank and the frequency of the move really played, and stops, in this order of testing:

1. on an HTTP error, an unusable answer or a position missing from the database
2. on a sample smaller than `min_games`
3. on an exit from theory, outside the first `min_moves` moves
4. at the cap of `max_plies`, or at the end of the game

With `exhaustive`, only the first and the last apply.

A null move stops the querying too. Whatever stops it, the collection goes on: the table of the explorer ends there, and the engine evaluates the whole game. Only an HTTP 401, a refused token, stops everything.

**Exit from theory.** A move is rare when it is played in less than `min_frequency` percent of the games of the position. A rare move is an exit from theory if it leads to a position missing from the catalog of openings; if it stays within a line that the catalog knows, it is not one. The first exit is always noted.

**The catalog** comes from the five files `a.tsv` to `e.tsv` of the repository [lichess-org/chess-openings](https://github.com/lichess-org/chess-openings), fetched without a token. `install-catalog` replays each line with python-chess and writes the index `catalog.tsv` under a temporary name, then renames it: a collection started during an update reads the old index or the new one, never a mix. A position is identified by its EPD. The catalog also counts the intermediate positions of the named lines. It says "known", never "good". A missing, damaged or truncated index stops the collection.

### The engine

Stockfish is driven over the UCI protocol, through python-chess. It is started twice: before the collection, to read the bounds that it announces for `Threads`, `Hash` and `MultiPV`, so that a value out of bounds is refused at once; then for the analysis, each position up to `depth`. If the move played is not among the best moves, a second search, restricted to that move, gives it an evaluation.

- **The evaluation** is given from White's point of view, in pawns: `+0.35`. A mate reads `#+2`, White mates in two moves, or `#-1`. It is counted after the move played.
- **The loss** is what the move played loses against the first choice of the engine, in centipawns, from the point of view of the side to move. **The category** follows it: inaccuracy from 50, mistake from 100, blunder from 300.
- **A negative loss** is not a fault: the move played, evaluated apart, comes out slightly above the first one, and the two are worth the same.
- **The mates** are not counted in centipawns: a move that misses a mate or concedes one carries the loss "mate" and the category "blunder".
- **W/D/L** gives the chances of win, draw and loss of White according to the model of Stockfish, in whole percentages whose sum is 100: a trend, not a probability between human players.
- **A null move** is not evaluated: its line keeps the best moves of the position.

With several threads, two analyses of the same position do not give exactly the same figures: two collections of the same game may differ by a few centipawns.

### The archive

`analysis-<label>-<YYYYMMDD-HHMMSS>.zip`, the label being `game` for a pasted game or the Lichess identifier. It is written under a temporary name, checked, then renamed: an archive present under its final name is complete. The prompt, `analysis-<label>-<YYYYMMDD-HHMMSS>.prompt.txt`, is written next to it, not inside.

| File | Content |
|---|---|
| `summary.md` | the summary, which the analyst reads first |
| `game.pgn` | the game, in UTF-8, its tags filled in if need be |
| `game-original.pgn` | the text given, when tags were filled in |
| `context.md` | the answers of the player |
| `explorer/NNN-<uci>.json` | one raw answer per ply queried; missing when the explorer was not queried |
| `stockfish/evaluations.json` | the complete evaluations of the engine, whole variations |
| `collection.json` | the exact parameters of the collection, without the token |

**`summary.md`**, section by section:

| Section | Content |
|---|---|
| Analysis instructions | `context.md`, the answers of the player |
| 1. Headers and moves of the game | headers, main line, phase markers (castling, queens, entry into the endgame) |
| 2. Explorer of the ... database, exit from theory | filters, thresholds, table, first exit; or the reason why the explorer was not queried, "disabled in the configuration of the server" or "left alone after an HTTP 429 of Lichess" |
| 3. Stockfish evaluations | one line per ply: move played, evaluation, W/D/L, loss, category, the three best moves |
| 3a. Principal variations of the engine | the variations, cut at `pv_length` plies |
| 3b. Mistakes and blunders by side | with the FEN of each position |
| 4. Positions with an unusable sample | where the database says nothing more, or the ply of a null move |
| 5. Raw data of the archive | the content of the zip, and the encoding of the PGN if it was converted |

Under the table of section 3, a line "Result and final evaluation contradict each other" appears when the side declared the winner is clearly worse after the last move, by at least 300 centipawns: the game was not decided on the board, and the analyst must say so.

`summary.md` and the prompt name some settings in the form of command-line options, `--min-moves` or `--stockfish-moves` for example: each is the setting of the same name, with underscores, in the settings file. The prompt describes that file word for word, and the two must not diverge.

**`collection.json`** carries the settings of the collection under their names, plus these keys:

| Key | Content |
|---|---|
| `source` | `pasted PGN`, or the Lichess address or identifier given |
| `usernames` | the usernames given by the player |
| `prompt_only` | true for the route of the short prompt |
| `no_explorer` | true when the explorer is disabled in the settings |
| `token_present` | true if a token was read. The token itself never appears |
| `catalog_used` | the description of the catalog: date, number of lines and of positions |
| `side` | the side of the player, where it comes from, and the tags filled in |
| `context_collected` | always true here: the answers come with the request |
| `pgn_encoding`, `pgn_remarks` | how the PGN was decoded |
| `prompt_written` | the name of the prompt |

Of each path of the server, the token file, the catalog and the engine, it only carries the last component, and `summary.md` names the engine the same way: the player learns which engine ran, not where the server keeps it.

**`stockfish/evaluations.json`** is a list, one object per ply: `ply`, `move_number`, `side_to_move`, `fen` (the position before the move), `played`, `best` (the best moves, in order), `cp_loss` and `category`. `played` and each element of `best` carry `san`, `uci`, `score`, `value_for_side` (centipawns from the point of view of the side to move, a mate in n moves being worth 100000 - n), `depth`, `pv_san`, `pv_uci` and `wdl` (per thousand). For a null move, `played` carries `not_evaluated`.

### The prompt templates

`ianalyze_web/templates/prompt-template.txt` gives the prompt that goes with the archive, `prompt-only-template.txt` the short prompt that carries the game and the table of the engine itself. A line that starts with `#!` is a directive, never copied: `#! note` for a remark, `#! if NAME`, `#! else` and `#! end` for a part kept or left out, which may be nested. A value is written between double braces, `{{DEPTH}}`. The templates only know the twelve conditions that they test and the values listed beside them, `PROMPT_CONDITIONS` and `PROMPT_VALUES` in `ianalyze_web/template.py`: an unknown name stops the collection before it starts, and a test checks that no condition is known without being used.

**The language of the analysis** is the one answer of the player that the prompt hands to the AI as an instruction: the other answers travel as data, which the prompt tells the AI not to obey. So it is not a free text. The page sends a code of two letters, `parse_answers` looks it up in `LANGUAGES` (`ianalyze_web/answers.py`), and the prompt receives the English name written in that file, never what the request carried: a code that is not on the list refuses the request. The same list is in `www/lib/exchange.php` for the page, and a test compares the two. To add a language, add its line in both. The prompt itself stays in English; for another language it gains a few lines (`OTHER_LANGUAGE`): the form of address, the piece letters, which stay K Q R B N, the tags, which are not translated. In English the prompt is, byte for byte, what it was before the choice existed. The language is written in the prompt alone: the archive of a game is the same in every language.

## 8. Settings

`/etc/ianalyze-web/ianalyze-web.ini`, in INI format, read by the worker and by each collection. A missing file, section or key keeps the default. An unknown section or key, or a value out of bounds, stops the worker: a typo in the name of a setting must not leave its default in force without a word. The worker reads the file when it starts, each collection when it starts: restart the worker after a change, so that both read the same. A file made wrong meanwhile fails every analysis, its reason in the journal.

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m ianalyze_web check-config
```

The command reads the file, then says whether the engine is there and answers within its bounds and, when the explorer is enabled, whether the token and the catalog are readable: one line each, and an exit code of 1 if something is missing. A collection makes the same checks before it starts, but the page only tells the player that the server could not complete the analysis.

[deploy/ianalyze-web.ini](../deploy/ianalyze-web.ini) lists every setting, with its default and its role. The sections:

| Section | Settings |
|---|---|
| `[engine]` | `stockfish`, `depth` (1 to 60), `multipv`, `threads`, `hash`, `pv_length`, `stockfish_moves` |
| `[explorer]` | `enabled`, `database`, `speeds`, `ratings`, `token_file`, `catalog`, `min_games`, `min_frequency`, `exhaustive`, `min_moves`, `max_plies`, `pause` (2 at least), `timeout` |
| `[limits]` | `max_pgn_bytes`, `max_game_plies` |
| `[worker]` | `exchange_dir`, `heartbeat_timeout`, `job_timeout`, `result_ttl`, `explorer_rest`, `stop_grace`, `leave_grace` |

The values of `threads`, `hash` and `multipv` are also checked against the engine, which announces its bounds, before each collection.

**The token** lives in a file that holds nothing else, owned by `ianalyze-web`, in mode 600. It is only sent to the explorer, in the Authorization header, and appears neither in the journal nor in an archive.

**The catalog** of openings is installed, and updated, by:

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m ianalyze_web install-catalog
```

## 9. Hardening

**What the web server serves.** Only `www/`, through an alias: neither the `.git` folder, nor the Python package, nor the tests, nor the settings are under it. `www/lib/` is refused by the server, and locked by the code.

**Headers**, set by the server configuration on everything under `/ianalyze/`: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and the content security policy:

```text
default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self';
connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'
```

The page loads its own scripts, its own style sheet and its own icon, talks to its own entry points, and nothing else: no inline script, no inline style, no frame. With nginx, an error page that the `server` block redirects elsewhere by `error_page` goes out without these headers.

**Two configurations** are provided in `deploy/`, with the same policy:

| File | Tried on |
|---|---|
| `apache2/ianalyze-web.conf` | Apache 2.4.58 with php-fpm 8.3, then in service on Apache 2.4 of Debian 13 with php-fpm 8.4 |
| `nginx/ianalyze-web.conf` | nginx 1.24.0 with php-fpm 8.3 |

Both were tried the same way: what is served and what is refused, header by header, then the page driven in a browser from the deposit to the result, through the server, php-fpm and a worker under its own user.

The size of a request is bounded by PHP, `post_max_size` first, then `submit.php`. `LimitRequestBody` was tried in the Apache configuration and left out: in front of php-fpm, Apache 2.4.58 did not apply it.

**The worker** runs under a system user without a home and without a shell. Its unit, `deploy/systemd/ianalyze-web.service`:

- only writes in its runtime directory: `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`
- gains nothing: `NoNewPrivileges`, an empty `CapabilityBoundingSet`, `SystemCallFilter=@system-service`
- only reaches the network: `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`
- takes its engine with it when it stops: `KillMode=control-group`
- does not start again for ever on a wrong settings file: five tries in a minute, `StartLimitBurst` and `StartLimitIntervalSec`, then the unit stays failed. Once the settings are right, `systemctl reset-failed ianalyze-web` forgets the count and `systemctl start ianalyze-web` starts it again

`RestrictSUIDSGID` is left out on purpose: the worker sets the setgid bit on `incoming/`.

**What an abuser can do.** The form is public, and an analysis costs processor time and requests to Lichess under the token of the server. One visitor can keep the single slot busy by sending games one after the other. The bounds are `max_game_plies`, `job_timeout`, the single slot, the pause between two games fetched from Lichess, and the stop at the first HTTP 429. Nothing is kept about the visitors that would allow more: the address of a request stays in the request while it is served, in memory (`/run`), then in the memory of the worker as long as its result waits, to erase the previous result of the same address.

**The address of the visitor** is the one that PHP sees. It is not part of the identifier, which is random: it only serves to keep one waiting result per visitor, a new deposit erasing the result that the same address had not fetched yet. Behind a reverse proxy or a CDN, every visitor has the address of the proxy, and the deposit of one erases the waiting result of another. The page takes its result within a second, so the harm is small, but the remedy costs two lines: the web server takes the address from the header that the proxy sets, with `mod_remoteip` under Apache (`RemoteIPHeader X-Forwarded-For` and `RemoteIPInternalProxy` followed by the address of the proxy) or with `set_real_ip_from` and `real_ip_header` under nginx. Tried with nginx 1.24.0 as the proxy, in front of Apache 2.4.58 then of nginx: without these lines the result of the first visitor is erased by the deposit of the second, with them it is kept. Only name there a proxy that you run or trust: a header accepted from anyone lets a visitor choose the address under which it is counted. An identifier appears in the access log of the web server, in the address of `status.php` and `download.php`, for as long as the server keeps such a log: it names no game, and opens nothing once the analysis is erased.

## 10. Tests

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m unittest
```

The suite needs python-chess, hence the virtual environment. It uses neither the network, nor a token, nor Stockfish: a fake UCI engine and a fake explorer stand in.

| File | What it covers | Needs |
|---|---|---|
| `test_pgn.py`, `test_answers.py`, `test_config.py`, `test_template.py` | the game, the answers, the settings, the templates | |
| `test_collect.py` | a whole collection, its refusals and its failures | |
| `test_sigterm.py` | the stop on SIGTERM, during the engine and during a pause | |
| `test_worker.py` | the slot, the timers, the erasing, the lock | |
| `test_front.py` | the entry points and the page, in front of a real worker | `php` on the command line |
| `test_browser.py` | the page driven in Chromium, also under the content security policy | `php`, node and Playwright |
| `test_deploy.py` | the files of `deploy/` and the documents against the code | |

The tests that need a tool are skipped without it. The whole suite passes on Ubuntu 24.04 with Python 3.13, PHP 8.3 and Chromium, and on Debian 13 with Python 3.13 and PHP 8.4, where the browser tests are skipped. The content security policy has a single source: the browser tests read it in the Apache configuration, and another test checks that the nginx one carries the same.

**The browser tests** are those of `test_browser.py`: they drive the page in Chromium, through [Playwright](https://playwright.dev/docs/intro), in front of `php -S` and a real worker with the fake engine. They belong on a development machine, not on the server. Node.js comes from Debian:

```bash
apt install nodejs npm
```

Playwright goes in the directory that holds the clone, not in the clone: node looks for its modules in the parent directories, and nothing is added to the repository. From that directory, as root, since the second command has apt install the libraries that Chromium needs:

```bash
npm install playwright@1.63.0
```

```bash
npx playwright install --with-deps chromium
```

Then the tests, from the clone, whose virtual environment is assumed in `venv/`:

```bash
cd ianalyze-web && venv/bin/python -m unittest tests.test_browser
```

With `IANALYZE_WEB_SCREENSHOTS`, they leave a screenshot of each view in the directory named: those of `docs/images/` come from there.

```bash
IANALYZE_WEB_SCREENSHOTS=/tmp/shots venv/bin/python -m unittest tests.test_browser
```

Playwright lists Debian 13 on x86-64 and arm64 among its systems, and its site asks for Node.js 22 or later, where Debian 13 ships 20.19; the package of version 1.63.0 still declares Node.js 20 or later. With that Node.js 20.19.2 and Playwright 1.63.0, they pass on Ubuntu 24.04, x86-64; a later Playwright may refuse it, hence the version in the command. These steps were not run on Debian 13 itself.

## 11. Taking over the project

**Conventions**

- Everything is in English: identifiers, comments, messages, commit messages.
- No em dash, no guillemets, no emoji in the scripts. The heart in the footer of the page is the mark of the author, and the detective of its icon is written as numeric references.
- The README, this document and `deploy/INSTALL.md` have a French version, `.fr.md`, on the same plan, kept up to date in the same change. The CHANGELOG is in English only.
- Python is formatted by `ruff format`, 79 columns. `pyproject.toml` only holds the settings of that tool (line length, Python 3.13 as target, one rule ignored): it builds nothing, the package is used from the repository, and the server does not need it.
- Every change of behavior comes with a test.
- No code is removed to "optimize": a removal that is needed is said in the commit.

**Checks before a commit**

On the Python: `python3 -m compileall`, `ruff format --check`, `ruff check`, `flake8 --extend-ignore=E203,W503`, `mypy`, `bandit`, `codespell`, `vulture`. `mypy` must see python-chess: `mypy --python-executable <venv>/bin/python ianalyze_web tests`.\
On the PHP: `php -l` and `phpcs --standard=PSR12`.\
On `www/app.js`: `node --check`, and eslint with the rules `no-undef`, `no-unused-vars` and `eqeqeq`, its globals being those of a browser; no configuration file is kept in the repository.\
Then the suite.

Some remarks are known and accepted:

- `bandit`: B310 twice, the downloads of the catalog and of a Lichess game, from fixed https addresses; B110 once, the last-resort stop of the engine; B404 and B603, the worker starts the collection through `subprocess`, with a fixed command and without a shell
- `vulture`: `redirect_request`, a method of urllib redefined, and three fields of `Answers` read by `getattr`
- `phpcs`: PSR1.Files.SideEffects on the entry points, which define `IAW_ENTRY` and then act
- `codespell`: "inexistant", a file name quoted as an example, and "nd", the suffix of "2nd"

**Changing chess.js**: the file in `www/assets/`, the import in `www/chess-module.js`, and the checksum pinned in `tests/test_front.py`.

**Branches and versions**

- Work goes on the branch `dev`; `main` only receives the published versions.
- The versions follow [Semantic Versioning](https://semver.org/), the CHANGELOG [Keep a Changelog](https://keepachangelog.com/en/1.1.0/): between two merges, everything goes under Unreleased.
- The version lives in `ianalyze_web/__init__.py`, from which the User-Agent sent to Lichess derives.

## 12. What a version guarantees

From 1.0.0 on, the numbers mean what [Semantic Versioning](https://semver.org/) says: a change that breaks what is listed here takes a new major version, an addition that breaks nothing a minor one, a fix a patch.

What an installation and its users may rely on:

| What | Where it is described |
|---|---|
| the address of the page, `/ianalyze/`, under both server configurations | [deploy/INSTALL.md](../deploy/INSTALL.md) |
| the layout of an installation: the directories, the name of the service, of its user and of its group | [deploy/INSTALL.md](../deploy/INSTALL.md) |
| the settings file: its sections, the names of its settings and what each one means | section 8, [deploy/ianalyze-web.ini](../deploy/ianalyze-web.ini) |
| the commands `worker`, `check-config` and `install-catalog`, and the options of `deploy/uninstall.sh` | sections 6 and 8, [deploy/INSTALL.md](../deploy/INSTALL.md) |
| the archive: the names of its files, the keys of `collection.json` and of `stockfish/evaluations.json`, the sections of `summary.md` | section 7 |
| the two routes, an archive with its prompt or a short prompt alone, and the questions of the form | the README |

A minor version may add a setting with a default that changes nothing, a file or a key to the archive, a question to the form. It may also change the default of a setting, and says so in the CHANGELOG.

What is internal, and may change in any version: the exchange directory and its marks, the entry points of the web front and what they answer, which only the page of the same version talks to, the command `collect`, the Python modules, the wording of the prompts, of the page and of the messages, and the tests.

An update that needs more than `git pull` and a restart, a configuration or a unit to copy again, is said in the CHANGELOG under the version that asks for it.
