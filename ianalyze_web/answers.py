from __future__ import annotations

import dataclasses
import re
import unicodedata

import chess
import chess.pgn

from .text import RE_SURROGATES, clean_value
from .timecontrol import (
    UNKNOWN_TIME_CONTROL,
    describe_time_control,
    parse_time_control,
    time_control_from_tag,
)

#: Bounds of a rating expressed in Elo points.
MIN_RATING, MAX_RATING = 100, 3500

#: Value of the Annotator tag when the player does not give one: the
#: script does not know which model will write the analysis.
DEFAULT_ANNOTATOR = "your model name, followed by its publisher in parentheses"

#: Startup questions, with the default that an empty answer keeps: label
#: in context.md, default. The questions themselves are asked by the
#: page, in its own words.
CONTEXT_QUESTIONS = (
    ("a. Scope", "the whole game"),
    ("b. What the player wants to understand", "left open"),
    ("c. Particular context", "nothing"),
    ("d. Other comments to include in the final PGN", "nothing"),
)

#: Maximum length of an answer to a startup question. None of them needs
#: that much: beyond it, it is text pasted by mistake.
MAX_ANSWER = 255

#: Languages in which the analysis can be asked for: the code that the
#: page sends, and the English name that the prompt writes. A closed
#: list, by design: the language is the one answer that becomes an
#: instruction to the analyst, and a free text there would let anyone
#: who fills in the form write into the rules of the prompt. The first
#: one is the default; the page offers the same list (index.php), a
#: test compares the two.
LANGUAGES = {
    "en": "English",
    "ar": "Arabic",
    "zh": "Chinese",
    "nl": "Dutch",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "es": "Spanish",
}

#: Language of the analysis when the player does not choose one, and the
#: language of the prompt itself.
DEFAULT_LANGUAGE = "English"

#: The other choices of the player about the analysis, closed lists for
#: the same reason as the language: each one becomes a rule of the
#: prompt. For each field, the codes that the page sends, the first one
#: being the default, which leaves the prompt as it was before the
#: choice existed. The sentences that the prompt receives are below and
#: in the templates, never in the request.
CHOICES = {
    # Form of address, in a language that has two: "" lets the analyst
    # choose.
    "formality": ("", "informal", "formal"),
    # How many moves are commented on.
    "commentary": ("standard", "light", "detailed"),
    # Tone of the comments.
    "tone": ("friendly", "direct"),
}

#: What the prompt calls a form of address chosen by the player.
FORMALITY_WORDS = {
    "informal": "informal form of address (tu in French, du in German)",
    "formal": "formal form of address (vous in French, Sie in German)",
}

#: Moves that the full prompt asks to comment on, over the whole game
#: and over the first fifteen moves, for each amount of commentary. The
#: weak moves of the engine table are commented on in every case.
COMMENTED_MOVES = {
    "light": ("8 to 12", "3 to 5"),
    "standard": ("15 to 25", "5 to 10"),
    "detailed": ("25 to 40", "8 to 12"),
}

#: Characters that a player name cannot contain: the name goes into a PGN tag,
#: where a quote or a bracket would close it too early, and where a brace
#: would open a comment in the eyes of a strict reader.
FORBIDDEN_NAME_SIGNS = '"\\[]{}'


def parse_rating(text: str) -> int | None:
    """
    Reads a rating as the player writes it: a number of Elo points
    between MIN_RATING and MAX_RATING. Returns 0 for an unknown rating,
    and None for a value of another form.
    """
    text = text.strip().casefold()
    if text in ("", "?", "unknown"):
        return 0
    if (
        re.fullmatch(r"[0-9]{1,4}", text)
        and MIN_RATING <= int(text) <= MAX_RATING
    ):
        return int(text)
    return None


def deduce_side(game: chess.pgn.Game, usernames: list[str]) -> str | None:
    """
    Side of the player from their usernames, without asking any question:
    "White", "Black", or None if no tag, or both, carry a username.
    Used where complete_headers found no side, declared or deduced.
    """
    me_white = is_username(game.headers.get("White", "?"), usernames)
    me_black = is_username(game.headers.get("Black", "?"), usernames)
    if me_white == me_black:
        return None
    return "White" if me_white else "Black"


