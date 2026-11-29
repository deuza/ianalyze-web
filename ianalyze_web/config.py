"""
Server settings of the collection.

Depth, threads, hash, size of the PGN: none of this comes from the
player. The values live in a file in INI format, read by the worker, and
their bounds are those that the command line of IAnalyze checked. A value
out of bounds stops everything before the first collection, with the name
of the setting.

    [engine]
    depth = 18
    threads = 2

    [explorer]
    database = lichess

    [limits]
    max_game_plies = 300

    [worker]
    heartbeat_timeout = 180

A missing file, section or key keeps the default.
"""

from __future__ import annotations

import configparser
import dataclasses
import math
import os
import pathlib

from .engine import DEFAULT_STOCKFISH, MAX_DEPTH, resolve_engine
from .explorer import (
    DEFAULT_RATINGS,
    DEFAULT_SPEEDS,
    EXPLORER_DATABASES,
    LICHESS_RATINGS,
    LICHESS_SPEEDS,
)
from .text import decode_bytes, file_name

#: Default location of the settings file.
DEFAULT_CONFIG = "/etc/ianalyze-web/ianalyze-web.ini"


@dataclasses.dataclass
class Config:
    """
    Settings of the server. Those of a collection carry the defaults of
    IAnalyze 5.0.1; the limits and the timers of the worker are of this
    application.
    """

    # -- [engine] ---------------------------------------------------------
    #: Engine binary.
    stockfish: str = DEFAULT_STOCKFISH
    #: Search depth, from 1 to MAX_DEPTH.
    depth: int = 18
    #: Number of variations requested per position.
    multipv: int = 3
    #: Stockfish threads.
    threads: int = dataclasses.field(
        default_factory=lambda: os.cpu_count() or 1
    )
    #: Hash table, in megabytes.
    hash: int = 256
    #: Plies of the principal variation reproduced in the summary.
    pv_length: int = 5
    #: Limit of the engine analysis, in full moves; 0 for the whole game.
    stockfish_moves: int = 0

    # -- [explorer] -------------------------------------------------------
    #: False skips the explorer collection entirely.
    enabled: bool = True
    #: Database queried: lichess or masters.
    database: str = "lichess"
    #: Speeds and rating bands kept, for the lichess database only.
    speeds: str | None = None
    ratings: str | None = None
    #: File holding the token, and nothing else.
    token_file: str = "/etc/ianalyze-web/lichess_token"
    #: Directory of the catalog of openings.
    catalog: str = "/var/lib/ianalyze-web"
    #: Stop below this number of games for the position.
    min_games: int = 50
    #: Stop once the played move falls below this percentage.
    min_frequency: float = 10.0
    #: True ignores both thresholds.
    exhaustive: bool = False
    #: No stop on frequency before the end of this move.
    min_moves: int = 6
    #: Cap on the plies queried.
    max_plies: int = 60
    #: Pause between two requests, in seconds, 2 at least.
    pause: float = 2.0
    #: Maximum network delay, in seconds.
    timeout: int = 30

    # -- [limits] ---------------------------------------------------------
    #: Largest PGN accepted, in bytes.
    max_pgn_bytes: int = 100000
    #: Longest game accepted, in plies: beyond it the request is refused
    #: at once, rather than analyzed for hours.
    max_game_plies: int = 300

    # -- [worker] ---------------------------------------------------------
    #: Exchange directory between the web front and the worker.
    exchange_dir: str = "/run/ianalyze-web"
    #: Seconds without a heartbeat of the page after which a running
    #: analysis is stopped and erased: the player has left.
    heartbeat_timeout: int = 180
    #: Longest analysis, in seconds: a safeguard against an engine that
    #: hangs, set far above any real game.
    job_timeout: int = 14400
    #: Seconds during which a finished analysis waits to be fetched.
    result_ttl: int = 900
    #: Seconds during which the explorer is left alone after it answered
    #: 429.
    explorer_rest: int = 900
    #: Seconds given to a collection to stop by itself on SIGTERM, before
    #: its process group is killed.
    stop_grace: int = 15
    #: Seconds left to a page that said it was leaving to come back: a
    #: reload says so too, and asks for news again at once.
    leave_grace: int = 15

    def collection_parameters(self) -> dict:
        """
        The settings as collection.json records them: the names of the
        options of IAnalyze, and of each path of the server its last
        component only.
        """
        return {
            "database": self.database,
            "speeds": self.speeds,
            "ratings": self.ratings,
            "token_file": file_name(self.token_file),
            "catalog": file_name(self.catalog),
            "min_games": self.min_games,
            "min_frequency": self.min_frequency,
            "exhaustive": self.exhaustive,
            "min_moves": self.min_moves,
            "max_plies": self.max_plies,
            "pause": self.pause,
            "no_explorer": not self.enabled,
            "stockfish_moves": self.stockfish_moves,
            "depth": self.depth,
            "multipv": self.multipv,
            "threads": self.threads,
            "hash": self.hash,
            "stockfish": file_name(self.stockfish),
            "pv_length": self.pv_length,
            "timeout": self.timeout,
        }


#: Section of each setting in the file.
SECTIONS = {
    "engine": (
        "stockfish",
        "depth",
        "multipv",
        "threads",
        "hash",
        "pv_length",
        "stockfish_moves",
    ),
    "explorer": (
        "enabled",
        "database",
        "speeds",
        "ratings",
        "token_file",
        "catalog",
        "min_games",
        "min_frequency",
        "exhaustive",
        "min_moves",
        "max_plies",
        "pause",
        "timeout",
    ),
    "limits": ("max_pgn_bytes", "max_game_plies"),
    "worker": (
        "exchange_dir",
        "heartbeat_timeout",
        "job_timeout",
        "result_ttl",
        "explorer_rest",
        "stop_grace",
        "leave_grace",
    ),
}


