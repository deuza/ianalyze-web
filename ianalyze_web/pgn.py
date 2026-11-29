from __future__ import annotations

import io
import logging
import re

import chess
import chess.pgn

from .progress import log
from .text import clean_value

#: Errors of python-chess quoted in a refusal; the others are counted.
ERRORS_SHOWN = 3

#: python-chess also writes each illegal move of a PGN on standard error,
#: in English, before the script refuses the game with the same move:
#: the message came twice. Its log of the PGN reading is silenced, the
#: refusal giving the move.
logging.getLogger("chess.pgn").setLevel(logging.CRITICAL)

#: What the body of a game may contain outside the comments: a result, a
#: move number, a NAG, a move in English notation or an annotation
#: symbol. The order matters: the result, then castling written with
#: zeros, come before the move number, which also starts with a digit.
RE_PGN_TOKEN = re.compile(
    r"(?:1-0|0-1|1/2-1/2|\*)(?![\w/-])"
    r"|(?:O-O-O|O-O|0-0-0|0-0|--|Z0|0000|@@@@"
    r"|[KQRBN]?[a-h]?[1-8]?[-x]?[a-h][1-8](?:=?[QRBNKqrbnk])?)"
    r"[+#]?[!?]{0,2}(?![\w=])"
    r"|\d+\.*"
    # Dots alone: some programs write "1.e4 . c6", or "1. e4 ... c6".
    # python-chess skips them, and so do we: they carry no move.
    r"|\.+"
    r"|\$\d+"
    r"|[!?]{1,2}"
)

#: A tag line as python-chess reads it: a single tag, alone on its line,
#: the bracket in the first column. python-chess skips a line of the
#: tags that does not match it, together with whatever it carries, and
#: reads as moves what the brackets of such a line hold among the moves.
RE_PGN_TAG = re.compile(
    r"\[([A-Za-z0-9][A-Za-z0-9_+#=:-]*)\s+\"([^\r]*)\"\]\s*$"
)


#: Results of a game that is over, and what is said of one that is not.
FINISHED = ("1-0", "0-1", "1/2-1/2")
UNFINISHED = (
    'This game is not finished: its result is "*". IAnalyze analyzes a '
    "complete game, to learn from it. If the game is over, write its "
    "result at the end of the moves, 1-0, 0-1 or 1/2-1/2, and send it "
    "again."
)


def check_lexicon(pgn_text: str) -> None:
    """
    Rejects a PGN whose body contains something other than moves.

    python-chess silently skips the characters it does not recognize. A
    move written in French notation, "Cf3", is then read as "f3", a pawn
    move: the game analyzed is no longer the one that was played, and
    nothing reports it. Likewise, a brace never closed swallows the whole
    rest of the game. This check therefore comes before the reading: it
    plays no move, it only checks that each word of the body has the form
    of a PGN word.

    Accepted outside the comments: the tags, the move numbers, the moves
    in English notation, the NAGs, the annotation symbols, the variation
    parentheses and the result. A tag is accepted where python-chess reads
    it: alone on its line, the bracket in the first column, before the
    moves of its game. Anywhere else, a line that starts with a bracket
    would be skipped or read as moves, without a word: it is refused.
    """
    i, n = 0, len(pgn_text)
    depth = 0
    line = 1
    line_start = True
    # True where python-chess reads the tags of a game: at the start of
    # the file, then after the blank line that ends a game. A move, a
    # comment or a parenthesis ends this zone.
    tag_zone = True
    # True once the current line holds something other than spaces.
    content = False
    while i < n:
        c = pgn_text[i]
        column_one = i == 0 or pgn_text[i - 1] == "\n"
        if c == "\n":
            # python-chess ends a game at a blank line: the tags of the next
            # game may follow it.
            if not content and depth == 0:
                tag_zone = True
            line += 1
            line_start = True
            content = False
            i += 1
        elif c.isspace():
            i += 1
        elif c == "{":
            end = pgn_text.find("}", i)
            if end < 0:
                raise SystemExit(
                    "Corrupt PGN: the comment opened by a brace on line %d is "
                    "never closed." % line
                )
            line += pgn_text.count("\n", i, end)
            i = end + 1
            line_start = False
            tag_zone = False
            content = True
        elif c == ";" or (c == "%" and column_one):
            # End-of-line comment, or escape line in the first column:
            # everything runs to the line feed.
            end = pgn_text.find("\n", i)
            i = n if end < 0 else end
            content = True
        elif c == "[" and line_start:
            end = pgn_text.find("\n", i)
            end = n if end < 0 else end
            if not tag_zone:
                raise SystemExit(
                    "Corrupt PGN: line %d starts with a bracket among the "
                    "moves. A tag goes before the moves of its game, and "
                    "python-chess would read as moves what the brackets "
                    "hold." % line
                )
            if not column_one or not RE_PGN_TAG.match(pgn_text, i, end):
                raise SystemExit(
                    "Corrupt PGN: line %d is not a well-formed tag, "
                    '[Name "value"] alone on its line: python-chess would '
                    "skip it, together with what it carries." % line
                )
            i = end
            content = True
        elif c == "(":
            depth += 1
            i += 1
            line_start = False
            tag_zone = False
            content = True
        elif c == ")":
            if depth == 0:
                raise SystemExit(
                    "Corrupt PGN: closing parenthesis without an open "
                    "variation, line %d." % line
                )
            depth -= 1
            i += 1
            line_start = False
            tag_zone = False
            content = True
        else:
            m = RE_PGN_TOKEN.match(pgn_text, i)
            if m is None:
                word = re.match(r"\S+", pgn_text[i : i + 40])
                raise SystemExit(
                    'Corrupt PGN: "%s", line %d, is neither a move in '
                    "English notation (K, Q, R, B, N) nor another PGN "
                    "element. A game written in French notation or with "
                    "figurines must be converted, free text placed between "
                    "braces."
                    % (clean_value(word.group(0) if word else c)[:20], line)
                )
            i = m.end()
            line_start = False
            tag_zone = False
            content = True
    if depth:
        raise SystemExit(
            "Corrupt PGN: %d variation(s) opened by a "
            "parenthesis and never closed." % depth
        )


