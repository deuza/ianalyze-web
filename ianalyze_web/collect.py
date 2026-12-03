"""
The collection, as a function.

collect() does what the main program of IAnalyze 5.0.1 did, in the same
order: the checks first, then the working folder, the explorer, the
engine, the summary, the archive and the prompt. Nothing comes from a
terminal: the game arrives as bytes or as a Lichess address, the answers
of the player as an Answers object, the settings as a Config object.

A failure is one of two kinds. Refusal: the request of the player cannot
be served as it is, a PGN that is not one for example, and its message is
meant for the player. ServiceError: the server itself is at fault, a
missing engine or a refused token, and its message is meant for the
administrator, never for the player.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import pathlib
import shutil
import signal
import types

import chess.pgn

from . import REPOSITORY, VERSION
from .answers import (
    COMMENTED_MOVES,
    DEFAULT_ANNOTATOR,
    DEFAULT_LANGUAGE,
    FORMALITY_WORDS,
    Answers,
    build_context,
    complete_headers,
    deduce_side,
    describe_rating,
)
from .archive import archive_folder, archive_path
from .catalog import read_catalog
from .config import Config
from .engine import (
    BLUNDER_THRESHOLD,
    INACCURACY_THRESHOLD,
    MISTAKE_THRESHOLD,
    check_engine,
    check_engine_options,
    collect_stockfish,
)
from .explorer import (
    EXPLORER_DATABASES,
    LICHESS_SINCE,
    Explorer,
    collect_explorer,
    read_token,
)
from .pgn import load_game
from .progress import log
from .source import download_pgn, extract_id, side_in_address
from .summary import (
    block_fence,
    compact_table,
    contradicted_result,
    opening_sentence,
    player_instructions,
    player_weak_moves,
    write_summary,
)
from .template import (
    PROMPT_GAME_MARKER,
    PROMPT_SUFFIX,
    REPORT_ERRORS,
    check_template,
    read_template,
    render_template,
    template_path,
    text_lines,
)
from .text import (
    RE_CONTROLS,
    SEQUENCES_REMARK,
    clean_value,
    decode_bytes,
    redact,
    write_text,
)
from .timecontrol import describe_time_control

#: Label of a pasted game in the name of the working folder, where
#: IAnalyze put the name of the PGN file.
PASTED_LABEL = "game"

#: What the summary and collection.json give as the source of a pasted
#: game, where IAnalyze gave the path of the file.
PASTED_SOURCE = "pasted PGN"


class Refusal(Exception):
    """The request is refused; the message is meant for the player."""


class ServiceError(Exception):
    """The server is at fault; the message is meant for the administrator."""


class Interrupted(BaseException):
    """
    The collection is asked to stop, by SIGTERM.

    It derives from BaseException, like KeyboardInterrupt: the cleanups
    that IAnalyze wrote for Ctrl-C, the engine stopped and the partial
    files removed, run for it too, and no "except Exception" swallows it.
    """


def raise_on_sigterm() -> None:
    """
    Makes SIGTERM raise Interrupted in the main thread.

    IAnalyze only knew Ctrl-C, which the terminal also sends to the
    engine. A service is stopped by SIGTERM, which the engine does not
    receive: the exception makes the collection stop the engine itself,
    and cuts short the pauses between two requests to the explorer.

    A second SIGTERM is ignored: the cleanup under way must finish. To be
    called from the main thread, before collect().
    """

    def handler(_signum: int, _frame: types.FrameType | None) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise Interrupted

    signal.signal(signal.SIGTERM, handler)


@dataclasses.dataclass
class Result:
    """What a collection leaves in the output directory."""

    #: The archive, or None on the prompt-only route.
    archive: pathlib.Path | None
    #: The analysis prompt, to be pasted into the conversation.
    prompt: pathlib.Path
    #: True if the explorer answered 429: it is to be left alone for a
    #: while.
    rate_limited: bool = False


def _message(stop: SystemExit) -> str:
    """Message of a stop raised by the extracted code, cleaned."""
    return RE_CONTROLS.sub("", str(stop.code))


def _read_game(
    config: Config, pgn: bytes | None, source: str | None
) -> tuple[str, str, str, list[str], str]:
    """
    Gets the text of the PGN, pasted or downloaded from Lichess.

    Returns the text, its label for the name of the working folder, its
    encoding, the decoding remarks, and the source as the summary gives
    it.
    """
    if pgn is not None:
        if len(pgn) > config.max_pgn_bytes:
            raise SystemExit(
                "PGN too large: %d bytes at most." % config.max_pgn_bytes
            )
        pgn_text, encoding, remarks = decode_bytes(pgn)
        for remark in remarks:
            log("Warning, PGN: %s." % remark)
        if encoding == "latin-1":
            # The fallback on latin-1 only happens if the text contains a
            # byte that cp1252 does not define: this is the sign of another
            # encoding, cp850 for example, whose accented letters would be
            # removed like control characters. Rather than silently
            # damaging the names, the collection is refused.
            raise SystemExit(
                "PGN encoding not recognized: neither UTF-8, nor UTF-16, nor "
                "cp1252. Convert the game to UTF-8, then send it again."
            )
        if SEQUENCES_REMARK % encoding in remarks:
            # In UTF-16 or UTF-32, a character takes two or four bytes: a
            # single byte lost shifts the whole text that follows.
            raise SystemExit(
                "Corrupt PGN: the text is in %s, but some of its bytes form "
                "no character: it is truncated or damaged, and in this "
                "encoding a single byte lost shifts the whole text that "
                "follows. Export it again from its source, then send it "
                "again." % encoding
            )
        return pgn_text, PASTED_LABEL, encoding, remarks, PASTED_SOURCE

    source = source or ""
    identifier = extract_id(source)
    if identifier is None:
        if source.strip().lower().startswith(("http://", "https://")):
            # Message specific to URLs: stating the expected form is better
            # than a general refusal.
            raise SystemExit(
                "URL not recognized as a Lichess game: %s\n"
                "Expected form: "
                "https://lichess.org/<identifier>, the "
                "identifier being 8 or 12 alphanumeric "
                "characters." % clean_value(source)
            )
        raise SystemExit(
            "Source not understood: neither a PGN, nor a valid "
            "Lichess URL or identifier."
        )
    pgn_text = download_pgn(identifier, config.timeout)
    if len(pgn_text.encode("utf-8", errors="replace")) > config.max_pgn_bytes:
        raise SystemExit(
            "PGN too large: %d bytes at most." % config.max_pgn_bytes
        )
    return pgn_text, identifier, "utf-8", [], clean_value(source).strip()


def collect(
    config: Config,
    answers: Answers,
    output_dir: pathlib.Path,
    pgn: bytes | None = None,
    source: str | None = None,
    prompt_only: bool = False,
    resting: bool = False,
) -> Result:
    """
    Collects the material for the analysis of one game.

    The game is given by `pgn`, the bytes of a pasted PGN, or by `source`,
    the address or the identifier of a Lichess game. `output_dir` must
    exist: the working folder is created in it, then the archive and the
    prompt are written there. With `prompt_only`, no archive is written:
    the short prompt carries the game and the evaluations. With `resting`,
    the explorer is not queried, and the summary says why: Lichess asked
    this server to slow down.

    Raises Refusal or ServiceError. After a failure or an interruption,
    what was written stays in `output_dir`, without any file half
    written: the caller owns that directory and deletes it.
    """
    # The token, once read, kept only so that the last-resort handler can
    # redact it from an unexpected message.
    secret: list[str] = []
    try:
        # -- Prompt template, read and checked before the collection ------
        try:
            template_file = template_path(prompt_only)
            template = read_template(template_file)
            check_template(template, str(template_file))
            # A prompt to be pasted alone must carry the game. The marker
            # is looked up in the text lines: placed in a note, it would
            # put nothing into the prompt.
            if prompt_only and not any(
                PROMPT_GAME_MARKER in line for line in text_lines(template)
            ):
                raise SystemExit(
                    "The template %s does not contain %s, the prompt would "
                    "not carry the game." % (template_file, PROMPT_GAME_MARKER)
                )
        except SystemExit as stop:
            raise ServiceError(_message(stop)) from None

        # -- The game: what is refused here is the request of the player --
        try:
            pgn_text, label, pgn_encoding, pgn_remarks, source_shown = (
                _read_game(config, pgn, source)
            )
            game = load_game(pgn_text)
            plies = sum(1 for _ in game.mainline_moves())
            if plies > config.max_game_plies:
                raise SystemExit(
                    "Game too long: %d plies, %d at most on "
                    "this server." % (plies, config.max_game_plies)
                )
        except SystemExit as stop:
            raise Refusal(_message(stop)) from None

        # An address that ends with /white or /black says which side the
        # player had, when the answers do not. The tags of the game still
        # come first: see complete_headers.
        if answers.side is None and source is not None:
            answers = dataclasses.replace(
                answers, side=side_in_address(source)
            )

        # -- Everything else is the business of the server ----------------
        try:
            return _collect_game(
                config,
                answers,
                output_dir,
                prompt_only,
                template,
                template_file,
                pgn_text,
                label,
                pgn_encoding,
                pgn_remarks,
                source_shown,
                game,
                secret,
                resting,
            )
        except SystemExit as stop:
            raise ServiceError(_message(stop)) from None
    except (Refusal, ServiceError):
        raise
    except Exception as err:  # noqa: BLE001 - deliberate last resort
        # No exception must come out raw: the message is redacted of the
        # token before it reaches a log.
        raise ServiceError(
            "Unexpected error (%s): %s"
            % (
                type(err).__name__,
                redact(str(err), secret[0] if secret else None),
            )
        ) from None


def _collect_game(
    config: Config,
    answers: Answers,
    output_dir: pathlib.Path,
    prompt_only: bool,
    template: str,
    template_file: pathlib.Path,
    pgn_text: str,
    label: str,
    pgn_encoding: str,
    pgn_remarks: list[str],
    source_shown: str,
    game: chess.pgn.Game,
    secret: list[str],
    resting: bool,
) -> Result:
    """The collection of a game already read and checked: see collect()."""
    # -- Preliminary checks, to fail before anything has been written -------
    token = None
    catalog = None
    no_explorer_reason = None
    if resting:
        no_explorer_reason = "left alone after an HTTP 429 of Lichess"
    elif not config.enabled:
        no_explorer_reason = "disabled in the configuration of the server"
    else:
        # The token is only read here and is neither written nor logged.
        token = read_token(config.token_file)
        secret.append(token)
        # Catalog loaded before any writing: missing or damaged, we stop
        # here, giving the command to run.
        catalog = read_catalog(config.catalog)
        log(
            "Opening catalog: %s known positions, from %s"
            % (catalog.meta.get("known"), catalog.meta.get("date"))
        )
    # The engine is checked before any writing and before the slightest
    # request.
    check_engine(config.stockfish)
    # The engine options are checked here, with the engine, and not at
    # its configuration, which only happens after the explorer phase.
    check_engine_options(
        config.stockfish, config.threads, config.hash, config.multipv
    )

    # -- Answers of the player ---------------------------------------------
    # Applied after the checks, and before the collection: the side fills
    # in the empty tags of the game.
    side = complete_headers(game, answers)
    context = build_context(game, side, answers)

    # -- Creation of the working folder -------------------------------------
    # The name is timestamped to the second. The output directory belongs
    # to this collection alone: a folder of the same name is a fault.
    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = output_dir / ("analysis-%s-%s" % (label, timestamp))
    try:
        folder.mkdir(exist_ok=False)
    except OSError as err:
        raise SystemExit(
            "Cannot create the working folder %s: %s" % (folder, err)
        ) from err
    appendices: list[str] = []
    try:
        if side["modified_tags"]:
            # The PGN given is kept as it is; game.pgn holds the game,
            # re-exported by python-chess, with its headers filled in.
            write_text(folder / "game-original.pgn", pgn_text)
            write_text(folder / "game.pgn", str(game) + "\n")
            appendices.append(
                "- `game-original.pgn`: the PGN as given, "
                "before the tags %s were added."
                % ", ".join(side["modified_tags"])
            )
        else:
            write_text(folder / "game.pgn", pgn_text)
        if pgn_remarks:
            # The PGN kept in the archive is no longer, byte for byte, the
            # text given: the analyst must know it.
            appendices.append(
                "- Encoding: the PGN given was converted to "
                "UTF-8 before being stored in the archive (%s)."
                % "; ".join(pgn_remarks)
            )
        write_text(folder / "context.md", context)
        appendices.append(
            "- `context.md`: the answers to the startup "
            "questions, repeated at the top of this "
            "summary."
        )
    except OSError as err:
        raise SystemExit("Cannot write in %s: %s" % (folder, err)) from err
    log("Working folder: %s" % folder)

    # -- Explorer -----------------------------------------------------------
    # Database and filters are set even without a collection, so that the
    # title of section 2 names the database requested in every case.
    database = EXPLORER_DATABASES[config.database]
    filters = None
    if config.database == "lichess":
        # recentGames at 0, like topGames: only the statistics are used,
        # there is no point in fetching game references.
        filters = {
            "variant": "standard",
            "speeds": config.speeds or "",
            "ratings": config.ratings or "",
            "since": LICHESS_SINCE,
            "recentGames": "0",
        }
    explorer_summary = None
    rate_limited = False
    # The token and the catalog are read together, above: one is never
    # there without the other.
    if token is not None and catalog is not None:
        log("Explorer: database %s, %s" % (database["label"], database["url"]))
        client = Explorer(
            token, config.pause, config.timeout, database["url"], filters
        )
        try:
            explorer_summary = collect_explorer(
                game,
                folder,
                client,
                config.min_games,
                config.min_frequency,
                config.max_plies,
                config.exhaustive,
                catalog,
                config.min_moves * 2,
            )
        finally:
            rate_limited = client.rate_limited

    # -- Stockfish ----------------------------------------------------------
    stockfish_summary = collect_stockfish(
        game,
        folder,
        config.stockfish,
        config.stockfish_moves * 2,
        config.depth,
        config.multipv,
        config.threads,
        config.hash,
    )

    # -- Record of the parameters, redacted of any sensitive data -----------
    parameters = config.collection_parameters()
    parameters["source"] = source_shown
    parameters["usernames"] = answers.usernames
    parameters["prompt_only"] = prompt_only
    parameters["token_present"] = token is not None
    parameters["catalog_used"] = catalog.meta if catalog is not None else None
    parameters["side"] = side
    parameters["context_collected"] = True
    parameters["pgn_encoding"] = pgn_encoding
    parameters["pgn_remarks"] = pgn_remarks
    # Name of the prompt written next to the archive.
    parameters["prompt_written"] = folder.name + PROMPT_SUFFIX
    write_text(
        folder / "collection.json",
        json.dumps(parameters, ensure_ascii=False, indent=1, default=str),
    )

    # -- Summary ------------------------------------------------------------
    summary = folder / "summary.md"
    write_summary(
        summary,
        game,
        source_shown,
        context,
        explorer_summary,
        no_explorer_reason,
        stockfish_summary,
        config.pv_length,
        database["label"],
        filters,
        appendices,
        bool(side["modified_tags"]),
    )
    log("Summary written: %s" % summary)

    # The prompt may include the PGN: it is read back here, before the
    # archiving that deletes the working folder.
    game_text = (folder / "game.pgn").read_text(encoding="utf-8")

    # -- Archive and cleanup ------------------------------------------------
    # On the prompt-only route, the prompt is all that the player asks
    # for: no archive is written, and the working folder is deleted
    # further down, once the prompt is on disk. The name that the archive
    # would have borne still serves to name the prompt.
    if prompt_only:
        archive = archive_path(folder)
    else:
        archive = archive_folder(folder)

    # -- Analysis prompt, written next to the archive -----------------------
    # After the archiving: a failure does not leave a prompt without an
    # archive. The prompt does not go into the zip, it is pasted into the
    # conversation.
    player_side = side["side"] or deduce_side(game, answers.usernames)
    # Data of the short prompt: computed in every case, as the full
    # template may place them too.
    alert = (
        contradicted_result(game, stockfish_summary["results"]) or ""
    ).replace("**", "")
    specified = player_instructions(context)
    opening = opening_sentence(explorer_summary, database["label"])
    game_moves = list(game.mainline_moves())
    evaluated = len(stockfish_summary["results"])
    weak = player_weak_moves(stockfish_summary["results"], player_side)
    conditions = {
        "EXPLORER": explorer_summary is not None,
        "LICHESS_DATABASE": config.database == "lichess",
        "SIDE_KNOWN": player_side is not None,
        "USERNAME_KNOWN": bool(answers.usernames),
        "RESULT_CONTRADICTED": bool(alert),
        "INSTRUCTIONS_GIVEN": bool(specified),
        "OPENING_KNOWN": bool(opening),
        # stockfish_moves limited the engine to the first moves: the
        # prompt must say so, otherwise it promises a figure for every
        # move.
        "PARTIAL_COVERAGE": evaluated < len(game_moves),
        "NULL_MOVE": any(not move for move in game_moves),
        # The review of both prompts asks for three errors: when the
        # table marks fewer of them for the player, the prompt says so, so
        # that the LLM does not make one up.
        "FEW_WEAK_MOVES": weak is not None and weak < REPORT_ERRORS,
        # Without a single weak move, "Keep to those" makes no sense:
        # both templates have a sentence for this case.
        "NO_WEAK_MOVE": weak == 0,
        # The prompt is written in English: when the analysis is asked
        # for in another language, a few rules need a word more.
        "OTHER_LANGUAGE": answers.language != DEFAULT_LANGUAGE,
        # The other choices of the player: each default leaves the
        # prompt as it is without them.
        "FORMALITY_CHOSEN": bool(answers.formality),
        "LIGHT_COMMENTARY": answers.commentary == "light",
        "DETAILED_COMMENTARY": answers.commentary == "detailed",
        "DIRECT_TONE": answers.tone == "direct",
    }
    commented, opening_commented = COMMENTED_MOVES[answers.commentary]
    values = {
        "VERSION": VERSION,
        "REPOSITORY": REPOSITORY,
        "ARCHIVE": archive.name,
        "USERNAMES": ", ".join(answers.usernames),
        "SIDE": player_side or "unknown",
        "RATING": describe_rating(answers.rating, game, player_side),
        "TIME_CONTROL": describe_time_control(answers.usual_time_control),
        "ANNOTATOR": clean_value(answers.annotator) or DEFAULT_ANNOTATOR,
        "DATABASE": database["label"],
        "INACCURACY_THRESHOLD": str(INACCURACY_THRESHOLD),
        "MISTAKE_THRESHOLD": str(MISTAKE_THRESHOLD),
        "BLUNDER_THRESHOLD": str(BLUNDER_THRESHOLD),
        "DEPTH": str(config.depth),
        "MULTIPV": str(config.multipv),
        "GAME_PGN": game_text.strip("\n"),
        "ENGINE_TABLE": compact_table(
            game, stockfish_summary["results"], config.pv_length
        ),
        "RESULT_ALERT": alert,
        "PLAYER_INSTRUCTIONS": specified,
        "OPENING": opening,
        "PLIES": str(len(game_moves)),
        "PLIES_EVALUATED": str(evaluated),
        "PLAYER_WEAK_MOVES": "unknown" if weak is None else str(weak),
        "FENCE": block_fence(game_text),
        # A name of answers.LANGUAGES, never a text of the player.
        "LANGUAGE": answers.language,
        # Sentences and figures of answers.py, chosen by a code.
        "FORMALITY": FORMALITY_WORDS.get(answers.formality, ""),
        "COMMENTED_MOVES": commented,
        "OPENING_COMMENTED_MOVES": opening_commented,
        "TONE": answers.tone,
    }
    prompt = archive.with_name(folder.name + PROMPT_SUFFIX)
    try:
        rendered = render_template(
            template, conditions, values, str(template_file)
        )
        write_text(prompt, rendered)
    except OSError as err:
        # Unlike IAnalyze, a prompt that cannot be written is the failure
        # of the whole collection: the player is promised both files.
        raise SystemExit(
            "Prompt not written (%s): %s" % (prompt, err)
        ) from err
    # render_template removes the trailing spaces of the lines: a PGN
    # ending with a space is therefore compared without it.
    if prompt_only and values["GAME_PGN"].rstrip() not in rendered:
        # The marker exists in the template, but under a condition that is
        # false for this game: say so rather than deliver a prompt that
        # cannot be pasted alone.
        raise SystemExit(
            "The prompt %s does not carry the game, the "
            "template places it under a condition that does "
            "not apply here." % prompt
        )
    log("Analysis prompt written: %s" % prompt)

    if prompt_only:
        # The prompt is written: the working folder has no more use.
        try:
            shutil.rmtree(folder)
        except OSError as err:
            raise SystemExit(
                "Prompt written but cannot delete the folder: %s" % err
            ) from err
        log(
            "Working folder deleted, no archive is written on the "
            "prompt-only route."
        )
        return Result(None, prompt, rate_limited)
    return Result(archive, prompt, rate_limited)
