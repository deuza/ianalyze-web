from __future__ import annotations

import csv
import datetime
import http.client
import io
import os
import pathlib
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request

import chess
import chess.engine
import chess.pgn

from . import USER_AGENT
from .progress import log
from .text import is_regular_file

#: Catalog of the named openings of Lichess, in the public domain (CC0).
#: These are the five files that the explorer server also loads to name
#: the positions.
CATALOG_SOURCE = (
    "https://raw.githubusercontent.com/lichess-org/"
    "chess-openings/master/{part}.tsv"
)
CATALOG_PARTS = ("a", "b", "c", "d", "e")
CATALOG_INDEX = "catalog.tsv"

#: Version of the index format, checked on loading.
CATALOG_FORMAT = "2"

#: Move number in a catalog line, "1." or "12." for example.
RE_MOVE_NUMBER = re.compile(r"\d+\.+")


class Catalog:
    """
    Index of the positions of the catalog, loaded from the local file.

    The positions are identified by their EPD, en passant capture included
    only if it is playable, which matches the hashing of the server
    (EnPassantMode::Legal). An intermediate position has an empty name.
    """

    def __init__(
        self, positions: dict[str, tuple[str, str]], meta: dict[str, str]
    ):
        self.positions = positions
        self.meta = meta

    def known(self, board: chess.Board) -> bool:
        """Tells whether the position belongs to a line of the catalog."""
        return board.epd() in self.positions

    def name(self, board: chess.Board) -> str | None:
        """Returns "ECO name" if the position is named, otherwise None."""
        eco, name = self.positions.get(board.epd(), ("", ""))
        return "%s %s" % (eco, name) if name else None


def catalog_path(directory: str) -> pathlib.Path:
    """Path of the index in the catalog directory."""
    return pathlib.Path(os.path.expanduser(directory)) / CATALOG_INDEX


def catalog_command(directory: str) -> str:
    """Installation command to suggest in the error messages."""
    return (
        "python3 -m ianalyze_web install-catalog (catalog "
        "directory: %s)" % directory
    )


def install_catalog(directory: str, timeout: int) -> None:
    """
    Downloads the catalog, validates it, then writes the local index.

    Each line is replayed with python-chess: an unreadable or illegal move
    stops the installation, and the index already in place is not
    touched. Like the server, we reject a position named twice.

    The index is written to a temporary file in the same directory, synced
    to disk, then renamed: the replacement is atomic, a collection started
    during an update reads the old index or the new one, never a mix of
    the two. Running the option again updates the catalog.
    """
    positions: dict[str, tuple[str, str]] = {}
    line_count = 0
    for chunk in CATALOG_PARTS:
        url = CATALOG_SOURCE.format(part=chunk)
        log("Downloading the catalog: %s" % url)
        request = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT}
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as answer:
                # utf-8-sig: a byte order mark at the start of the
                # file is ignored instead of corrupting the header.
                text = answer.read().decode("utf-8-sig", errors="strict")
        except urllib.error.HTTPError as err:
            raise SystemExit(
                "Catalog: HTTP %d for %s." % (err.code, url)
            ) from err
        except (OSError, http.client.HTTPException) as err:
            # URLError is a subclass of OSError, as for the PGN export.
            raise SystemExit(
                "Catalog unreachable: %s" % getattr(err, "reason", err)
            ) from err
        except UnicodeDecodeError as err:
            raise SystemExit("Catalog: %s is not in UTF-8." % url) from err

        reader = csv.DictReader(io.StringIO(text), delimiter="\t")
        if reader.fieldnames != ["eco", "name", "pgn"]:
            raise SystemExit(
                "Catalog: unexpected header in %s: %s"
                % (url, reader.fieldnames)
            )

        file_lines = 0
        # Line 1 is the header, the numbering follows that of the file.
        for num, line in enumerate(reader, start=2):
            eco = (line.get("eco") or "").strip()
            name = (line.get("name") or "").strip()
            moves = [
                j
                for j in (line.get("pgn") or "").split()
                if not RE_MOVE_NUMBER.fullmatch(j)
            ]
            if not eco or not name or not moves:
                raise SystemExit(
                    "Catalog: line %d of %s is incomplete." % (num, url)
                )

            board = chess.Board()
            for san in moves:
                try:
                    board.push_san(san)
                except ValueError as err:
                    raise SystemExit(
                        "Catalog: move %s unreadable or illegal, "
                        "line %d of %s: %s" % (san, num, url, err)
                    ) from err
                # Intermediate position: known, without a name, unless another
                # line has already named it.
                positions.setdefault(board.epd(), ("", ""))

            epd = board.epd()
            if positions[epd][1]:
                raise SystemExit(
                    "Catalog: position named twice, %s and %s "
                    "(line %d of %s)." % (positions[epd][1], name, num, url)
                )
            positions[epd] = (eco, name)
            file_lines += 1

        if file_lines == 0:
            raise SystemExit("Catalog: %s contains no line." % url)
        line_count += file_lines

    named = sum(1 for _, name in positions.values() if name)
    date = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    header = "\t".join(
        (
            "#format=%s" % CATALOG_FORMAT,
            "date=%s" % date,
            "lines=%d" % line_count,
            "named=%d" % named,
            "known=%d" % len(positions),
            "source=%s" % CATALOG_SOURCE,
        )
    )

    target = catalog_path(directory)
    temporary: pathlib.Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=target.parent,
            prefix=".catalog-",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            temporary = pathlib.Path(tmp.name)
            tmp.write(header + "\n")
            tmp.write("epd\teco\tname\n")
            # Sorted order: two installations of the same catalog give
            # two identical files, easy to compare with diff.
            for epd in sorted(positions):
                tmp.write("%s\t%s\t%s\n" % (epd, *positions[epd]))
            tmp.flush()
            os.fsync(tmp.fileno())
        temporary.chmod(0o644)
        temporary.replace(target)
    except OSError as err:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise SystemExit(
            "Cannot write the catalog in %s: %s" % (target.parent, err)
        ) from err

    # Full read-back through the normal path: what has just been written
    # must load exactly as it does during a collection.
    catalog = read_catalog(directory)
    log(
        "Catalog installed: %s lines, %s named positions, %s known "
        "positions, in %s"
        % (
            catalog.meta["lines"],
            catalog.meta["named"],
            catalog.meta["known"],
            target,
        )
    )


