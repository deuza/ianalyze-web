from __future__ import annotations

import http.client
import json
import os
import pathlib
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import chess
import chess.engine
import chess.pgn

from . import USER_AGENT
from .catalog import Catalog
from .progress import log, step
from .text import decode_bytes, is_regular_file, redact, write_text

#: Set at the first HTTP 429 of the process. A collection that then fails
#: or is stopped has no result to carry the news: the command line reads
#: this flag to tell the worker all the same.
RATE_LIMIT_SEEN = threading.Event()

#: Explorer host. The old name explorer.lichess.ovh no longer answers.
EXPLORER_URL = "https://explorer.lichess.org/masters"

#: Database of all Lichess players, rated games only. Same host and same
#: token requirement as the masters database. This is the database shown
#: on the page https://lichess.org/opening.
EXPLORER_LICHESS_URL = "https://explorer.lichess.org/lichess"

#: Databases that --database can query: endpoint, and label repeated in the
#: summary and the prompt, where it reads "the masters database".
EXPLORER_DATABASES = {
    "masters": {"url": EXPLORER_URL, "label": "masters"},
    "lichess": {"url": EXPLORER_LICHESS_URL, "label": "Lichess (all players)"},
}

#: Speeds accepted by the /lichess endpoint, Speed schema of the API.
LICHESS_SPEEDS = (
    "ultraBullet",
    "bullet",
    "blitz",
    "rapid",
    "classical",
    "correspondence",
)

#: Rating bands accepted by the /lichess endpoint. Each one runs from its
#: value up to the next: 0 covers 0 to 999 (band shown as "400" on the
#: site), 2500 covers everything above. The server files each game under
#: the average rating of its two players.
LICHESS_RATINGS = (
    "0",
    "1000",
    "1200",
    "1400",
    "1600",
    "1800",
    "2000",
    "2200",
    "2500",
)

#: Default filters of the Lichess database, taken from the default
#: configuration of https://lichess.org/opening (OpeningConfig.default
#: and OpeningQuery.firstMonth in the lila source): all speeds except
#: UltraBullet, all bands except the lowest, and only the games played
#: since January 2017. You thus get the same percentages as on that page.
DEFAULT_SPEEDS = "bullet,blitz,rapid,classical,correspondence"
DEFAULT_RATINGS = "1000,1200,1400,1600,1800,2000,2200,2500"
LICHESS_SINCE = "2017-01"

#: Largest game count held as plausible in an answer of the explorer.
#: The Lichess database counts a few billion games.
MAX_COUNT = 10**15


def to_int(value) -> int:
    """
    Cautiously converts a value from an external JSON into an integer.

    A missing, null or unexpectedly typed value counts as zero: a missing
    figure is better than a stop over a detail of the schema. The same
    goes for an infinite number: json.loads reads "1e999" as infinity,
    which int() rejects with an OverflowError.
    """
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    # A game count is positive, and no database holds more than a few
    # billion games. Outside these bounds the value is held as missing:
    # negative, it would give a frequency of -5 %; huge, it would make the
    # division that follows fail.
    return number if 0 <= number <= MAX_COUNT else 0


def read_token(path: str) -> str:
    """
    Reads the personal token from a file that holds only the token.

    The file is not a shell script, it holds no variable assignment: it is
    read directly, not sourced. Its permissions are checked on the way.
    """
    p = pathlib.Path(os.path.expanduser(path))
    if not is_regular_file(p):
        raise SystemExit("Token missing: %s not found." % p)

    try:
        mode = p.stat().st_mode
        raw = p.read_bytes()
    except (OSError, UnicodeDecodeError) as err:
        raise SystemExit("Cannot read the token in %s: %s" % (p, err)) from err

    # Same decoding as for the PGN: a file saved by a Windows editor, with a
    # byte order mark or in UTF-16, stays readable. The remarks never quote
    # the content of the file.
    content, _encoding, remarks = decode_bytes(raw)
    for remark in remarks:
        log("Warning, token (%s): %s." % (p, remark))

    if mode & 0o077:
        log("Warning: %s is readable by others (mode %o)." % (p, mode & 0o777))

    token = content.strip()
    # An assignment, LICHESS_TOKEN=lip_..., or quotes around the token fit in
    # a single word: without this check, they got through, and Lichess
    # answered 401 without anything pointing to the file.
    if (
        not token
        or any(c.isspace() for c in token)
        or any(c in token for c in "=\"'")
    ):
        raise SystemExit(
            "The file %s must contain the token alone, without "
            "spaces or variable assignment." % p
        )
    # The token goes into an HTTP header: outside printable ASCII, it would
    # be rejected by http.client with an encoding error that nothing links
    # to the file. The message does not reproduce the token.
    if not token.isascii() or not token.isprintable():
        raise SystemExit(
            "The token read in %s contains characters outside "
            "printable ASCII: copy it again from Lichess, with "
            "nothing else in the file." % p
        )
    return token


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """
    Refuses any HTTP redirect.

    The default opener of urllib follows redirects by copying the request
    headers, Authorization included, to the new address, even on another
    host. The token must only go to the explorer: a 301, 302, 303, 307 or
    308 answer is therefore returned as it is, like an HTTP error, and
    nothing is sent elsewhere.
    """

    def redirect_request(self, *_arguments, **_options):
        return None