def name_words(name: str) -> list[str]:
    """
    Words of a name, ignoring case and the forms of the accents:
    "Müller, Noël" gives "müller" and "noël".
    """
    name = unicodedata.normalize("NFC", name).casefold()
    return [word for word in re.split(r"[\s,]+", name) if word]


def is_username(name: str, usernames: list[str]) -> bool:
    """
    True if the tag carries one of the usernames, ignoring case: as the
    whole name, or as a run of its words. "Müller" is found in "Müller,
    Noël", "zoé blanche" in "Zoé Blanche", but "Max" no longer in
    "Maxime": looked up as a mere substring, a username found in the
    name of the opponent alone gave the wrong side.
    """
    words = name_words(name)
    for username in usernames:
        wanted = name_words(username)
        n = len(wanted)
        if n and any(
            words[i : i + n] == wanted for i in range(len(words) - n + 1)
        ):
            return True
    return False


def split_usernames(text: str) -> list[str]:
    """List of usernames taken from a comma-separated string."""
    return [x.strip() for x in text.split(",") if x.strip()]


def describe_rating(
    rating: int, game: chess.pgn.Game, side: str | None
) -> str:
    """
    Sentence of the player's rating. The rating declared by the player
    wins; failing that, the Elo of the player's tag in this game, if their
    side is known; otherwise nothing precise.
    """
    if rating:
        return "about %d Elo, declared by the player" % rating
    tag = {"White": "WhiteElo", "Black": "BlackElo"}.get(side or "")
    if tag:
        elo = game.headers.get(tag, "").strip()
        if re.fullmatch(r"[0-9]{3,4}", elo):
            return "%s Elo, from the %s tag of the game" % (elo, tag)
    return "unspecified: judge from the game, and stay accessible"


# ===========================================================================
# Answers of the player, received as data
#
# IAnalyze asked its questions in a terminal, one by one, and asked again
# after a refused answer. Here the answers arrive all at once, from a
# form: each one is checked with the same rules, and the first one that
# does not pass refuses the whole request, with a message meant for the
# player.
# ===========================================================================


class AnswerError(ValueError):
    """An answer of the player is refused; the message is for the player."""


#: Fields accepted in the answers, with their label in the messages.
#: Anything else is refused: an allow list, not a filter.
ANSWER_FIELDS = {
    "usernames": "Usernames",
    "rating": "Rating",
    "usual_time_control": "Usual time control",
    "annotator": "Annotator",
    "side": "Side",
    "player_name": "Player name",
    "opponent_name": "Opponent's name",
    "game_time_control": "Time control of the game",
    "scope": "Scope",
    "goal": "What you want to understand",
    "context": "Particular context",
    "comments": "Other comments",
    "language": "Language",
    "formality": "Form of address",
    "commentary": "Amount of commentary",
    "tone": "Tone",
}

#: Fields that go into a tag of the PGN: see FORBIDDEN_NAME_SIGNS.
NAME_FIELDS = ("usernames", "player_name", "opponent_name")

#: Fields of the four context questions, in the order of CONTEXT_QUESTIONS.
CONTEXT_FIELDS = ("scope", "goal", "context", "comments")


@dataclasses.dataclass
class Answers:
    """
    Answers of the player, checked.

    An empty text, or None, means that the player left the field empty:
    the default applies, as the Enter key did in a terminal.
    """

    #: Player names, looked up in the White and Black tags.
    usernames: list[str] = dataclasses.field(default_factory=list)
    #: Elo points, 0 for an unknown rating.
    rating: int = 0
    #: Usual time control of the player (see timecontrol.py).
    usual_time_control: dict = dataclasses.field(
        default_factory=lambda: dict(UNKNOWN_TIME_CONTROL)
    )
    #: Value of the Annotator tag, empty to let the analyst name itself.
    annotator: str = ""
    #: "White", "Black", or None when the player did not say.
    side: str | None = None
    #: Names that fill in an empty White or Black tag.
    player_name: str = ""
    opponent_name: str = ""
    #: Time control of this game, None when the player did not give it.
    game_time_control: dict | None = None
    #: The four context questions.
    scope: str = ""
    goal: str = ""
    context: str = ""
    comments: str = ""
    #: Language of the analysis: one of the names of LANGUAGES.
    language: str = DEFAULT_LANGUAGE
    #: The three choices of CHOICES, each one a code of its list.
    formality: str = CHOICES["formality"][0]
    commentary: str = CHOICES["commentary"][0]
    tone: str = CHOICES["tone"][0]