def orphan_result(game: chess.pgn.Game) -> bool:
    """
    True for a "game" that python-chess derives from a lone result: no
    move, no comment, no variation, and no tag filled in except Result.
    This is not a game, only the end marker of the previous one, written a
    second time.
    """
    if game.variations or game.comment.strip():
        return False
    return all(
        value in ("?", "????.??.??", "")
        for key, value in game.headers.items()
        if key != "Result"
    )


def load_game(pgn_text: str) -> chess.pgn.Game:
    """
    Parses the PGN and returns the game it contains, which must be alone.

    The python-chess parser is tolerant: on an illegal move it stops
    without raising an exception and records the error in the game. Such a
    PGN is rejected rather than silently analyzing a truncated game.
    """
    check_lexicon(pgn_text)
    stream = io.StringIO(pgn_text)
    try:
        game = chess.pgn.read_game(stream)
    except (IndexError, ValueError) as err:
        # Safety net: the lexical check rules out the known cases, but no input
        # must end in an unexpected error.
        raise SystemExit(
            "Corrupt PGN: python-chess could not read it "
            "(%s)." % type(err).__name__
        ) from err
    if game is None:
        raise SystemExit("Unreadable or empty PGN.")
    if game.errors:
        # The first ones are enough to find the fault: a game can carry
        # thousands of them, one per variation.
        shown = [clean_value(str(e)) for e in game.errors[:ERRORS_SHOWN]]
        more = len(game.errors) - len(shown)
        if more > 0:
            shown.append("and %d more" % more)
        raise SystemExit(
            "Corrupt PGN, illegal or malformed move: %s" % "; ".join(shown)
        )
    if not list(game.mainline_moves()):
        raise SystemExit("PGN without a single move in the main line.")
    # IAnalyze analyzes a whole game, from the first move to the last: the
    # explorer, the opening catalog and the instructions of the prompt all
    # assume the initial position. A game resumed from a position, given by
    # a FEN tag, is therefore rejected here, rather than half analyzed with
    # a prompt that does not fit it.
    if game.board().fen() != chess.STARTING_FEN:
        raise SystemExit(
            "The game does not start from the initial position, it starts "
            "from a FEN tag. IAnalyze analyzes a whole game, from the first "
            "move to the last: to study a position, load it into an analysis "
            "board."
        )
    # python-chess reads a null move played in check, after a mate for
    # instance, without an error. Passing leaves the king attacked: the
    # positions that follow are illegal, and Stockfish dies on them
    # without saying why. The game is refused here, with the move.
    board = game.board()
    for move in game.mainline_moves():
        if not move and board.is_check():
            raise SystemExit(
                'Corrupt PGN: null move "--" played in check, at move %d, '
                "by %s. Passing leaves the king attacked: the positions that "
                "follow are illegal, and the engine cannot evaluate them."
                % (
                    board.fullmove_number,
                    "White" if board.turn == chess.WHITE else "Black",
                )
            )
        board.push(move)

    # A complete game only: the analysis is there to learn from a game
    # that is over, not to help in one that is still being played. The
    # game is over when it says so, in its Result tag or after its moves,
    # which python-chess reads into the same header, or when its last
    # position is a mate or a stalemate.
    if game.headers.get("Result", "*") not in FINISHED and not (
        board.is_checkmate() or board.is_stalemate()
    ):
        raise SystemExit(UNFINISHED)

    # The values of the tags go into the headers of the summary and into
    # the log: tabs and control characters are removed from them right now,
    # once and for all. The list is frozen before the loop, as the tags are
    # modified along the way.
    for key, value in list(game.headers.items()):
        clean = clean_value(value)
        if clean != value:
            game.headers[key] = clean

    variation = game.headers.get("Variant", "Standard")
    if variation.lower() not in ("standard", "from position"):
        raise SystemExit(
            "Variant not supported: %s. This script only handles "
            "standard chess." % variation
        )

    # A single game per file. Analyzing the first one of a series would make
    # no sense: nothing says it is the one you wanted, and game.pgn,
    # copied into the archive, would carry them all.
    #
    # A result repeated at the end of the file is not a game. Some sites
    # write "0-1", a blank line, then "0-1" again: python-chess reads a
    # second game there, without a single tag or move. It is ignored, and
    # the log says so.
    others = 0
    orphans = 0
    try:
        while True:
            next_one = chess.pgn.read_game(stream)
            if next_one is None:
                break
            if orphan_result(next_one):
                orphans += 1
            else:
                others += 1
    except (IndexError, ValueError):
        others += 1
    if orphans and not others:
        log("Result repeated at the end of the file, after the game: ignored.")
    if others:
        raise SystemExit(
            "The PGN contains %d games: put the one to analyze "
            "in a separate file." % (others + 1)
        )
    return game
