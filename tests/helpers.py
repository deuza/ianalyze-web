"""Shared tools of the tests: fake engine, fake explorer, sample games."""

from __future__ import annotations

import base64
import http.server
import json
import os
import pathlib
import stat
import sys
import tempfile
import threading
import typing
import unittest
import urllib.parse

import chess

from ianalyze_web import config, explorer, progress

TESTS = pathlib.Path(__file__).resolve().parent

#: A short game, both names given, no TimeControl tag.
GAME = b"""[Event "Friendly game"]
[Site "?"]
[Date "2026.11.19"]
[Round "-"]
[White "MyUsername"]
[Black "Opponent"]
[Result "1/2-1/2"]

1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5 4. c3 Nf6 5. d3 1/2-1/2
"""

#: A token of the right shape, which exists nowhere.
FAKE_TOKEN = "lip_TESTSONLYnotARealToken"


def write_fake_engine(folder: pathlib.Path) -> str:
    """Writes the launcher of the fake engine and returns its path."""
    launcher = folder / "fakefish"
    launcher.write_text(
        '#!/bin/sh\nexec "%s" "%s"\n'
        % (sys.executable, TESTS / "fake_engine.py"),
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)
    return str(launcher)


def write_catalog(folder: pathlib.Path) -> str:
    """Writes a catalog of two positions and returns its directory."""
    board = chess.Board()
    rows = []
    for san, name in (("e4", "King's Pawn"), ("e5", "King's Pawn Game")):
        board.push_san(san)
        rows.append("%s\tC20\t%s" % (board.epd(), name))
    (folder / "catalog.tsv").write_text(
        "#format=2\tdate=2026-11-28T00:00:00+00:00\tlines=2\tnamed=2\t"
        "known=2\tsource=tests\nepd\teco\tname\n"
        + "\n".join(sorted(rows))
        + "\n",
        encoding="utf-8",
    )
    return str(folder)


def write_token(folder: pathlib.Path) -> str:
    """Writes the fake token in a file of mode 600, returns its path."""
    file = folder / "token"
    file.write_text(FAKE_TOKEN + "\n", encoding="ascii")
    file.chmod(0o600)
    return str(file)


#: Runs the command line of the package with the explorer of the tests,
#: and with their export of the games when IANALYZE_WEB_TEST_EXPORT names
#: one: nothing in the tests reaches Lichess.
RUNNER = (
    "import os, sys\n"
    "from ianalyze_web import explorer, source\n"
    "from ianalyze_web.__main__ import main\n"
    "explorer.EXPLORER_DATABASES['lichess']['url'] = sys.argv[1]\n"
    "if 'IANALYZE_WEB_TEST_EXPORT' in os.environ:\n"
    "    source.EXPORT_URL = os.environ['IANALYZE_WEB_TEST_EXPORT']\n"
    "raise SystemExit(main(sys.argv[2:]))\n"
)


class FakeExport(http.server.BaseHTTPRequestHandler):
    """
    Export of the games of Lichess: the game of the tests for every
    identifier, or the HTTP code set in `code`.
    """

    code: typing.ClassVar[int] = 200
    requests: typing.ClassVar[list[str]] = []

    def do_GET(self) -> None:
        type(self).requests.append(self.path)
        self.send_response(type(self).code)
        self.send_header("Content-Type", "application/x-chess-pgn")
        self.end_headers()
        self.wfile.write(GAME if type(self).code == 200 else b"refused")

    def log_message(self, *_arguments: object) -> None:
        """Nothing on standard error."""


class FakeExplorer(http.server.BaseHTTPRequestHandler):
    """
    Explorer that knows every position: 1000 games, the move played
    always first. `refuse` maps a number of moves already played to the
    HTTP code answered for that position.
    """

    refuse: typing.ClassVar[dict[int, int]] = {}
    requests: typing.ClassVar[list[dict]] = []

    def do_GET(self) -> None:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        played = [m for m in query.get("play", [""])[0].split(",") if m]
        type(self).requests.append(
            {
                "played": played,
                "authorization": self.headers.get("Authorization"),
                "agent": self.headers.get("User-Agent"),
            }
        )
        code = type(self).refuse.get(len(played), 200)
        board = chess.Board()
        for uci in played:
            board.push_uci(uci)
        moves = [
            {
                "uci": m.uci(),
                "san": board.san(m),
                "white": 300,
                "draws": 300,
                "black": 400,
            }
            for m in board.legal_moves
        ]
        # The game of the tests is played first: its moves lead the list.
        body = json.dumps(
            {"white": 300, "draws": 300, "black": 400, "moves": moves}
        ).encode()
        if code != 200:
            body = b"refused"
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_arguments: object) -> None:
        """Nothing on standard error."""