def parse_answers(data: object) -> Answers:
    """
    Checks the answers received and returns them as an Answers object.

    `data` is the object decoded from the request: field names and texts.
    An unknown field, a value that is not a text, an answer too long, a
    forbidden sign in a name, an unreadable rating, time control or side,
    a language or another choice that is not on its list raise
    AnswerError.
    """
    if not isinstance(data, dict):
        raise AnswerError(
            "The answers must be an object: field names and texts."
        )
    texts: dict[str, str] = {}
    for name, value in data.items():
        if name not in ANSWER_FIELDS:
            raise AnswerError(
                "Unknown field in the answers: %s."
                % clean_value(str(name))[:MAX_ANSWER]
            )
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise AnswerError("%s: a text is expected." % ANSWER_FIELDS[name])
        if RE_SURROGATES.search(value):
            # Bytes that were not UTF-8, kept as lone surrogates by a
            # lenient decoding: they cannot be written back.
            raise AnswerError(
                "%s: the text is not valid UTF-8." % ANSWER_FIELDS[name]
            )
        value = clean_value(value).strip()
        if len(value) > MAX_ANSWER:
            raise AnswerError(
                "%s: answer too long, %d characters at most."
                % (ANSWER_FIELDS[name], MAX_ANSWER)
            )
        if name in NAME_FIELDS and any(
            c in FORBIDDEN_NAME_SIGNS for c in value
        ):
            raise AnswerError(
                "%s: a name cannot contain a quote, a "
                "backslash, a bracket or a brace." % ANSWER_FIELDS[name]
            )
        texts[name] = value

    answers = Answers(
        usernames=split_usernames(texts.get("usernames", "")),
        annotator=texts.get("annotator", ""),
        player_name=texts.get("player_name", ""),
        opponent_name=texts.get("opponent_name", ""),
        scope=texts.get("scope", ""),
        goal=texts.get("goal", ""),
        context=texts.get("context", ""),
        comments=texts.get("comments", ""),
    )

    rating = parse_rating(texts.get("rating", ""))
    if rating is None:
        raise AnswerError(
            "Rating: a whole number between %d and %d is "
            "expected, or nothing." % (MIN_RATING, MAX_RATING)
        )
    answers.rating = rating

    usual = parse_time_control(texts.get("usual_time_control", ""))
    if usual is None:
        raise AnswerError(
            "Usual time control: form not recognized. "
            "Examples: 15+10, 14 days, 10 moves in 50 days."
        )
    answers.usual_time_control = usual

    if texts.get("game_time_control"):
        played = parse_time_control(texts["game_time_control"])
        if played is None:
            raise AnswerError(
                "Time control of the game: form not "
                "recognized. Examples: 15+10, 14 days, "
                "10 moves in 50 days."
            )
        answers.game_time_control = played

    choice = texts.get("side", "").casefold()
    if choice in ("w", "white"):
        answers.side = "White"
    elif choice in ("b", "black"):
        answers.side = "Black"
    elif choice:
        raise AnswerError("Side: White or Black is expected, or nothing.")

    # The code is looked up, never copied: what reaches the prompt is a
    # name written in this file, whatever the request carried.
    code = texts.get("language", "").casefold()
    if code:
        if code not in LANGUAGES:
            raise AnswerError(
                "Language: one of the languages of the list is expected."
            )
        answers.language = LANGUAGES[code]

    # Same rule for the other choices: a code of the list, or nothing.
    for name, codes in CHOICES.items():
        code = texts.get(name, "").casefold()
        if code:
            if code not in codes:
                raise AnswerError(
                    "%s: one of the choices of the list is expected."
                    % ANSWER_FIELDS[name]
                )
            setattr(answers, name, code)
    return answers