def read_catalog(directory: str) -> Catalog:
    """
    Loads the local index of the catalog and checks its integrity.

    The first line describes the index. An unknown format, or a number of
    positions different from the announced one, betrays a truncated or
    modified file: it is better to stop than to mark the exit from theory
    on an incomplete catalog.
    """
    path = catalog_path(directory)
    if not is_regular_file(path):
        raise SystemExit(
            "Opening catalog missing: %s not found.\n\n"
            "Install it with one command:\n"
            "    %s\n" % (path, catalog_command(directory))
        )
    repair = "Reinstall it with: %s" % catalog_command(directory)

    positions: dict[str, tuple[str, str]] = {}
    try:
        # Explicit encoding and error handling, never those of the
        # locale: a damaged index must be rejected, not misread.
        with path.open(encoding="utf-8-sig", errors="strict") as f:
            first = f.readline().rstrip("\n")
            header = f.readline().rstrip("\n")
            for num, line in enumerate(f, start=3):
                fields = line.rstrip("\n").split("\t")
                if len(fields) != 3 or not fields[0]:
                    raise SystemExit(
                        "Corrupt catalog, line %d of %s.\n"
                        "%s" % (num, path, repair)
                    )
                positions[fields[0]] = (fields[1], fields[2])
    except (OSError, UnicodeDecodeError) as err:
        raise SystemExit(
            "Unreadable catalog (%s): %s\n%s" % (path, err, repair)
        ) from err

    if not first.startswith("#"):
        raise SystemExit(
            "Catalog without a description, %s.\n%s" % (path, repair)
        )
    meta = dict(field.partition("=")[::2] for field in first[1:].split("\t"))
    if meta.get("format") != CATALOG_FORMAT or header != "epd\teco\tname":
        raise SystemExit("Catalog of unknown format, %s.\n%s" % (path, repair))
    if meta.get("known") != str(len(positions)):
        raise SystemExit(
            "Truncated catalog: %s positions announced, %d read "
            "in %s.\n"
            "%s" % (meta.get("known"), len(positions), path, repair)
        )
    return Catalog(positions, meta)