class CollectionCase(unittest.TestCase):
    """
    Base of the tests that run a collection: a temporary directory, the
    fake engine, a catalog, a token, a fake explorer, and a log kept in
    memory.
    """

    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = pathlib.Path(holder.name)
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.engine = write_fake_engine(self.tmp)
        self.pid_file = self.tmp / "engine.pid"
        os.environ["FAKE_ENGINE_PID"] = str(self.pid_file)
        self.addCleanup(os.environ.pop, "FAKE_ENGINE_PID", None)

        FakeExplorer.refuse = {}
        FakeExplorer.requests = []
        self.server = http.server.HTTPServer(("127.0.0.1", 0), FakeExplorer)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = "http://127.0.0.1:%d/lichess" % self.server.server_port
        real = explorer.EXPLORER_DATABASES["lichess"]["url"]
        explorer.EXPLORER_DATABASES["lichess"]["url"] = self.url
        self.addCleanup(
            explorer.EXPLORER_DATABASES["lichess"].__setitem__, "url", real
        )

        self.log: list[str] = []
        self.steps: list[tuple[str, int, int]] = []
        progress.set_sinks(
            self.log.append, lambda *step: self.steps.append(step)
        )
        self.addCleanup(progress.set_sinks)

    def config(self, **settings: object) -> config.Config:
        """Settings of the tests: fake engine, explorer off by default."""
        values: dict = {
            "stockfish": self.engine,
            "threads": 1,
            "hash": 16,
            "depth": 4,
            "enabled": False,
            "catalog": write_catalog(self.tmp),
            "token_file": write_token(self.tmp),
        }
        values.update(settings)
        return config.check_config(config.Config(**values))

    def engine_alive(self) -> bool:
        """True if the last fake engine started is still running."""
        try:
            os.kill(int(self.pid_file.read_text(encoding="ascii")), 0)
        except (OSError, ValueError):
            return False
        return True


class FakeFront:
    """
    What the web front does in the exchange directory: drop a request in
    the single slot, touch the heartbeat, read the state, acknowledge.
    """

    def __init__(self, base: pathlib.Path):
        self.incoming = base / "incoming"
        self.jobs = base / "jobs"
        self.count = 0

    def new_id(self) -> str:
        self.count += 1
        return "%032x" % self.count

    def drop(self, request: object) -> bool:
        """
        Writes the request under a temporary name, then links it to the
        slot. False if the slot is taken: the machine is busy.
        """
        self.count += 1
        temporary = self.incoming / ("request.%d.tmp" % self.count)
        temporary.write_text(json.dumps(request), encoding="utf-8")
        try:
            os.link(temporary, self.incoming / "request.json")
        except FileExistsError:
            return False
        finally:
            temporary.unlink()
        return True

    def submit(self, pgn: bytes = GAME, **fields: object) -> str | None:
        """Drops a request for a pasted game; its identifier, or None."""
        identifier = self.new_id()
        request: dict[str, object] = {
            "id": identifier,
            "ip": "192.0.2.1",
            "pgn_base64": base64.b64encode(pgn).decode("ascii"),
            "answers": {},
        }
        request.update(fields)
        return identifier if self.drop(request) else None

    def beat(self, identifier: str) -> None:
        (self.incoming / ("beat.%s" % identifier)).touch()

    def acknowledge(self, identifier: str) -> None:
        (self.incoming / ("done.%s" % identifier)).touch()

    def state(self, identifier: str) -> dict | None:
        """The state of an analysis, None when there is none."""
        try:
            return json.loads(
                (self.jobs / identifier / "state.json").read_text()
            )
        except (OSError, ValueError):
            return None
