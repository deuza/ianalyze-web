"""
Progress of a collection: log lines and steps.

The command line of IAnalyze wrote its log on standard error. A service
must not: under systemd, standard error ends in the journal, and the log
names the moves and the players of a game that is to leave no trace.
The lines therefore go to a sink that the caller chooses. Without a
sink, they go to standard error, timestamped, as IAnalyze wrote them:
this is what the commands of the administrator and the tests use.
"""

from __future__ import annotations

import datetime
import sys
from collections.abc import Callable

#: Receives each log line, already cleaned of its control characters.
_log_sink: Callable[[str], None] | None = None

#: Receives each step: the phase, "explorer" or "stockfish", the number
#: of plies done and the number of plies expected.
_step_sink: Callable[[str, int, int], None] | None = None


def set_sinks(
    log_sink: Callable[[str], None] | None = None,
    step_sink: Callable[[str, int, int], None] | None = None,
) -> None:
    """
    Chooses where the log lines and the steps go. None brings back the
    default: standard error for the lines, nothing for the steps.
    """
    global _log_sink, _step_sink
    _log_sink = log_sink
    _step_sink = step_sink


def log(message: str) -> None:
    """
    Passes a progress line to the sink, or writes it timestamped on
    standard error.

    The control characters of the message are removed on the way.
    """
    # Imported here: text.py logs its own remarks, and imports this
    # module.
    from .text import RE_CONTROLS

    message = RE_CONTROLS.sub("", message)
    if _log_sink is not None:
        _log_sink(message)
        return
    hour = datetime.datetime.now().strftime("%H:%M:%S")
    sys.stderr.write("[%s] %s\n" % (hour, message))
    sys.stderr.flush()


def step(phase: str, done: int, total: int) -> None:
    """Reports that ply `done` out of `total` of a phase is under way."""
    if _step_sink is not None:
        _step_sink(phase, done, total)