class Explorer:
    """
    Minimal client of the Lichess explorer, masters or Lichess database.

    Both endpoints require a personal token, without which they return an
    nginx 401 in HTML format. The token is only sent in the Authorization
    header, never in the URL, so that it appears neither in the logs of
    the server nor in a process table.

    `url` names the endpoint queried, the masters database by default so
    that the existing calls keep their behavior. `filters` contains the
    parameters specific to the Lichess database (variant, speeds, rating
    bands, start date); it stays empty for the masters database, which
    does not know them.
    """

    def __init__(
        self,
        token: str,
        pause: float,
        timeout: int,
        url: str = EXPLORER_URL,
        filters: dict[str, str] | None = None,
    ):
        self.token = token
        self.pause = pause
        self.timeout = timeout
        self.url = url
        # Defensive copy: a dictionary modified later by the caller
        # must not change the requests during the collection.
        self.filters = dict(filters or {})
        self._first = True
        #: True once the server has answered 429.
        self.rate_limited = False
        # Opener specific to the explorer, which follows no redirect:
        # see NoRedirect.
        self._opener = urllib.request.build_opener(NoRedirect)

    def query(self, uci_moves: list[str]) -> tuple[int, dict]:
        """
        Queries the position reached after the given moves.

        Returns the pair (HTTP code, decoded dictionary). Any unusable answer,
        code other than 200, non-JSON body or transport error, comes back with
        a dictionary carrying the key "_error", the code being 0 when no HTTP
        code could be obtained.
        """
        # Courtesy pause. The endpoint is strict about the rate, but there
        # is no point in waiting before the very first request.
        if not self._first:
            time.sleep(self.pause)
        self._first = False

        # All the moves of the database, and not the first ten: a move
        # played beyond the tenth rank otherwise passed for absent (0
        # games, rank "outside the database") while it was only rarer.
        # The server truncates at this value without a cap of its own,
        # and 256 amply covers all the legal moves of a position.
        parameters = {"topGames": "0", "moves": "256"}

        # Filters of the Lichess database. For the masters database the
        # dictionary is empty: the request stays exactly as before the option.
        parameters.update(self.filters)
        if uci_moves:
            parameters["play"] = ",".join(uci_moves)
        url = self.url + "?" + urllib.parse.urlencode(parameters)

        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
                "Authorization": "Bearer %s" % self.token,
            },
        )

        try:
            with self._opener.open(request, timeout=self.timeout) as r:
                body = r.read().decode("utf-8-sig", errors="replace")
                # The answer is copied as it is into the archive:
                # if a server one day sent back the header received, the
                # token would not get in.
                data = json.loads(redact(body, self.token))
                if not isinstance(data, dict):
                    return 0, {
                        "_error": "unexpected JSON answer, an "
                        "object was expected"
                    }
                return r.status, data
        except urllib.error.HTTPError as err:
            if 300 <= err.code < 400:
                return err.code, {
                    "_error": "redirect refused: the "
                    "token is only sent to the address "
                    "of the explorer"
                }
            # The body of the error is only read for the message: if it
            # is cut or too slow, the HTTP error stays what it
            # is, and only the query stops.
            try:
                body = err.read().decode("utf-8-sig", errors="replace")
            except (OSError, http.client.HTTPException):
                body = ""
            if err.code == 429:
                # The server asks to slow down: the querying stops at
                # this first refusal, without a second try. The caller
                # reads this flag to leave the explorer alone for a
                # while.
                self.rate_limited = True
                RATE_LIMIT_SEEN.set()
                log("429 received, the explorer is left alone.")
            return err.code, {"_error": redact(body, self.token)[:500]}
        except (OSError, http.client.HTTPException) as err:
            return 0, {
                "_error": redact(str(getattr(err, "reason", err)), self.token)
            }
        except ValueError as err:
            return 0, {"_error": "answer not in JSON: %s" % err}
        except RecursionError:
            # A JSON nested thousands of levels deep.
            return 0, {"_error": "answer not in JSON: nesting too deep"}


