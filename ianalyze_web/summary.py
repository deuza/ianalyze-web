from __future__ import annotations

import datetime
import pathlib
import re

import chess
import chess.engine
import chess.pgn

from .engine import (
    BLUNDER_THRESHOLD,
    INACCURACY_THRESHOLD,
    MATE_LOSS_THRESHOLD,
    MISTAKE_THRESHOLD,
    variation_line,
)
from .explorer import to_int
from .text import clean_value, mask_home, ordinal, write_text

#: Maximum number of mistakes and blunders listed, per side, in the
#: ranking.
MAX_RANKING = 5

#: Marker of the entry into the endgame: material other than pawns and
#: kings of both sides together, at most ENDGAME_THRESHOLD with the values of
#: PIECE_VALUES. The letters are those of the FEN, in lowercase.
ENDGAME_THRESHOLD = 26
PIECE_VALUES = {"n": 3, "b": 3, "r": 5, "q": 9}


def _cell(value, fmt="%.1f") -> str:
    """Formats a numeric value, or returns a dash if it is missing."""
    return "-" if value is None else fmt % value


def contradicted_result(
    game: chess.pgn.Game, results: list[dict]
) -> str | None:
    """
    Sentence to write when the result of the game contradicts the
    evaluation of the engine after the last move, or None.

    A game scored 1-0 while Black is clearly better was not decided on
    the board: resignation, time out, or another cause that the PGN does
    not tell. Without this sentence, a hurried analyst tells the story of
    a deserved win: out of four LLMs tried, two did. The threshold is that
    of the blunder, to report only the clear cases, and nothing is said if
    the engine did not evaluate the last move.
    """
    winner = {"1-0": "White", "0-1": "Black"}.get(
        game.headers.get("Result", "")
    )
    if winner is None or not results:
        return None
    last = results[-1]
    value = last["played"].get("value_for_side")
    # The rank of the ply is compared with the number of moves played,
    # counted right here, and not with a numbering taken from the PGN.
    played_moves = sum(1 for _ in game.mainline_moves())
    if value is None or last["ply"] != played_moves:
        return None
    # value_for_side is read from the side of the one who has just played.
    for_white = value if last["side_to_move"] == "White" else -value
    for_winner = for_white if winner == "White" else -for_white
    if for_winner > -BLUNDER_THRESHOLD:
        return None
    loser = "Black" if winner == "White" else "White"
    sentence = (
        "**Result and final evaluation contradict each other.** The game "
        "is scored `%s`, a win for %s, while Stockfish gives %s after the "
        "last move, %d%s %s, that is a clear advantage for %s. The result "
        "therefore does not come from the position on the board: "
        "resignation, time out, or another cause that the PGN does not "
        "tell."
        % (
            game.headers["Result"],
            winner,
            last["played"]["score"],
            last["move_number"],
            "." if last["side_to_move"] == "White" else "...",
            last["played"]["san"],
            loser,
        )
    )
    end = clean_value(game.headers.get("Termination", ""))
    if end and end != "?":
        sentence += " The Termination tag reads `%s`." % end
    return sentence


def _cp_loss(cp_loss: float | None) -> str:
    """
    "CP loss" cell of the Stockfish table.

    A missing loss gives a dash. From MATE_LOSS_THRESHOLD on, the loss comes
    from a mate brought down to a bounded value, whether the played move
    misses a mate or concedes one: the cell carries "mate" instead of a
    number of centipawns that would make no sense, the Eval and 1st
    columns giving both scores.

    The same goes below -MATE_LOSS_THRESHOLD: the played move, evaluated by a
    search of its own, then finds a mate that the search of the best
    moves did not see, and the loss, negative, would have been written
    as some -99000 centipawns.
    """
    if cp_loss is None:
        return "-"
    if abs(cp_loss) >= MATE_LOSS_THRESHOLD:
        return "mate"
    return "%.0f" % cp_loss


