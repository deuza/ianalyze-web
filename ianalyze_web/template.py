from __future__ import annotations

import pathlib
import re

from .text import is_regular_file, read_text

#: Template of the analysis prompt, in templates/, and suffix of the
#: prompt written next to the archive.
PROMPT_TEMPLATE = "prompt-template.txt"
PROMPT_SUFFIX = ".prompt.txt"

#: Template of the short prompt, the prompt-only route: a few instructions, the
#: game and the engine evaluations, to be pasted alone, without an
#: attachment.
PROMPT_ONLY_TEMPLATE = "prompt-only-template.txt"

#: Value through which a template places the game. On the prompt-only route, a
#: template that did not place it would give nothing to analyze.
PROMPT_GAME_MARKER = "{{GAME_PGN}}"

#: Markers of the template. A line starting with PROMPT_DIRECTIVE is a
#: directive, never copied; a value is written between double braces.
PROMPT_DIRECTIVE = "#!"
RE_TEMPLATE_VALUE = re.compile(r"\{\{([A-Za-z_]+)\}\}")

#: Conditions known to an "if" directive, and replaceable values. A name
#: missing from these lists stops the script before the collection.
PROMPT_CONDITIONS = (
    "EXPLORER",
    "LICHESS_DATABASE",
    "SIDE_KNOWN",
    "USERNAME_KNOWN",
    "RESULT_CONTRADICTED",
    "INSTRUCTIONS_GIVEN",
    "OPENING_KNOWN",
    "PARTIAL_COVERAGE",
    "NULL_MOVE",
    "FEW_WEAK_MOVES",
    "NO_WEAK_MOVE",
    "OTHER_LANGUAGE",
    "FORMALITY_CHOSEN",
    "LIGHT_COMMENTARY",
    "DETAILED_COMMENTARY",
    "DIRECT_TONE",
)
PROMPT_VALUES = (
    "VERSION",
    "REPOSITORY",
    "ARCHIVE",
    "USERNAMES",
    "SIDE",
    "RATING",
    "TIME_CONTROL",
    "ANNOTATOR",
    "DATABASE",
    "INACCURACY_THRESHOLD",
    "MISTAKE_THRESHOLD",
    "BLUNDER_THRESHOLD",
    "DEPTH",
    "MULTIPV",
    "GAME_PGN",
    "ENGINE_TABLE",
    "RESULT_ALERT",
    "PLAYER_INSTRUCTIONS",
    "OPENING",
    "PLIES",
    "PLIES_EVALUATED",
    "PLAYER_WEAK_MOVES",
    "FENCE",
    "LANGUAGE",
    "FORMALITY",
    "COMMENTED_MOVES",
    "OPENING_COMMENTED_MOVES",
    "TONE",
)

#: Number of errors that the short prompt asks for in its review. When
#: the engine table marks fewer of them for the player, the prompt gives
#: their real number: an LLM asked for three makes one up.
REPORT_ERRORS = 3


def read_directive(line: str) -> list[str] | None:
    """Words of a directive line, or None for an ordinary line."""
    line = line.strip()
    if not line.startswith(PROMPT_DIRECTIVE):
        return None
    return line[len(PROMPT_DIRECTIVE) :].split()


def render_template(
    text: str, conditions: dict[str, bool], values: dict[str, str], source: str
) -> str:
    """
    Derives a prompt from the template: applies the directives, replaces
    the values.

    The whole template is checked, discarded passages included: an
    unknown directive, an "if" never closed, a condition or a value that
    the script does not know stop the script with the line number. The
    extra blank lines left by a removed passage are tightened.
    """

    def error(num: int, message: str) -> SystemExit:
        return SystemExit(
            "Prompt template %s, line %d: %s" % (source, num, message)
        )

    exit_info: list[str] = []
    # Stack of the open "if": the line of the "if", the value of its
    # condition, and whether an "else" has already been met.
    stack: list[tuple[int, bool, bool]] = []
    for num, line in enumerate(text.split("\n"), start=1):
        words = read_directive(line)
        if words is None:
            for name in RE_TEMPLATE_VALUE.findall(line):
                if name not in PROMPT_VALUES:
                    raise error(
                        num,
                        "unknown value {{%s}}, accepted "
                        "values: %s" % (name, ", ".join(PROMPT_VALUES)),
                    )
            # Double braces that remain once the recognized markers
            # are removed: a badly written marker, {{ NIVEAU }} or
            # {{CAMP1}}, which would go as it is into the prompt.
            rest = RE_TEMPLATE_VALUE.sub("", line)
            if "{{" in rest or "}}" in rest:
                raise error(
                    num,
                    "badly formed marker, expected form: "
                    "{{NAME}}, in capitals and without spaces",
                )
            if all(truth for _, truth, _ in stack):
                exit_info.append(
                    RE_TEMPLATE_VALUE.sub(
                        lambda m: values[m.group(1)], line
                    ).rstrip()
                )
            continue
        if not words or words[0] == "note":
            continue
        if words[0] == "if":
            negation = len(words) == 3 and words[1] == "not"
            if len(words) != (3 if negation else 2):
                raise error(
                    num, 'expected form: "if CONDITION" or "if not CONDITION"'
                )
            if words[-1] not in PROMPT_CONDITIONS:
                raise error(
                    num,
                    "unknown condition %s, accepted "
                    "conditions: %s"
                    % (words[-1], ", ".join(PROMPT_CONDITIONS)),
                )
            stack.append((num, conditions[words[-1]] != negation, False))
        elif words == ["else"]:
            if not stack or stack[-1][2]:
                raise error(num, '"else" without an open "if", or repeated')
            stack[-1] = (stack[-1][0], not stack[-1][1], True)
        elif words == ["end"]:
            if not stack:
                raise error(num, '"end" without an open "if"')
            stack.pop()
        else:
            raise error(
                num,
                'unknown directive "%s", accepted '
                "directives: if, else, end, note" % " ".join(words),
            )
    if stack:
        raise error(stack[-1][0], 'this "if" is never closed by "end"')

    # Blank lines: at most one in a row, none at the start or at the end.
    tightened: list[str] = []
    for line in exit_info:
        if line or (tightened and tightened[-1]):
            tightened.append(line)
    return "\n".join(tightened).strip("\n") + "\n"


def text_lines(template: str) -> list[str]:
    """Template lines bound for the prompt: neither blank nor directives."""
    return [
        line
        for line in template.split("\n")
        if line.strip() and not line.lstrip().startswith("#!")
    ]


def check_template(text: str, source: str) -> None:
    """
    Checks the template before the collection, to fail early: an unknown
    marker must not show up after ten minutes of engine. The rendering is
    a dry run, its result is not kept.
    """
    render_template(
        text,
        dict.fromkeys(PROMPT_CONDITIONS, False),
        dict.fromkeys(PROMPT_VALUES, ""),
        source,
    )
    # An empty template, or one made only of directives, would give a prompt
    # without a single line, announced as written.
    if not text_lines(text):
        raise SystemExit(
            "Prompt template %s: it contains no line of text." % source
        )


def template_path(prompt_only: bool = False) -> pathlib.Path:
    """
    Path of the prompt template, in the templates/ folder of the package:
    the short one on the prompt-only route, the full one otherwise.
    """
    name = PROMPT_ONLY_TEMPLATE if prompt_only else PROMPT_TEMPLATE
    return pathlib.Path(__file__).resolve().parent / "templates" / name


def read_template(path: pathlib.Path) -> str:
    """Reads a prompt template, or stops if it is missing."""
    if not is_regular_file(path):
        raise SystemExit("Prompt template not found: %s" % path)
    return read_text(path, "prompt template")