def complete_headers(game: chess.pgn.Game, answers: Answers) -> dict:
    """
    Gets the player's side from the White and Black tags, or from the
    answers.

    Only empty tags or tags set to "?" are filled in: the first username,
    or failing that the player name given, for the player's side; the
    opponent's name given for the other one, also when the side was read
    in the tags. A name already present is never replaced. Returns the
    side ("White", "Black" or None), the origin of the information and
    the list of modified tags.

    The side found in the tags wins over the one declared: the declared
    side only serves when no tag, or both, carry a username.
    """
    me_white = is_username(game.headers.get("White", "?"), answers.usernames)
    me_black = is_username(game.headers.get("Black", "?"), answers.usernames)
    if me_white != me_black:
        # The tag of the player is there, since it gave the side; that of
        # the opponent may be empty, and the player was asked for it.
        modified = []
        other = "Black" if me_white else "White"
        if game.headers.get(other, "?").strip() in ("", "?"):
            name = answers.opponent_name
            if name and name != "?":
                game.headers[other] = name
                modified.append(other)
        return {
            "side": "White" if me_white else "Black",
            "origin": "deduced from the headers",
            "modified_tags": modified,
        }

    # No username found, or both: only the player can decide.
    side = answers.side
    if side is None:
        return {"side": None, "origin": "not declared", "modified_tags": []}

    modified = []
    mine, other = ("White", "Black") if side == "White" else ("Black", "White")
    if game.headers.get(mine, "?").strip() in ("", "?"):
        name = (
            answers.usernames[0] if answers.usernames else answers.player_name
        )
        if name and name != "?":
            game.headers[mine] = name
            modified.append(mine)
    if game.headers.get(other, "?").strip() in ("", "?"):
        name = answers.opponent_name
        if name and name != "?":
            game.headers[other] = name
            modified.append(other)
    return {"side": side, "origin": "declared", "modified_tags": modified}


def build_context(game: chess.pgn.Game, side: dict, answers: Answers) -> str:
    """
    Writes the text of context.md: the side, the time control of the
    game, then the four context questions.

    The TimeControl tag wins when it gives the time control: it is
    quoted, then translated when its form is a common one. Otherwise the
    time control given for the game is written, or failing that the usual
    one of the player.

    "(default)" marks an answer left empty, or equal to the default: the
    analyst thus tells a choice of the player from a default value.
    """
    lines = [
        (
            "The player's answers to the startup questions, asked by "
            'the script before the collection. "(default)" marks '
            "an answer confirmed with Enter."
        ),
        "",
    ]
    if side.get("side"):
        lines.append(
            "- Player's side: %s, %s" % (side["side"], side["origin"])
        )
    else:
        lines.append("- Player's side: unknown, not declared")

    # "-" is the value that TimeControl sometimes takes for a correspondence
    # game: it does not tell the real time control, so the answer is used.
    control = game.headers.get("TimeControl", "?").strip()
    if control not in ("", "?", "-"):
        # "600+5" reads badly: ten minutes, or six hundred? The tag is
        # quoted as it is, then translated when its form allows it.
        read = time_control_from_tag(control)
        lines.append(
            "- Time control: TimeControl tag `%s`%s"
            % (
                control,
                ", that is %s" % describe_time_control(read) if read else "",
            )
        )
    else:
        given = answers.game_time_control
        lines.append(
            "- Time control: %s%s"
            % (
                describe_time_control(
                    answers.usual_time_control if given is None else given
                ),
                " (default)" if given is None else "",
            )
        )
    for (label, value), field in zip(CONTEXT_QUESTIONS, CONTEXT_FIELDS):
        answer = getattr(answers, field) or value
        lines.append(
            "- %s: %s%s"
            % (label, answer, " (default)" if answer == value else "")
        )
    return "\n".join(lines) + "\n"