def check_list(setting: str, value: str, allowed: tuple[str, ...]) -> str:
    """
    Checks a comma-separated list and returns it normalized.

    Case is tolerated on input ("ultrabullet" is accepted) but the value
    passed on uses the exact spelling of the API. Stray spaces and
    duplicates are removed, and the list is put back in the order of the
    enumeration, so that collection.json and the summary stay comparable
    from one collection to the next. An unknown value is rejected here,
    before any folder is created, rather than finding out its effect at
    the first ply queried.
    """
    canonical = {v.lower(): v for v in allowed}
    kept: list[str] = []
    for raw in value.split(","):
        element = raw.strip()
        if not element:
            continue
        found = canonical.get(element.lower())
        if found is None:
            raise SystemExit(
                'Configuration, %s: unknown value "%s", '
                "accepted values: %s" % (setting, element, ", ".join(allowed))
            )
        if found not in kept:
            kept.append(found)
    if not kept:
        raise SystemExit("Configuration, %s: empty list" % setting)
    kept.sort(key=allowed.index)
    return ",".join(kept)


def check_config(config: Config) -> Config:
    """
    Checks the bounds and the consistency of the settings, with the rules
    of the command line of IAnalyze, and returns them normalized. The
    values that only the engine knows, the bounds of threads, hash and
    multipv, are checked later, with the engine itself.
    """

    def refuse(message: str) -> SystemExit:
        return SystemExit("Configuration: %s" % message)

    # A relative path would be read from the working directory of the
    # worker, which creates and empties what it finds there.
    if not os.path.isabs(config.exchange_dir):
        raise refuse("exchange_dir must be an absolute path")
    for name in ("pause", "min_frequency"):
        if not math.isfinite(getattr(config, name)):
            raise refuse("%s must be a finite number" % name)
    if config.pause < 2.0:
        raise refuse("pause must not go below 2 seconds")
    for name in (
        "min_games",
        "max_plies",
        "depth",
        "multipv",
        "threads",
        "hash",
        "timeout",
        "max_pgn_bytes",
        "max_game_plies",
        "heartbeat_timeout",
        "job_timeout",
        "result_ttl",
        "explorer_rest",
        "stop_grace",
        "leave_grace",
    ):
        if getattr(config, name) < 1:
            raise refuse("%s must be at least 1" % name)
    if config.depth > MAX_DEPTH:
        raise refuse("depth must not exceed %d" % MAX_DEPTH)
    for name in ("stockfish_moves", "min_moves", "pv_length"):
        if getattr(config, name) < 0:
            raise refuse("%s must be 0 or more" % name)
    if config.min_frequency < 0 or config.min_frequency > 100:
        raise refuse("min_frequency must be between 0 and 100")
    if config.database not in EXPLORER_DATABASES:
        raise refuse(
            'database: unknown value "%s", accepted values: %s'
            % (config.database, ", ".join(sorted(EXPLORER_DATABASES)))
        )
    if config.database == "masters":
        for name in ("speeds", "ratings"):
            if getattr(config, name) is not None:
                raise refuse(
                    "%s only has an effect with the lichess database" % name
                )
    else:
        config.speeds = check_list(
            "speeds",
            DEFAULT_SPEEDS if config.speeds is None else config.speeds,
            LICHESS_SPEEDS,
        )
        config.ratings = check_list(
            "ratings",
            DEFAULT_RATINGS if config.ratings is None else config.ratings,
            LICHESS_RATINGS,
        )
    config.stockfish = resolve_engine(config.stockfish)
    return config


def read_config(path: str | None) -> Config:
    """
    Reads the settings file and returns the settings, checked.

    None, or a missing file, gives the defaults. A badly formed file, an
    unknown section or key, a value of the wrong type stop everything: a
    typo in the name of a setting must not leave its default in force
    without a word.
    """
    config = Config()
    if path is None:
        return check_config(config)
    file = pathlib.Path(os.path.expanduser(path))
    try:
        raw = file.read_bytes()
    except FileNotFoundError:
        return check_config(config)
    except OSError as err:
        raise SystemExit(
            "Cannot read the configuration %s: %s" % (file, err)
        ) from err

    # interpolation=None: the "%" sign is a character like any other.
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(decode_bytes(raw)[0])
    except configparser.Error as err:
        raise SystemExit(
            "Configuration %s badly formed: %s"
            % (file, " ".join(str(err).split()))
        ) from err

    types = {f.name: f.type for f in dataclasses.fields(Config)}
    for section in parser.sections():
        if section not in SECTIONS:
            raise SystemExit(
                "Configuration %s: unknown section [%s], "
                "accepted sections: %s" % (file, section, ", ".join(SECTIONS))
            )
        for key in parser[section]:
            if key not in SECTIONS[section]:
                raise SystemExit(
                    "Configuration %s: unknown setting %s in "
                    "[%s], accepted settings: %s"
                    % (file, key, section, ", ".join(SECTIONS[section]))
                )
            kind = str(types[key])
            try:
                value: object
                if kind == "bool":
                    value = parser[section].getboolean(key)
                elif kind == "int":
                    value = parser[section].getint(key)
                elif kind == "float":
                    value = parser[section].getfloat(key)
                else:
                    value = parser[section][key].strip()
            except ValueError as err:
                raise SystemExit(
                    "Configuration %s, %s: %s" % (file, key, err)
                ) from err
            setattr(config, key, value)
    return check_config(config)
