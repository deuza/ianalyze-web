from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import pathlib
import re
import shutil
import sys
import time

import chess
import chess.engine
import chess.pgn

from .progress import log, step
from .text import is_regular_file, write_text

#: True on macOS. The installation commands suggested in the messages
#: and the location of the engine depend on it.
IS_MACOS = sys.platform == "darwin"

#: Installation command of the engine, repeated in the error message.
STOCKFISH_PACKAGE_CMD = (
    "brew install stockfish" if IS_MACOS else "apt install stockfish"
)

#: On a game that contains a null move, python-chess writes at each
#: following position "Not transmitting history with null moves to UCI
#: engine": it warns that it gives the engine the position alone, without
#: the move history. The evaluations do not depend on it, and the null
#: move is already reported in the log and in the summary: this repeated
#: message is filtered out. The other notices of the library are still
#: displayed.
logging.getLogger("chess.engine").addFilter(
    lambda record: "null moves" not in record.getMessage()
)

#: Category of a move according to its loss against the engine's first
#: choice, in centipawns from the point of view of the side to move. 100
#: is the threshold of the mandatory comment in the project instructions.
INACCURACY_THRESHOLD = 50
MISTAKE_THRESHOLD = 100
BLUNDER_THRESHOLD = 300

#: Loss, in centipawns, from which it no longer measures anything: one of
#: the two scores is a mate, which value_for_side brings down to a
#: bounded value close to 100000 so that the moves can be ranked. This
#: number is a computing convention, not an engine evaluation: it is not
#: displayed.
MATE_LOSS_THRESHOLD = 10000

#: Value from which a bounded evaluation is that of a mate:
#: value_for_side turns a mate in n moves into 100000 - n.
MATE_THRESHOLD = 90000

#: Default engine: the binary found in the PATH, on Debian as on macOS,
#: so that an engine built by hand, in /usr/local/bin for example, is
#: found the same way on both. Failing that, the location of the
#: package: /usr/games on Debian, which the PATH of root does not hold
#: (/etc/profile of the base-files package gives /usr/games to the
#: other accounts only), and that of Homebrew for Apple Silicon on macOS.
DEFAULT_STOCKFISH = shutil.which("stockfish") or (
    "/opt/homebrew/bin/stockfish" if IS_MACOS else "/usr/games/stockfish"
)

#: Hint for installing the engine, repeated in the error message.
STOCKFISH_HINT = (
    STOCKFISH_PACKAGE_CMD
    if IS_MACOS
    else STOCKFISH_PACKAGE_CMD + ", in /usr/games"
)

#: Largest search depth accepted. Beyond it, a single position would keep
#: the engine busy for hours, without adding anything to the analysis of
#: a game: a typo, "180" for "18", must not lock up the machine.
MAX_DEPTH = 60


def format_score(
    score: chess.engine.PovScore, side_to_move: bool | None = None
) -> str:
    """
    Formats a score from White's point of view, in pawns or as a mate.

    The score comes from a search made before the move, and the
    evaluation is announced after it. In pawns, this changes nothing. For
    a mate, the engine counts the moves of the mating side, the current
    move included: when that side is the one playing, given by
    `side_to_move`, it has one fewer left once the move is played. "#+0"
    and "#-0" denote the mating move itself. The mated side, for its
    part, removes nothing: after its move, the opponent still has all of
    theirs to play.
    """
    white_pov = score.white()
    # mate() gives None for a score in centipawns, as is_mate() tests it;
    # score() is then that number, mate_score only serving the type
    # checker, for which it could be None.
    moves = white_pov.mate()
    if moves is not None:
        if side_to_move is not None and (moves > 0) == (
            side_to_move == chess.WHITE
        ):
            moves += -1 if moves > 0 else 1
            if moves == 0:
                return "#+0" if side_to_move == chess.WHITE else "#-0"
        return "#%+d" % moves
    return "%+.2f" % (white_pov.score(mate_score=100000) / 100.0)


