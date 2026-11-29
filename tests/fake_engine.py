"""
Fake UCI engine for the tests: fast, and the same on every machine.

It speaks the part of the UCI protocol that python-chess uses. Each
search answers at once with the first legal moves of the position, in
the order of python-chess, the first one at +0.30 for the side to move,
the next ones ten centipawns lower each.

Environment variables:

    FAKE_ENGINE_PID    file that receives the process identifier
    FAKE_ENGINE_HANG   if set, a search never answers: the engine waits
                       for "stop" or "quit", as a real one does at a
                       depth it cannot reach
"""

import os
import sys

import chess


def main() -> None:
    pid_file = os.environ.get("FAKE_ENGINE_PID")
    if pid_file:
        with open(pid_file, "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
    hang = bool(os.environ.get("FAKE_ENGINE_HANG"))
    board = chess.Board()
    multipv = 1

    def say(text: str) -> None:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        words = line.split()
        if not words:
            continue
        if words[0] == "uci":
            say("id name FakeFish 1")
            say("id author the tests of ianalyze-web")
            say("option name Threads type spin default 1 min 1 max 8")
            say("option name Hash type spin default 16 min 1 max 1024")
            say("option name MultiPV type spin default 1 min 1 max 5")
            say("uciok")
        elif words[0] == "isready":
            say("readyok")
        elif words[0] == "setoption":
            if "MultiPV" in words:
                multipv = int(words[-1])
        elif words[0] == "position":
            board = chess.Board()
            if words[1] == "fen":
                board = chess.Board(" ".join(words[2:8]))
            if "moves" in words:
                for uci in words[words.index("moves") + 1 :]:
                    board.push_uci(uci)
        elif words[0] == "go":
            if hang:
                # Wait for "stop" or "quit", like a search without end.
                for waiting in sys.stdin:
                    if waiting.split()[:1] == ["quit"]:
                        return
                    if waiting.split()[:1] == ["stop"]:
                        break
            moves = [m.uci() for m in board.legal_moves]
            if "searchmoves" in words:
                moves = words[words.index("searchmoves") + 1 :]
            depth = (
                words[words.index("depth") + 1] if "depth" in words else "1"
            )
            for rank, uci in enumerate(moves[:multipv], start=1):
                say(
                    "info depth %s multipv %d score cp %d pv %s"
                    % (depth, rank, 40 - 10 * rank, uci)
                )
            say("bestmove %s" % (moves[0] if moves else "0000"))
        elif words[0] == "quit":
            return


if __name__ == "__main__":
    main()