def total_games(block: dict | None) -> int:
    """Number of games of a position or of a move, draws included."""
    if not isinstance(block, dict):
        return 0
    return (
        to_int(block.get("white"))
        + to_int(block.get("draws"))
        + to_int(block.get("black"))
    )


def white_score(block: dict | None) -> float | None:
    """
    White's score on a move, as a percentage, a draw counting as half.
    """
    n = total_games(block)
    # A missing block counts no game: the second test only tells it to
    # the type checker.
    if n == 0 or block is None:
        return None
    return (
        100.0
        * (to_int(block.get("white")) + 0.5 * to_int(block.get("draws")))
        / n
    )


def collect_explorer(
    game: chess.pgn.Game,
    folder: pathlib.Path,
    explorer: Explorer,
    min_games: int,
    min_frequency: float,
    max_plies: int,
    exhaustive: bool,
    catalog: Catalog | None = None,
    min_plies: int = 0,
) -> dict:
    """
    Walks through the game and queries the explorer position by position.

    For ply number i, it is the position BEFORE this move that is queried:
    it is the only way to get the rank and the frequency of the move
    actually played among the moves known to the database.

    Three stop criteria, in this order of testing:

      - an unusable answer, an answer without a list of moves included,
        or an empty sample, which means that the position is unknown to
        the database;
      - a position sample below `min_games`;
      - leaving theory: a played move whose frequency falls below
        `min_frequency` and that leads to a position missing from the
        `catalog`. A rare move that stays within a listed line does not
        leave theory.

    The third criterion is suspended during the first `min_plies`
    plies: the table thus covers the start of the game even after an
    early exit from theory, the first criterion and the game threshold
    staying active. Beyond that, the stop resumes at the first move that
    leaves. The first exit is recorded in every case, window included.

    Without a catalog and without a window, the behavior is the original
    one: any rare move leaves theory and stops the collection.

    With `exhaustive`, only the first criterion and the ply cap
    apply: the querying goes as deep as the database answers.

    A null move, "--" in the PGN, stops the collection before any query
    for this ply, whatever the mode: it is not a chess move, the database
    can neither count it nor follow the game beyond it. It is not held as
    leaving theory.

    A token refused, HTTP 401, stops the whole run with SystemExit: no
    other answer can come, and the engine would run for nothing.
    """
    raw = folder / "explorer"
    raw.mkdir(parents=True, exist_ok=True)

    board = game.board()
    moves = list(game.mainline_moves())
    played_ucis: list[str] = []
    lines: list[dict] = []
    unusable: list[dict] = []
    first_exit: dict | None = None
    stop: str | None = None

    for index, move in enumerate(moves):
        if index >= max_plies:
            stop = "cap of %d plies reached (option --max-plies)" % max_plies
            break

        num = board.fullmove_number
        side_to_move = "White" if board.turn == chess.WHITE else "Black"
        played_san = board.san(move)
        played_uci = move.uci()

        # Null move: the turn passes without a piece moving. The database
        # does not know it, so it came out with 0 games, at rank "hors
        # base", and passed for the first exit from theory. Worse, the
        # next ply sent the explorer a move list containing "0000",
        # which it rejects with an HTTP 400 ("illegal uci"): the stop
        # was then blamed on a network error. We stop here, without
        # asking anything, giving the real reason.
        if not move:
            stop = (
                "null move at ply %d: it is not a chess move, the "
                "explorer cannot follow the game beyond it" % (index + 1)
            )
            log("Explorer: %s." % stop)
            unusable.append(
                {
                    "ply": index + 1,
                    "move_number": num,
                    "side_to_move": side_to_move,
                    "san": played_san,
                    "reason": "null move, not queried",
                }
            )
            break

        # The explorer writes castling the Chess960 way, "king takes rook":
        # e1h1 for White's short castling, where python-chess writes e1g1.
        # Both forms are accepted to find the played move in the answer,
        # otherwise a castling move passed for absent from the database (0
        # games, rank "outside the database") and triggered a false exit
        # from theory.
        # For any other move, they are identical. The move list sent to
        # the explorer, for its part, does not change.
        allowed_uci = (played_uci, board.uci(move, chess960=True))

        log("Explorer: ply %d (%s)" % (index + 1, played_san))
        step("explorer", index + 1, min(len(moves), max_plies))
        code, data = explorer.query(played_ucis)

        # Systematic saving of the raw data, even on error: this will save
        # you from running the whole collection again to understand a failure.
        file = raw / ("%03d-%s.json" % (index + 1, played_uci))
        write_text(file, json.dumps(data, ensure_ascii=False, indent=1))

        # A refused token: the explorer will answer nothing more, and
        # Stockfish then ran for minutes for a collection without its
        # opening statistics. Everything stops here, before the engine;
        # the answer stays in explorer/, the working folder with it.
        if code == 401:
            raise SystemExit(
                "Explorer: the token is refused (HTTP 401), it is wrong, "
                "expired or revoked. Replace it in its file (setting "
                "token_file), or disable the explorer."
            )

        # An answer whose "moves" key is missing or is not a list cannot
        # tell whether the played move is known: it is unusable. It came
        # out with 0 games for the played move, and passed for an exit
        # from theory at 0.0 %.
        if code == 200 and not isinstance(data.get("moves"), list):
            code, data = (
                0,
                {"_error": 'the "moves" key is missing or is not a list'},
            )

        if code != 200:
            if code == 0:
                reason = "unusable answer: %s" % data.get("_error")
            else:
                reason = "HTTP %s" % code
            stop = "%s at ply %d" % (reason, index + 1)
            log("Explorer: %s, the collection stops." % stop)
            unusable.append(
                {
                    "ply": index + 1,
                    "move_number": num,
                    "side_to_move": side_to_move,
                    "san": played_san,
                    "reason": reason,
                }
            )
            break

        total = total_games(data)

        # Position unknown to the database: the explorer answers 200 with an
        # empty sample, there is nothing more to get from it.
        if total == 0:
            stop = (
                "position unknown to the database at ply %d, "
                "empty sample" % (index + 1)
            )
            log("Explorer: %s." % stop)
            unusable.append(
                {
                    "ply": index + 1,
                    "move_number": num,
                    "side_to_move": side_to_move,
                    "san": played_san,
                    "reason": "position missing from the database",
                }
            )
            break

        if not exhaustive and total < min_games:
            unusable.append(
                {
                    "ply": index + 1,
                    "move_number": num,
                    "side_to_move": side_to_move,
                    "san": played_san,
                    "reason": "%d games, threshold %d" % (total, min_games),
                }
            )
            stop = (
                "insufficient sample at ply %d: %d games for a "
                "threshold of %d" % (index + 1, total, min_games)
            )
            log("Explorer: %s." % stop)
            break

        # Search for the played move among the moves known to the database.
        # Entries of an unexpected type are ignored rather than fatal.
        # A "moves" key that would not be a list is refused above as an
        # unusable answer; the test below stays as a safety net: an
        # integer cannot be iterated, and the loop then raised TypeError.
        database_moves = data.get("moves")
        if not isinstance(database_moves, list):
            database_moves = []
        entries = [e for e in database_moves if isinstance(e, dict)]
        rank = None
        played_block = None
        for position, entry in enumerate(entries, start=1):
            if entry.get("uci") in allowed_uci:
                rank, played_block = position, entry
                break

        n_played = total_games(played_block)
        frequency = 100.0 * n_played / total

        top = entries[0] if entries else None
        n_top = total_games(top)

        line = {
            "ply": index + 1,
            "move_number": num,
            "side_to_move": side_to_move,
            "position_games": total,
            "san": played_san,
            "uci": played_uci,
            "rank": rank,
            "move_games": n_played,
            "frequency": frequency,
            "white_score": white_score(played_block),
            "top_san": str(top.get("san", "?")) if top else None,
            "top_games": n_top,
            "top_frequency": 100.0 * n_top / total,
            "top_white_score": white_score(top),
        }
        lines.append(line)

        board.push(move)
        played_ucis.append(played_uci)

        # Position reached after the move: does it belong to a line of the
        # catalog, and does it carry a name? Both keys always exist, so
        # that the summary does not have to test for their presence.
        line["known"] = catalog is not None and catalog.known(board)
        line["opening"] = catalog.name(board) if catalog is not None else None

        # Leaving theory: a rare move that leaves the catalog. The move
        # responsible does appear in the table, it is the querying that
        # stops after it, and never within the starting window.
        if (
            min_frequency > 0
            and frequency < min_frequency
            and not line["known"]
        ):
            if first_exit is None:
                first_exit = dict(line)
            if not exhaustive and index + 1 > min_plies:
                stop = (
                    "exit from theory at ply %d: %s played at "
                    "%.1f %%, threshold %.1f %%%s"
                    % (
                        index + 1,
                        played_san,
                        frequency,
                        min_frequency,
                        ", outside the catalog" if catalog is not None else "",
                    )
                )
                log("Explorer: %s." % stop)
                break

    if stop is None:
        stop = "end of the game"

    return {
        "lines": lines,
        "unusable": unusable,
        "first_exit": first_exit,
        "stop": stop,
        "min_games": min_games,
        "min_frequency": min_frequency,
        "exhaustive": exhaustive,
        "min_plies": min_plies,
        "catalog": dict(catalog.meta) if catalog is not None else None,
    }