def value_for_side(score: chess.engine.PovScore, side_to_move: bool) -> float:
    """
    Value in centipawns from the point of view of the side to move.

    A mate is brought down to a bounded value, enough to rank the moves
    without blowing up the losses displayed.
    """
    return float(score.pov(side_to_move).score(mate_score=100000))


def loss_to_best(best: float, played: float) -> float:
    """
    What the played move loses compared with the engine's first choice,
    both values being taken from the point of view of the side to move.

    Two mates in the same direction cannot be compared in centipawns:
    mating in two moves instead of one, or getting mated one move later,
    does not change the outcome. Their bounded values, 99999 and 99998,
    gave a loss of 1, wrongly read as a centipawn: it is zero.
    """
    if min(abs(best), abs(played)) >= MATE_THRESHOLD and (best > 0) == (
        played > 0
    ):
        return 0.0
    return best - played


def white_wdl(info: chess.engine.InfoDict) -> dict | None:
    """White's chances of winning, drawing and losing, per thousand."""
    wdl = info.get("wdl")
    if wdl is None:
        return None
    white_view = wdl.white()
    return {
        "win": white_view.wins,
        "draw": white_view.draws,
        "loss": white_view.losses,
    }


def move_category(cp_loss: float | None) -> str | None:
    """Inaccuracy, mistake or blunder according to the loss in centipawns."""
    if cp_loss is None:
        return None
    if cp_loss >= BLUNDER_THRESHOLD:
        return "blunder"
    if cp_loss >= MISTAKE_THRESHOLD:
        return "mistake"
    if cp_loss >= INACCURACY_THRESHOLD:
        return "inaccuracy"
    return None


def estimated_remaining(elapsed: float, done: int, total: int) -> str:
    """
    Remaining time, from the average of the plies already analyzed.

    The endgame positions often go faster than the average: the estimate
    tends to err on the high side. Nothing is displayed before three
    plies, the average not making sense yet.
    """
    if done < 3:
        return ""
    rest = elapsed / done * (total - done)
    if rest < 60:
        return ", less than a minute left"
    minutes = int(rest / 60 + 0.5)
    if minutes < 60:
        return ", about %d min left" % minutes
    return ", about %d h %02d left" % divmod(minutes, 60)


def resolve_engine(binary: str) -> str:
    """
    Path of the engine as it will be checked and then started.

    The tilde is expanded, as for the other path options. A bare name,
    "stockfish", is looked up in the PATH: the start already looked for
    it there, while the check looked at the current directory, and the two
    could contradict each other.
    """
    binary = os.path.expanduser(binary)
    if os.sep not in binary and not is_regular_file(pathlib.Path(binary)):
        return shutil.which(binary) or binary
    return binary


def check_engine(binary: str) -> None:
    """Checks that the binary exists before anything has been created."""
    if not is_regular_file(pathlib.Path(binary)):
        raise SystemExit(
            "Stockfish not found: %s. Install it (%s), or give "
            "its path in the configuration. The engine evaluation is "
            "part of every collection." % (binary, STOCKFISH_HINT)
        )
    if not os.access(binary, os.X_OK):
        raise SystemExit("Stockfish is not executable: %s" % binary)


def start_engine(binary: str) -> chess.engine.SimpleEngine:
    """
    Starts the UCI engine and returns its driver, or stops the script.

    A binary that is not executable, missing, or not a UCI engine shows up
    respectively as an OSError, an OSError and a timeout while waiting for
    "uciok".
    """
    try:
        return chess.engine.SimpleEngine.popen_uci(binary)
    except (OSError, TimeoutError, chess.engine.EngineError) as err:
        raise SystemExit(
            "Cannot start the engine %s: %s"
            % (binary, str(err) or "no UCI answer within the time limit")
        ) from err


def close_engine(engine: chess.engine.SimpleEngine) -> None:
    """
    Stops the engine without ever raising an exception.

    quit() fails if the engine is already dead; close() is always safe
    and guarantees that no Stockfish process outlives the script.
    """
    try:
        engine.quit()
    except Exception:  # noqa: BLE001, S110 - last-resort cleanup
        pass
    engine.close()


