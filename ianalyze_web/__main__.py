"""
Command line of the package, for the worker and the administrator.

    python3 -m ianalyze_web check-config [--config FILE]
    python3 -m ianalyze_web install-catalog [--config FILE]
    python3 -m ianalyze_web worker [--config FILE]
    python3 -m ianalyze_web collect --request FILE --output DIR
                                    [--config FILE] [--state FILE]
                                    [--no-explorer] [--verbose]

"worker" is the service: it serves the requests that the web front drops
in the exchange directory, one at a time (see worker.py), until SIGTERM.

"collect" is what the worker runs for each game, in a process of its
own, which it stops with SIGTERM. The request is a JSON file:

    {"pgn_file": "/path/of/the/pasted.pgn",
     "prompt_only": false,
     "answers": {"usernames": "MyUsername", "side": "white"}}

with "source", a Lichess address or identifier, in place of "pgn_file".
The outcome is a JSON object written alone on standard output, and an
exit code: 0 done, 3 request refused (the message is for the player),
4 failure of the server (the message, on standard error, is for the
administrator), 143 interrupted.

Nothing of the game goes to standard error, which a service sends to
the journal: the progress goes to the file named by --state, or is shown
with --verbose, by hand.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import signal
import sys
from collections.abc import Callable

from . import VERSION
from .answers import AnswerError, parse_answers
from .catalog import install_catalog, read_catalog
from .collect import (
    Interrupted,
    Refusal,
    ServiceError,
    collect,
    raise_on_sigterm,
)
from .config import DEFAULT_CONFIG, Config, read_config
from .engine import check_engine, check_engine_options
from .explorer import read_token
from .progress import set_sinks
from .source import RATE_LIMIT_SEEN
from .text import RE_CONTROLS, write_text
from .worker import (
    EXIT_DONE,
    EXIT_FAILED,
    EXIT_INTERRUPTED,
    EXIT_REFUSED,
    MESSAGE_MAX,
    Worker,
    note,
)


def hide_paths(text: str, folders: list[str], keep_name: bool) -> str:
    """
    Removes from a message the paths that lie under the given folders.

    The messages of the collection were written for a terminal, where a
    path helps. Here the folders are named after the identifier of the
    analysis: the player has no use for the layout of the server, and
    the journal must carry no identifier. With keep_name, a path is
    reduced to its last component, a file name; without it, to nothing
    but a word.
    """

    def short(match: re.Match[str]) -> str:
        if keep_name:
            return os.path.basename(match.group(0).rstrip("/")) or "folder"
        return "(path withheld)"

    for folder in folders:
        if not folder:
            continue
        pattern = re.escape(folder.rstrip("/")) + r"(?:/[^\s\"',;]*)?"
        text = re.sub(pattern, short, text)
    return text


def read_request(path: str) -> dict:
    """Reads the request file, or stops: a bad request is a server fault."""
    try:
        request = json.loads(pathlib.Path(path).read_bytes())
    except (OSError, ValueError) as err:
        raise ServiceError(
            "Cannot read the request %s: %s" % (path, err)
        ) from err
    if not isinstance(request, dict):
        raise ServiceError("Request %s: an object is expected." % path)
    unknown = set(request) - {"pgn_file", "source", "prompt_only", "answers"}
    if unknown:
        raise ServiceError(
            "Request %s: unknown key %s." % (path, ", ".join(sorted(unknown)))
        )
    if ("pgn_file" in request) == ("source" in request):
        raise ServiceError(
            "Request %s: exactly one of pgn_file and source "
            "is expected." % path
        )
    for key in ("pgn_file", "source"):
        if key in request and not isinstance(request[key], str):
            raise ServiceError("Request %s: %s must be a text." % (path, key))
    if not isinstance(request.get("prompt_only", False), bool):
        raise ServiceError(
            "Request %s: prompt_only must be true or false." % path
        )
    return request


def run_collect(options: argparse.Namespace) -> int:
    """Runs one collection and writes its outcome on standard output."""
    state: dict = {
        "status": "running",
        "phase": "starting",
        "done": 0,
        "total": 0,
        "message": "",
    }

    def save() -> None:
        if options.state:
            write_text(
                pathlib.Path(options.state),
                json.dumps(state, ensure_ascii=False),
            )

    # What the messages must not show: where the analysis lives.
    folders = [
        os.path.abspath(options.output),
        os.path.dirname(os.path.abspath(options.request)),
    ]

    def on_log(message: str) -> None:
        state["message"] = hide_paths(message, folders, keep_name=True)
        if options.verbose:
            sys.stderr.write(message + "\n")
        save()

    def on_step(phase: str, done: int, total: int) -> None:
        state.update(phase=phase, done=done, total=total)
        save()

    def outcome(code: int, **fields: object) -> int:
        message = fields.get("message")
        if isinstance(message, str):
            fields["message"] = message[:MESSAGE_MAX]
        sys.stdout.write(json.dumps(fields, ensure_ascii=False) + "\n")
        return code

    set_sinks(on_log, on_step)
    raise_on_sigterm()
    try:
        config = read_config(options.config)
        if options.no_explorer:
            # Asked by the worker while the explorer is left alone.
            config.enabled = False
        request = read_request(options.request)
        answers = parse_answers(request.get("answers", {}))
        pgn = None
        if "pgn_file" in request:
            try:
                pgn = pathlib.Path(request["pgn_file"]).read_bytes()
            except OSError as err:
                raise ServiceError(
                    "Cannot read the PGN of the request: %s" % err
                ) from err
        result = collect(
            config,
            answers,
            pathlib.Path(options.output),
            pgn=pgn,
            source=request.get("source"),
            prompt_only=request.get("prompt_only", False),
            resting=options.no_explorer,
        )
    except (AnswerError, Refusal) as err:
        return outcome(
            EXIT_REFUSED,
            status="refused",
            message=str(err),
            rate_limited=RATE_LIMIT_SEEN.is_set(),
        )
    except (ServiceError, SystemExit) as err:
        # SystemExit carries the stop of a check made outside collect():
        # the configuration.
        text = err.code if isinstance(err, SystemExit) else err
        # For the journal: no identifier, hence no path of the analysis.
        line = RE_CONTROLS.sub("", str(text))
        if not options.verbose:
            line = hide_paths(line, folders, keep_name=False)
        sys.stderr.write(line + "\n")
        return outcome(
            EXIT_FAILED,
            status="failed",
            rate_limited=RATE_LIMIT_SEEN.is_set(),
        )
    except Interrupted:
        return outcome(
            EXIT_INTERRUPTED,
            status="interrupted",
            rate_limited=RATE_LIMIT_SEEN.is_set(),
        )
    return outcome(
        EXIT_DONE,
        status="done",
        archive=result.archive.name if result.archive else None,
        prompt=result.prompt.name,
        rate_limited=result.rate_limited,
    )


def run_worker(options: argparse.Namespace) -> int:
    """Serves the exchange directory until SIGTERM or Ctrl-C."""
    config = read_config(options.config)
    # What the worker writes is for itself and its group, never for the
    # other users of the machine.
    os.umask(0o027)
    stop: list[int] = []
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda received, _frame: stop.append(received))
    worker = Worker(config, options.config)
    note("Worker started on %s." % config.exchange_dir)
    try:
        worker.run(lambda: bool(stop))
    finally:
        worker.close()
    note("Worker stopped.")
    return 0


def check_installation(config: Config) -> int:
    """
    Says what an analysis would miss on this machine, each thing on its
    line: the engine, without which nothing is analysed, then the token
    and the catalog when the explorer is enabled. 0 if all is there.

    Each check is the one that a collection makes before it starts, so
    that the administrator reads here what the page would only call "the
    server could not complete the analysis". The token is read, never
    written out.
    """

    def engine() -> None:
        check_engine(config.stockfish)
        check_engine_options(
            config.stockfish, config.threads, config.hash, config.multipv
        )

    checks: list[tuple[str, Callable[[], object]]] = [("Stockfish", engine)]
    if config.enabled:
        checks.append(("Lichess token", lambda: read_token(config.token_file)))
        checks.append(
            ("Catalog of openings", lambda: read_catalog(config.catalog))
        )
    else:
        sys.stderr.write(
            "Explorer: disabled in the settings, the analyses go without "
            "the opening statistics. Neither token nor catalog is needed.\n"
        )
    missing = 0
    for name, check in checks:
        try:
            check()
        except SystemExit as stop:
            missing += 1
            reason = RE_CONTROLS.sub(" ", str(stop.code)).strip()
            sys.stderr.write("%s: %s\n" % (name, " ".join(reason.split())))
        else:
            sys.stderr.write("%s: ready.\n" % name)
    return 1 if missing else 0


def main(argv: list[str]) -> int:
    """Reads the command line and runs the command."""
    parser = argparse.ArgumentParser(
        prog="python3 -m ianalyze_web",
        description="ianalyze-web %s: the collection behind the web "
        "interface. For the worker and the administrator." % VERSION,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.add_argument(
            "--config",
            default=DEFAULT_CONFIG,
            metavar="FILE",
            help="settings file (default: %(default)s)",
        )
        return sub

    command(
        "check-config",
        "reads the settings file, reports the first error found, then "
        "says whether the engine, the token and the catalog are there",
    )
    command(
        "install-catalog",
        "downloads or updates the catalog of the named openings",
    )
    command(
        "worker",
        "serves the requests of the web front, one at a time, until SIGTERM",
    )
    sub = command("collect", "collects the material for one game")
    sub.add_argument(
        "--request", required=True, metavar="FILE", help="request, in JSON"
    )
    sub.add_argument(
        "--output",
        required=True,
        metavar="DIR",
        help="existing directory that receives the archive and the prompt",
    )
    sub.add_argument(
        "--state",
        metavar="FILE",
        help="file that receives the progress, in JSON",
    )
    sub.add_argument(
        "--no-explorer",
        action="store_true",
        help="skips the explorer: given by the worker while Lichess rests",
    )
    sub.add_argument(
        "--verbose",
        action="store_true",
        help="shows the log on standard error; it names the "
        "moves and the players, never use it in a "
        "service",
    )
    options = parser.parse_args(argv)

    if options.command == "collect":
        return run_collect(options)
    if options.command == "worker":
        return run_worker(options)
    config = read_config(options.config)
    if options.command == "install-catalog":
        install_catalog(config.catalog, config.timeout)
        return 0
    sys.stderr.write("Configuration read: %s\n" % options.config)
    return check_installation(config)


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except SystemExit as stop:
        # A stop message is displayed here rather than by the interpreter,
        # so as to remove the control characters from it.
        if isinstance(stop.code, str):
            sys.stderr.write(RE_CONTROLS.sub("", stop.code) + "\n")
            raise SystemExit(1) from None
        raise
