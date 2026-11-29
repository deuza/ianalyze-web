from __future__ import annotations

import http.client
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

from . import USER_AGENT
from .progress import log
from .text import decode_bytes

#: Public PGN export, requires no authentication.
EXPORT_URL = "https://lichess.org/game/export/{id}"

#: Set at the first HTTP 429 of the process, from the export of a game
#: as from the explorer: Lichess asks this server to slow down. The
#: command line reads this flag to tell the worker, however the
#: collection ends.
RATE_LIMIT_SEEN = threading.Event()

#: Identifier as it is typed: 8 characters for the game, 12 for the view
#: of one player. Requiring the exact length avoids taking a missing file
#: name, "inexistant.pgn" for example, for the identifier "inexista", and
#: sending it to Lichess.
RE_ID_SOURCE = re.compile(r"[A-Za-z0-9]{8}(?:[A-Za-z0-9]{4})?")

#: Hosts from which a game URL is accepted.
LICHESS_HOSTS = ("lichess.org", "www.lichess.org")

#: Sections of the site whose name has eight letters: they look like a
#: game identifier without being one. https://lichess.org/analysis was
#: taken for the game "analysis" and requested from Lichess. The last
#: four come from the routes of the site (conf/routes of the lila
#: repository, read in November 2026), which list no other first segment
#: of eight or twelve letters.
LICHESS_SECTIONS = (
    "analysis",
    "training",
    "practice",
    "streamer",
    "features",
    "insights",
    "learning",
    "username",
    "patron",
    "calendar",
    "storm",
    "racer",
    "coach",
    "broadcast",
    "tournament",
    "simul",
    "swiss",
    "team",
    "forum",
    "player",
    "games",
    "editor",
    "variant",
    "paste",
    "contact",
    "mobile",
    "about",
    "account",
    "timeline",
    "bookmark",
    "password",
    "markdown",
)

#: Path prefixes accepted before the identifier, besides the direct form
#: /<identifier>: the embedded game and the PGN export.
GAME_PREFIXES = (
    ("embed", "game"),
    ("embed",),
    ("game", "export"),
    # The form that Lichess writes in the Site tag of its games:
    # https://lichess.org/game/<identifier>. It comes after
    # ("game", "export"), which it would otherwise hide.
    ("game",),
)

#: Last part of the address of a game seen from one side.
SIDES_IN_ADDRESS = {"white": "White", "black": "Black"}


def extract_id(source: str) -> str | None:
    """
    Extracts the game identifier from a URL or from a raw string.

    Accepts https://lichess.org/<identifier>, the same address followed by
    /black, the identifier alone, as well as the twelve-character move
    identifiers, of which only the first eight are kept. The identifier,
    alone or in the URL, must be exactly 8 or 12 alphanumeric characters.

    A URL must point to lichess.org and carry the identifier at the start
    of the path, or after /embed/game/, /embed/, /game/export/ or /game/.
    Any other
    host, any other page of the site (study, analysis, puzzles) and the
    sections of LICHESS_SECTIONS give None: nothing is then requested
    from Lichess.
    """
    source = source.strip()
    if source.lower().startswith(("http://", "https://")):
        try:
            url = urllib.parse.urlparse(source)
            host = (url.hostname or "").lower()
        except ValueError:
            # Misplaced brackets, for example: urlparse sees an invalid IPv6
            # address in them. This is not a Lichess game.
            return None
        if host not in LICHESS_HOSTS:
            return None
        chunks = [m for m in url.path.split("/") if m]
        for prefix in GAME_PREFIXES:
            if tuple(chunks[: len(prefix)]) == prefix:
                chunks = chunks[len(prefix) :]
                break
        # Only the first segment counts: the old loop kept the first
        # eight-character segment wherever it was, the identifier of a study
        # for example.
        if (
            chunks
            and RE_ID_SOURCE.fullmatch(chunks[0])
            and chunks[0].lower() not in LICHESS_SECTIONS
        ):
            return chunks[0][:8]
        return None
    if (
        RE_ID_SOURCE.fullmatch(source)
        and source.lower() not in LICHESS_SECTIONS
    ):
        return source[:8]
    return None


def side_in_address(source: str) -> str | None:
    """
    Side that the address of a game names, "White" or "Black", or None.

    Lichess ends the address of a game with /white or /black when it is
    seen from one side: https://lichess.org/<identifier>/black. A player
    who copies the address of their own game thus says which side they
    had. Only an address that extract_id accepts is read.
    """
    if extract_id(source) is None:
        return None
    try:
        path = urllib.parse.urlparse(source.strip()).path
    except ValueError:
        return None
    chunks = [m for m in path.split("/") if m]
    return SIDES_IN_ADDRESS.get(chunks[-1].lower()) if chunks else None


def download_pgn(identifier: str, timeout: int) -> str:
    """Downloads the raw PGN. This endpoint answers 200 without a token."""
    url = EXPORT_URL.format(id=identifier)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/x-chess-pgn",
        },
    )
    log("Downloading the PGN: %s" % url)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            # Same decoding as for a local file: Lichess answers in UTF-8, but
            # nothing must depend on this assumption.
            text, _encoding, remarks = decode_bytes(answer.read())
            for remark in remarks:
                log("Warning, downloaded PGN: %s." % remark)
            return text
    except urllib.error.HTTPError as err:
        if err.code == 429:
            # The same rule as for the explorer: no second try, and the
            # worker is told, so that it leaves Lichess alone for a while.
            RATE_LIMIT_SEEN.set()
            raise SystemExit(
                "Lichess asks this server to slow down (HTTP 429): the "
                "game cannot be fetched for now. Paste its PGN instead."
            ) from err
        raise SystemExit(
            "PGN export: HTTP %d for the game %s." % (err.code, identifier)
        ) from err
    except (OSError, http.client.HTTPException) as err:
        # URLError is a subclass of OSError: this block covers a failed DNS
        # resolution as well as a timeout or a dropped connection.
        raise SystemExit(
            "PGN export unreachable: %s" % getattr(err, "reason", err)
        ) from err