def check_engine_options(
    binary: str, threads: int, hash_mb: int, multipv: int
) -> None:
    """
    Checks threads, hash and multipv with the engine itself, before
    any collection.

    The engine announces its options and their bounds as soon as it
    starts: a value out of bounds, or an option it does not know, is
    refused here rather than after the whole explorer phase, which may
    last several minutes. Nothing is configured, so no hash table is
    allocated: the engine is only started, queried, then stopped.
    """
    engine = start_engine(binary)
    try:
        for flag, option, value in (
            ("threads", "Threads", threads),
            ("hash", "Hash", hash_mb),
            ("multipv", "MultiPV", multipv),
        ):
            announced = engine.options.get(option)
            if announced is None:
                raise SystemExit(
                    "The engine %s does not know the UCI option "
                    "%s, required by %s." % (binary, option, flag)
                )
            lower, upper = announced.min, announced.max
            if (lower is not None and value < lower) or (
                upper is not None and value > upper
            ):
                raise SystemExit(
                    "%s: %d is out of the bounds of the engine "
                    "%s, which accepts %s to %s for %s."
                    % (flag, value, binary, lower, upper, option)
                )
    finally:
        close_engine(engine)


#: Start of a variation that python-chess writes for a Black move,
#: "8...Bg4", without a space after the dots.
RE_BLACK_START = re.compile(r"^(\d+)\.\.\.(?=\S)")


def variation_line(board: chess.Board, moves: list[chess.Move]) -> str:
    """
    Numbered algebraic notation of a variation, from the position.

    python-chess writes a variation that starts with a Black move
    "8...Bg4", while its export of the PGN and the examples of the prompt
    write "8... Bg4": the space is added, so that the tables written for
    the LLM follow the notation asked of it. The dots only appear at the
    start of a variation. A variation that cannot be replayed raises
    ValueError, as with variation_san.
    """
    return RE_BLACK_START.sub(r"\1... ", board.variation_san(moves))


def describe_variation(
    board: chess.Board, info: chess.engine.InfoDict, side_to_move: bool
) -> dict:
    """
    Formats a line returned by the engine: first move, score, numeric
    value for the side to move, depth reached and full principal
    variation, in UCI and in numbered algebraic notation.
    """
    pv = list(info.get("pv") or [])
    try:
        pv_san = variation_line(board, pv)
    except ValueError:
        # Variation that python-chess refuses to replay: we keep the raw UCI
        # rather than lose the information.
        pv_san = " ".join(m.uci() for m in pv)
    return {
        "san": board.san(pv[0]),
        "uci": pv[0].uci(),
        "score": format_score(info["score"], side_to_move),
        "value_for_side": value_for_side(info["score"], side_to_move),
        "depth": info.get("depth"),
        "pv_uci": [m.uci() for m in pv],
        "pv_san": pv_san,
        "wdl": white_wdl(info),
    }