def whole_percentages(values: tuple[int, ...]) -> list[int] | None:
    """
    Whole percentages whose sum is exactly 100, by the largest remainder
    method: each share is rounded down, then the points missing go to
    the largest remainders, the first value winning a tie.

    Rounding each share on its own gave 101 or 99: 15, 970 and 15 per
    thousand gave 2/97/2, Python rounding 1.5 to 2, and 5, 990 and 5 gave
    0/99/0, 0.5 going to 0. Returns None if the values add up to nothing.
    """
    total = sum(values)
    if total <= 0:
        return None
    parts = [v * 100 // total for v in values]
    remainders = [v * 100 % total for v in values]
    # sorted is stable: between two equal remainders, the first value
    # comes first.
    order = sorted(range(len(values)), key=lambda k: -remainders[k])
    for k in order[: 100 - sum(parts)]:
        parts[k] += 1
    return parts


def _wdl(wdl: dict | None, for_black: bool = False) -> str:
    """
    Win, draw and loss as whole percentages adding up to 100, for White or
    for Black.

    The percentages are computed for White, then swapped for Black: the
    view of Black stays the mirror of that of White, ties included.
    """
    if not wdl:
        return "-"
    parts = whole_percentages(
        (to_int(wdl["win"]), to_int(wdl["draw"]), to_int(wdl["loss"]))
    )
    if parts is None:
        return "-"
    win, draw, loss = parts
    if for_black:
        win, loss = loss, win
    return "%d/%d/%d" % (win, draw, loss)


def non_pawn_material(board: chess.Board) -> int:
    """Material other than pawns and kings of both sides together."""
    return sum(PIECE_VALUES.get(c.lower(), 0) for c in board.board_fen())


def phase_markers(game: chess.pgn.Game) -> list[str]:
    """
    Objective markers of phase change on the main line: castling of each
    side, disappearance of the queens, entry into the endgame according
    to ENDGAME_THRESHOLD. They locate the transitions, the analyst judges them.
    """
    board = game.board()
    castlings: dict = {chess.WHITE: None, chess.BLACK: None}
    queens_off = None
    endgame = None
    for index, move in enumerate(game.mainline_moves()):
        side_to_move, num = board.turn, board.fullmove_number
        if castlings[side_to_move] is None and board.is_castling(move):
            castlings[side_to_move] = (index + 1, num, board.san(move))
        board.push(move)
        if (
            queens_off is None
            and not board.pieces(chess.QUEEN, chess.WHITE)
            and not board.pieces(chess.QUEEN, chess.BLACK)
        ):
            queens_off = (index + 1, num)
        if endgame is None and non_pawn_material(board) <= ENDGAME_THRESHOLD:
            endgame = (index + 1, num, non_pawn_material(board))

    lines = []
    for color, name in ((chess.WHITE, "White"), (chess.BLACK, "Black")):
        r = castlings[color]
        lines.append(
            "- %s castling: %s at move %d (ply %d)." % (name, r[2], r[1], r[0])
            if r
            else "- %s did not castle." % name
        )
    lines.append(
        "- No queen left on the board after move %d "
        "(ply %d)." % (queens_off[1], queens_off[0])
        if queens_off
        else "- Queens remain on the board until the end."
    )
    lines.append(
        "- Entry into the endgame after move %d (ply %d), "
        "material other than pawns of %d."
        % (endgame[1], endgame[0], endgame[2])
        if endgame
        else "- No entry into the endgame according to this marker."
    )
    lines.append("")
    lines.append(
        "Endgame marker: material other than pawns and kings of "
        "both sides together at %d or less, with N = B = 3, "
        "R = 5, Q = 9." % ENDGAME_THRESHOLD
    )
    return lines


def block_fence(text: str) -> str:
    """
    Fence of the code block that holds the game in the short prompt: a
    run of backquotes longer than any run of the text, three at least.

    The game is pasted as it is. With a fixed fence of three backquotes,
    a comment of the PGN that held such a line closed the block: what
    followed it stood outside, among the instructions of the prompt.
    """
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def truncate_variation(
    board: chess.Board, pv_uci: list[str], length: int
) -> str:
    """
    Replays a UCI variation from the position and returns it in numbered
    algebraic notation, limited to `length` plies (0 = all).
    """
    moves = []
    for uci in pv_uci[:length] if length > 0 else pv_uci:
        try:
            moves.append(chess.Move.from_uci(uci))
        except ValueError:
            break
    try:
        return variation_line(board, moves)
    except ValueError:
        return " ".join(pv_uci)


def compact_table(
    game: chess.pgn.Game, results: list[dict], pv_length: int
) -> str:
    """
    Engine evaluations for the short prompt: one line per ply, the played
    move and its evaluation. After a weak move come its category, its
    loss, then the best move, its continuation and its evaluation.

    The table of the summary has eleven columns and three variations per
    move: this one fits in a few kilobytes, for an LLM to which everything
    is pasted in a single message.
    """
    lines = []
    board = game.board()
    for r, move in zip(results, game.mainline_moves(), strict=False):
        head = "%d%s %s" % (
            r["move_number"],
            "." if r["side_to_move"] == "White" else "...",
            r["played"]["san"],
        )
        line = "%-13s %7s" % (head, r["played"]["score"])
        if r.get("category") and r["best"]:
            best = r["best"][0]
            line += "   %s (%s): better %s (%s)" % (
                r["category"],
                _cp_loss(r["cp_loss"]),
                truncate_variation(board, best["pv_uci"], pv_length),
                best["score"],
            )
        lines.append(line.rstrip())
        board.push(move)
    return "\n".join(lines)


def player_weak_moves(results: list[dict], side: str | None) -> int | None:
    """
    Number of the player's moves that the table of the short prompt marks
    as weak: inaccuracies, mistakes and blunders. None if their side is
    unknown.

    The rule is that of compact_table: a move is only marked if the
    engine found a category for it and suggests a better move. The number
    returned is therefore the one that the LLM can count by itself.
    """
    if side is None:
        return None
    return sum(
        1
        for r in results
        if r["side_to_move"] == side and r.get("category") and r["best"]
    )


def opening_sentence(explorer: dict | None, database_label: str) -> str:
    """
    For the short prompt, the opening and the exit from theory in one
    sentence, taken from the explorer. Empty string if it gave nothing.
    """
    if explorer is None:
        return ""
    exit_info = explorer["first_exit"]
    limit = exit_info["ply"] if exit_info else len(explorer["lines"]) + 1
    named = [
        row["opening"]
        for row in explorer["lines"]
        if row["ply"] < limit and row.get("opening")
    ]
    sentences = []
    if named:
        sentences.append("Opening: %s." % named[-1])
    if exit_info:
        sentences.append(
            "Theory is left at move %d by %s, with %s, played in %s %% "
            "of the games of the %s database."
            % (
                exit_info["move_number"],
                exit_info["side_to_move"],
                exit_info["san"],
                _cell(exit_info["frequency"]),
                database_label,
            )
        )
    return " ".join(sentences)


def player_instructions(context: str | None) -> str:
    """
    For the short prompt, what the player really specified: those of
    their answers to the startup questions that they did not leave at
    their default value. The side, stated elsewhere in the prompt, is not
    repeated, nor is the time control when it comes from the TimeControl
    tag or stays unknown: the player then specified nothing.
    """
    if context is None:
        return ""
    return "\n".join(
        line
        for line in context.split("\n")
        if line.startswith("- ")
        and not line.endswith("(default)")
        and not line.startswith(
            (
                "- Player's side",
                "- Time control: TimeControl tag",
                "- Time control: unspecified",
            )
        )
    )


def write_summary(
    path: pathlib.Path,
    game: chess.pgn.Game,
    source: str,
    instructions: str | None,
    explorer: dict | None,
    no_explorer_reason: str | None,
    stockfish: dict,
    pv_length: int,
    database_label: str = "masters",
    filters: dict[str, str] | None = None,
    appendices: list[str] | None = None,
    pgn_complete: bool = False,
) -> None:
    """
    Assembles the summary file in markdown, in the expected order.

    `database_label` names the database queried in the titles and the text,
    the masters database by default. `filters`, given only for the
    Lichess database, is
    reproduced in section 2 so that the analyst knows which population of
    games the frequencies are about. `appendices` adds to section 5 the files
    produced in addition, context.md for example, and `pgn_complete`
    reports a game.pgn whose headers were filled in.
    """
    out: list[str] = []
    a = out.append

    identifier = game.headers.get("Site", "").rstrip("/").split("/")[-1]
    if identifier == "?":
        # python-chess gives "?" to a missing Site tag.
        identifier = ""
    a("# Analysis folder: %s" % (clean_value(identifier) or "local game"))
    a("")
    a(
        "Collected on %s. Source: `%s`."
        % (
            datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            mask_home(clean_value(source)),
        )
    )
    a("This file contains no analysis, only collected data.")
    a("")

    # -- 0. Analysis instructions, if given ---------------------------------
    if instructions is not None:
        a("## Analysis instructions")
        a("")
        a(
            "The instructions below come with the data: they describe the "
            "analysis expected from this folder."
        )
        a("")
        a(instructions.strip())
        a("")

    # -- 1. Headers and moves of the game -----------------------------------
    a("## 1. Headers and moves of the game")
    a("")
    a("| Field | Value |")
    a("|---|---|")
    for key, value in game.headers.items():
        a("| %s | %s |" % (key, clean_value(value).replace("|", "\\|")))
    a("")
    a(
        "Number of plies in the main line: %d."
        % len(list(game.mainline_moves()))
    )
    a("")
    # The main line is reproduced without comments or variations, so
    # that this single file is enough for the analysis. The raw PGN, with
    # its possible original comments, stays in game.pgn.
    exporter = chess.pgn.StringExporter(
        headers=False, comments=False, variations=False, columns=78
    )
    a("```")
    a(game.accept(exporter).strip())
    a("```")
    a("")
    # Phase markers, computed from castling and material: they locate
    # the ends of phases that the analyst must comment on.
    a("Phase markers, for guidance:")
    a("")
    for line in phase_markers(game):
        a(line)
    a("")

    # -- 2. Exit from theory ------------------------------------------------
    a("## 2. Explorer of the %s database, exit from theory" % database_label)
    a("")
    if explorer is None:
        a(
            "Explorer collection not done: %s."
            % (no_explorer_reason or "disabled")
        )
        a("")
    else:
        if filters:
            # Lichess database: the frequencies depend entirely on the
            # filtered population, the analyst must know it.
            a(
                "Database queried: **Lichess**, rated games of all the "
                "players of the site, and not the masters database. "
                "Speeds: `%s`. Rating bands: `%s` (average of the two "
                "players; each band runs from its value to the next one, "
                "`0` covers 0 to 999, `2500` everything above). Games "
                "played since: `%s`."
                % (
                    filters.get("speeds", "all"),
                    filters.get("ratings", "all"),
                    filters.get("since", "the start"),
                )
            )
            a("")
        a(
            "The database of the explorer is indexed **by position** and not "
            "by order of the moves. Transpositions are therefore merged, and "
            "the number of games may very well **increase** from one ply to "
            "the next. Do not read the column of the games as a decreasing "
            "sequence."
        )
        a("")
        if explorer["exhaustive"]:
            a(
                "Mode `--exhaustive`: no threshold was applied, the querying "
                "went as deep as the database answered."
            )
        else:
            a(
                "Thresholds applied: stop below **%d games** for the "
                "position, and stop below **%.1f %%** of frequency for the "
                "move played%s."
                % (
                    explorer["min_games"],
                    explorer["min_frequency"],
                    ", unless this move stays within a line of the catalog of "
                    "named openings"
                    if explorer.get("catalog")
                    else "",
                )
            )
            if explorer.get("min_plies", 0) > 0:
                a("")
                a(
                    "Starting window (`--min-moves`): no stop on frequency "
                    "before the end of move %d (ply %d), the threshold of "
                    "games staying active. The table may therefore go on "
                    "after the first exit from theory."
                    % ((explorer["min_plies"] + 1) // 2, explorer["min_plies"])
                )
        cat = explorer.get("catalog")
        if cat:
            a("")
            a(
                "Catalog of the Lichess openings, downloaded on %s: %s "
                "named positions, %s known positions counting the "
                "intermediate positions of the lines. The Opening column "
                "names the position reached by the move played; "
                "`(intermediate)` marks a position along a named line, `-` "
                "a position outside the catalog."
                % (
                    cat.get("date", "?"),
                    cat.get("named", "?"),
                    cat.get("known", "?"),
                )
            )
        a("")
        a(
            "| # | Move | Side | Pos. games | Played | Rank | Freq. | "
            "White score | Top move | Top freq. | Top White score | "
            "Opening |"
        )
        a("|---:|---:|---|---:|---|---:|---:|---:|---|---:|---:|---|")
        for row in explorer["lines"]:
            if row.get("opening"):
                opening = row["opening"].replace("|", "\\|")
            elif row.get("known"):
                opening = "(intermediate)"
            else:
                opening = "-"
            a(
                "| %d | %d | %s | %d | %s | %s | %s %% | %s | %s | %s %% | %s "
                "| %s |"
                % (
                    row["ply"],
                    row["move_number"],
                    row["side_to_move"],
                    row["position_games"],
                    row["san"],
                    "-" if row["rank"] is None else str(row["rank"]),
                    _cell(row["frequency"]),
                    _cell(row["white_score"], "%.1f %%"),
                    row["top_san"] or "-",
                    _cell(row["top_frequency"]),
                    _cell(row["top_white_score"], "%.1f %%"),
                    opening,
                )
            )
        a("")
        a("Stop of the querying: %s." % explorer["stop"])
        a("")

        ps = explorer["first_exit"]
        a("### First exit from theory")
        a("")
        outside_catalog = (
            " outside the catalog" if explorer.get("catalog") else ""
        )
        if ps is None:
            a(
                "No move queried goes below the threshold of %.1f %%%s."
                % (explorer["min_frequency"], outside_catalog)
            )
        else:
            a(
                "First move below the threshold of %.1f %%%s: **%s plays "
                "%s** at move **%d** (ply %d)."
                % (
                    explorer["min_frequency"],
                    outside_catalog,
                    ps["side_to_move"],
                    ps["san"],
                    ps["move_number"],
                    ps["ply"],
                )
            )
            a("")
            # Last named opening before the exit: it locates, for the
            # analyst, the theoretical line that the game has just left.
            named = [
                row["opening"]
                for row in explorer["lines"]
                if row["ply"] < ps["ply"] and row.get("opening")
            ]
            if named:
                a("- last named position before the exit: %s" % named[-1])
            a(
                "- frequency of the move played: %s %% (%d games out of %d)"
                % (
                    _cell(ps["frequency"]),
                    ps["move_games"],
                    ps["position_games"],
                )
            )
            a(
                "- rank among the answers: %s"
                % (
                    "outside the database"
                    if ps["rank"] is None
                    else ps["rank"]
                )
            )
            a(
                "- most played move: %s at %s %%"
                % (ps["top_san"] or "-", _cell(ps["top_frequency"]))
            )
        a("")

    # -- 3. Stockfish -------------------------------------------------------
    a("## 3. Stockfish evaluations")
    a("")
    a(
        "Engine: `%s`, depth %d, multipv %d, %d plies covered out of %d. "
        "The evaluations are given **from White's point of view**. The "
        "loss is given in centipawns **from the point of view of the side "
        "to move**: positive, it measures what the move played loses "
        "against the first choice of the engine. Negative, it reports no "
        "fault: the move played, evaluated apart when it is not among the "
        "first choices, comes out slightly above the first one, and the "
        "two are worth the same."
        % (
            mask_home(stockfish["binary"]),
            stockfish["depth"],
            stockfish["multipv"],
            len(stockfish["results"]),
            len(list(game.mainline_moves())),
        )
    )
    a("")
    a(
        "Category: inaccuracy from a loss of %d cp, mistake from %d, "
        "blunder from %d."
        % (INACCURACY_THRESHOLD, MISTAKE_THRESHOLD, BLUNDER_THRESHOLD)
    )
    if any(r["played"].get("not_evaluated") for r in stockfish["results"]):
        a(
            "Null move `--`: the turn passes without a piece moving. It is "
            "not a chess move, the engine does not evaluate it: its Eval, "
            "W/D/L, CP loss and Category columns carry `-`, the best moves "
            "of the position being still given."
        )
    a(
        "Mate: `#+2`, White mates in two moves, `#-1`, Black mates in one "
        "move. Like any evaluation of this table, the count reads after "
        "the move of the line: `#+0` or `#-0`, this move gives mate."
    )
    a(
        "CP loss `mate`: one of the two scores compared is a mate, whether "
        "the move played misses a mate, concedes one, or finds one that the "
        "search of the best moves did not see; the loss is not counted in "
        "centipawns, compare the Eval and 1st columns."
    )
    if stockfish.get("wdl"):
        a(
            "W/D/L: White's chances of a win, a draw and a loss after the "
            "move played, in whole percentages adding up to 100, according "
            "to the model of Stockfish. This model reflects the play of the "
            "engine: read it as a trend, not as the real probability between "
            "two human players."
        )
    a("")
    a(
        "| # | Move | Side | Played | Eval | W/D/L | CP loss | Category "
        "| 1st | 2nd | 3rd |"
    )
    a("|---:|---:|---|---|---:|---:|---:|---|---|---|---|")
    for r in stockfish["results"]:
        three = list(r["best"][:3])
        while len(three) < 3:
            three.append(None)
        cells = [
            "-" if m is None else "%s (%s)" % (m["san"], m["score"])
            for m in three
        ]
        a(
            "| %d | %d | %s | %s | %s | %s | %s | %s | %s | %s | %s |"
            % (
                r["ply"],
                r["move_number"],
                r["side_to_move"],
                r["played"]["san"],
                r["played"]["score"],
                _wdl(r["played"].get("wdl")),
                _cp_loss(r["cp_loss"]),
                r.get("category") or "-",
                cells[0],
                cells[1],
                cells[2],
            )
        )
    a("")

    # Result contrary to the final evaluation: stated here, under the
    # table, so that the analyst does not tell the story of a deserved win.
    contradiction = contradicted_result(game, stockfish["results"])
    if contradiction:
        a(contradiction)
        a("")

    # The principal variations, replayed from each position, so
    # that the analyst has concrete lines computed by the engine
    # and does not have to make them up. The full variations are
    # in stockfish/evaluations.json.
    a("### 3a. Principal variations of the engine")
    a("")
    if pv_length > 0:
        a(
            "Variations cut at %d plies; the full variations are in "
            "`stockfish/evaluations.json`." % pv_length
        )
    else:
        a("Full variations, as returned by the engine.")
    a("")
    board = game.board()
    for r, move in zip(
        stockfish["results"], game.mainline_moves(), strict=False
    ):
        a(
            "- Ply %d, %s plays %s (position before the move)"
            % (r["ply"], r["side_to_move"], r["played"]["san"])
        )
        played_in_list = False
        for k, m in enumerate(r["best"]):
            label = ordinal(k + 1)
            if m["uci"] == r["played"]["uci"]:
                label += ", played"
                played_in_list = True
            a(
                "    - %s (%s): %s"
                % (
                    label,
                    m["score"],
                    truncate_variation(board, m["pv_uci"], pv_length),
                )
            )
        if r["played"].get("not_evaluated"):
            a("    - played: null move, not evaluated by the engine")
        elif not played_in_list:
            a(
                "    - played (%s): %s"
                % (
                    r["played"]["score"],
                    truncate_variation(
                        board, r["played"]["pv_uci"], pv_length
                    ),
                )
            )
        board.push(move)
    a("")

    # Ranking: the moves that cost the most, per side, with what should
    # have been played and the FEN, direct material for the mandatory
    # comments and the positions to review.
    a("### 3b. Mistakes and blunders by side")
    a("")
    a(
        "Moves whose loss reaches %d cp, from the costliest to the least "
        "costly, %d at most per side; the inaccuracies stay in the table. "
        "The W/D/L chances are those of the side to move, the FEN that of "
        "the position before the move." % (MISTAKE_THRESHOLD, MAX_RANKING)
    )
    a("")
    for side in ("White", "Black"):
        faults = sorted(
            (
                r
                for r in stockfish["results"]
                if r["side_to_move"] == side
                and r["cp_loss"] is not None
                and r["cp_loss"] >= MISTAKE_THRESHOLD
            ),
            key=lambda r: -r["cp_loss"],
        )
        a("**%s**" % side)
        a("")
        if not faults:
            a("- No mistake and no blunder.")
        for_black = side == "Black"
        for r in faults[:MAX_RANKING]:
            best = r["best"][0] if r["best"] else None
            # From MATE_LOSS_THRESHOLD on, the loss comes from a mate
            # brought down to a bounded value: the figure no longer makes
            # sense, the scores speak for themselves.
            cp_loss = (
                "loss of %.0f cp" % r["cp_loss"]
                if r["cp_loss"] < MATE_LOSS_THRESHOLD
                else "loss linked to a mate, %s instead of %s"
                % (r["played"]["score"], best["score"] if best else "?")
            )
            a(
                "- Move %d, %s plays %s (ply %d): %s, %s."
                % (
                    r["move_number"],
                    r["side_to_move"],
                    r["played"]["san"],
                    r["ply"],
                    r["category"],
                    cp_loss,
                )
            )
            if best is not None:
                a(
                    "  Best move: %s (%s), line %s."
                    % (
                        best["san"],
                        best["score"],
                        truncate_variation(
                            chess.Board(r["fen"]), best["pv_uci"], pv_length
                        ),
                    )
                )
                if best.get("wdl") and r["played"].get("wdl"):
                    a(
                        "  W/D/L chances: %s with the best move, %s after "
                        "the move played."
                        % (
                            _wdl(best["wdl"], for_black),
                            _wdl(r["played"]["wdl"], for_black),
                        )
                    )
            a("  FEN: `%s`" % r["fen"])
        if len(faults) > MAX_RANKING:
            a("- %d more, see the table." % (len(faults) - MAX_RANKING))
        a("")

    # -- 4. Unusable positions ----------------------------------------------
    a("## 4. Positions with an unusable sample")
    a("")
    if explorer is None:
        a("Not applicable, explorer collection not done.")
    elif not explorer["unusable"]:
        a(
            "None: the querying stopped for another reason (%s)."
            % explorer["stop"]
        )
    else:
        a("| # | Move | Side | Move played | Reason |")
        a("|---:|---:|---|---|---|")
        for n in explorer["unusable"]:
            a(
                "| %d | %d | %s | %s | %s |"
                % (
                    n["ply"],
                    n["move_number"],
                    n["side_to_move"],
                    n["san"],
                    n["reason"],
                )
            )
        a("")
        a(
            "Beyond this point, the %s database says nothing usable any "
            "more: any statement about theory will have to come from "
            "elsewhere." % database_label
        )
    a("")

    # -- 5. Reminder of the raw data ----------------------------------------
    a("## 5. Raw data of the archive")
    a("")
    if pgn_complete:
        a(
            "- `game.pgn`: the game with its headers filled in, re-exported "
            "by python-chess, original comments included."
        )
    else:
        a("- `game.pgn`: the source PGN, with its original comments.")
    for appendix in appendices or []:
        a(appendix)
    if explorer is not None:
        # Without the explorer, the archive does not have this folder:
        # announcing it would send the analyst looking for files that do not
        # exist.
        a(
            "- `explorer/NNN-<uci>.json`: one raw answer per ply queried, "
            "numbered in the order of the game."
        )
    a(
        "- `stockfish/evaluations.json`: the full engine evaluations, "
        "with the whole principal variation of each move, in UCI and in "
        "algebraic notation."
    )
    a("- `collection.json`: the exact parameters of this collection.")
    a("")

    write_text(path, "\n".join(out) + "\n")