def collect_stockfish(
    game: chess.pgn.Game,
    folder: pathlib.Path,
    binary: str,
    plies: int,
    depth: int,
    multipv: int,
    threads: int,
    hash_mb: int,
) -> dict:
    """
    Evaluates the first plies of the game in multipv.

    For each position, the `multipv` best moves are requested, with their
    full principal variation. If the move actually played is not in this
    list, a second analysis restricted to that single move provides its
    evaluation and its variation, and therefore the real loss against the
    engine's first choice.
    """
    check_engine(binary)
    limit = chess.engine.Limit(depth=depth)
    board = game.board()
    results: list[dict] = []
    moves = list(game.mainline_moves())
    # Zero means "the whole game"; otherwise we bound it to the real number
    # of plies so that the counter displayed is exact.
    if plies <= 0 or plies > len(moves):
        plies = len(moves)

    # Start and start errors: see start_engine.
    engine = start_engine(binary)

    try:
        engine.configure({"Threads": threads, "Hash": hash_mb})
        # Chances of winning, drawing and losing: an engine that does not know
        # this option simply leaves the column empty.
        wdl = "UCI_ShowWDL" in engine.options
        if wdl:
            engine.configure({"UCI_ShowWDL": True})
        log(
            "Stockfish: evaluation of %d plies, depth %d, multipv %d, "
            "threads %d. This is the longest phase."
            % (plies, depth, multipv, threads)
        )
        start = time.monotonic()
        for index, move in enumerate(moves[:plies]):
            side_to_move = board.turn
            num = board.fullmove_number
            played_san = board.san(move)
            fen = board.fen()

            log(
                "Stockfish: ply %d/%d (%s)%s"
                % (
                    index + 1,
                    plies,
                    played_san,
                    estimated_remaining(
                        time.monotonic() - start, index, plies
                    ),
                )
            )
            step("stockfish", index + 1, plies)

            infos = engine.analyse(board, limit, multipv=multipv)
            best_moves = []
            for info in infos:
                if not info.get("pv") or "score" not in info:
                    continue
                best_moves.append(
                    describe_variation(board, info, side_to_move)
                )

            played_eval = None
            for m in best_moves:
                if m["uci"] == move.uci():
                    played_eval = m
                    break
            if played_eval is None and not move:
                # Null move, "--" in the PGN: the turn passes without any
                # piece moving. It is not a chess move and the UCI protocol
                # cannot restrict a search to it: the search limited to
                # "0000" returned a score unrelated to it, hence a made-up
                # evaluation and loss. The line is kept, with the best
                # moves of the position, but the played move is not
                # evaluated.
                played_eval = {
                    "san": played_san,
                    "uci": move.uci(),
                    "score": "-",
                    "value_for_side": None,
                    "depth": None,
                    "pv_uci": [],
                    "pv_san": "",
                    "wdl": None,
                    "not_evaluated": True,
                }
            if played_eval is None:
                info = engine.analyse(board, limit, root_moves=[move])
                if isinstance(info, list):
                    info = info[0]
                if "score" not in info:
                    raise SystemExit(
                        "The engine returned no evaluation for "
                        "the move played at ply %d." % (index + 1)
                    )
                if not info.get("pv"):
                    # A copy, as dict(info, pv=...) made: it keeps the
                    # type of the engine information.
                    info = info.copy()
                    info["pv"] = [move]
                played_eval = describe_variation(board, info, side_to_move)

            cp_loss = None
            if best_moves and played_eval["value_for_side"] is not None:
                cp_loss = loss_to_best(
                    best_moves[0]["value_for_side"],
                    played_eval["value_for_side"],
                )

            results.append(
                {
                    "ply": index + 1,
                    "move_number": num,
                    "side_to_move": "White"
                    if side_to_move == chess.WHITE
                    else "Black",
                    "played": played_eval,
                    "best": best_moves,
                    "cp_loss": cp_loss,
                    "category": move_category(cp_loss),
                    "fen": fen,
                }
            )
            board.push(move)
        log(
            "Stockfish: done in %d min %02d s."
            % divmod(int(time.monotonic() - start), 60)
        )
    except chess.engine.EngineError as err:
        raise SystemExit(
            "The engine failed during the analysis: %s"
            % (err or type(err).__name__)
        ) from err
    except concurrent.futures.CancelledError as err:
        # The engine died outside a search, during a setting for
        # example: python-chess then cancels the pending command instead
        # of raising an EngineError. The most common cause is a hash
        # table that the system refuses to allocate.
        raise SystemExit(
            "The engine failed during the analysis: it stopped "
            "without answering. If hash or threads are high, "
            "memory may have run out."
        ) from err
    finally:
        # Safe stop in every case: see close_engine.
        close_engine(engine)

    raw = folder / "stockfish"
    raw.mkdir(parents=True, exist_ok=True)
    write_text(
        raw / "evaluations.json",
        json.dumps(results, ensure_ascii=False, indent=1),
    )

    return {
        "results": results,
        "depth": depth,
        "multipv": multipv,
        "binary": binary,
        "wdl": wdl,
    }
