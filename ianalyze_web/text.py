from __future__ import annotations

import codecs
import contextlib
import os
import pathlib
import re

from .progress import log


def is_regular_file(candidate: pathlib.Path) -> bool:
    """
    True if the path names a file, false in every other case.

    Path.is_file() returns false for a missing file, but lets other system
    errors through: name too long, forbidden directory. Text pasted by
    mistake instead of a file name thus ended in an unexpected error.
    Here, what the system refuses to look at is not a readable file, and
    the usual message follows.
    """
    try:
        return candidate.is_file()
    except OSError:
        return False


#: Control characters removed from a text before display: C0 set except
#: tab and line feed, DEL, then C1 set. An escape sequence coming from a
#: PGN or from a file name must never reach your terminal.
RE_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")

#: Separators that a value fitting on one line must not contain: tabs,
#: line ends, Unicode line and paragraph separators. They become a
#: space.
RE_VALUE_WHITESPACE = re.compile(r"[\t\n\x0b\x0c\r\x85\u2028\u2029]")

#: Lone surrogates, traces of bytes that the expected encoding could not
#: decode (file name, keyboard input).
RE_SURROGATES = re.compile(r"[\ud800-\udfff]")


def clean_value(text: str) -> str:
    """
    Cleans a short value before writing or displaying it: player name,
    Event or Site tag, answer to a question.

    Separators become a space, lone surrogates U+FFFD, and the other
    control characters as well as the byte order mark are removed. A sound
    value comes out unchanged.
    """
    text = RE_VALUE_WHITESPACE.sub(" ", text)
    text = RE_SURROGATES.sub("\ufffd", text)
    return RE_CONTROLS.sub("", text).replace("\ufeff", "")


def redact(text: str, token: str | None) -> str:
    """
    Removes every occurrence of the token from a string before display.

    No message and no exception is supposed to contain the token, but you
    want to take no risk with a traceback that may end up in a bug report.
    """
    if token:
        text = text.replace(token, "<TOKEN-REDACTED>")
    return text


#: Byte order marks recognized at the start of a file. Those of UTF-32
#: come first: the little-endian UTF-32 mark starts with the
#: little-endian UTF-16 one.
WIDE_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)

#: Bytes examined to recognize UTF-16 or UTF-32 without a byte order
#: mark.
UTF16_SAMPLE = 4096

#: Invalid bytes tolerated, per correctly encoded non-ASCII character,
#: for a text to still be held as damaged UTF-8.
UTF8_TOLERANCE = 4

#: Remark of decode_bytes when a UTF-16 or UTF-32 text holds bytes
#: that form no character, %s being the codec. The reading of the PGN
#: looks for it: in these encodings, a single byte lost shifts the whole
#: text that follows.
SEQUENCES_REMARK = "invalid %s sequences replaced by U+FFFD"


def utf16_without_bom(raw: bytes) -> str | None:
    """
    Recognizes a UTF-16 text that has no byte order mark.

    A mostly ASCII text encoded in UTF-16 carries a null byte in every
    other position: at odd positions in little-endian, at even positions
    in big-endian. Returns the name of the codec, or None if the pattern
    does not appear.
    """
    sample = raw[:UTF16_SAMPLE]
    even, odd = sample[0::2], sample[1::2]
    if len(odd) < 2:
        return None
    even_nulls, odd_nulls = even.count(0), odd.count(0)
    if odd_nulls > 0.4 * len(odd) and even_nulls < 0.05 * len(even):
        return "utf-16-le"
    if even_nulls > 0.4 * len(even) and odd_nulls < 0.05 * len(odd):
        return "utf-16-be"
    return None


def utf32_without_bom(raw: bytes) -> str | None:
    """
    Recognizes a UTF-32 text that has no byte order mark.

    Each character takes four bytes, and the two high ones are null for
    any character up to U+FFFF: at positions 2 and 3 of each group in
    little-endian, at positions 0 and 1 in big-endian, while the low byte
    is almost never null. Without this test, such a text passed for
    cp1252 once its null bytes were removed, losing every character
    beyond latin-1. Returns the name of the codec, or None.
    """
    sample = raw[:UTF16_SAMPLE]
    groups = len(sample) // 4
    if groups < 2:
        return None
    nulls = [sample[k : 4 * groups : 4].count(0) / groups for k in range(4)]
    if nulls[2] > 0.9 and nulls[3] > 0.9 and nulls[0] < 0.05:
        return "utf-32-le"
    if nulls[0] > 0.9 and nulls[1] > 0.9 and nulls[3] < 0.05:
        return "utf-32-be"
    return None


def decode_bytes(raw: bytes) -> tuple[str, str, list[str]]:
    """
    Decodes the content of a text file without ever raising an exception.

    Order of the attempts: byte order mark (UTF-8, UTF-16, UTF-32), UTF-16
    without a mark, strict UTF-8, then fallback on cp1252 and finally on
    latin-1, which accepts any byte. A text plainly in UTF-8 but damaged
    by a few invalid bytes stays decoded as UTF-8, those bytes becoming
    U+FFFD: switching it to cp1252 would damage all its accents to save a
    few of them. The criterion: at least one correctly encoded non-ASCII
    character, and at most UTF8_TOLERANCE invalid bytes for each of them.
    A latin-1 text does not meet it, its accented letters being almost all
    invalid in UTF-8.

    CRLF and CR line ends are turned into LF, and the control characters
    are removed, NUL included; vertical tab and form feed become a space.

    Returns the text, the name of the encoding chosen and the list of the
    remarks to report, empty for a UTF-8 file without a flaw.
    """
    remarks: list[str] = []
    text: str | None = None
    encoding = "utf-8"

    if raw.startswith(codecs.BOM_UTF8):
        # The mark is removed, the rest follows the normal path: it does not
        # guarantee that what follows is valid UTF-8.
        raw = raw[len(codecs.BOM_UTF8) :]
        remarks.append("UTF-8 byte order mark (BOM) removed")
    else:
        wide = None
        for mark, codec in WIDE_BOMS:
            if raw.startswith(mark):
                raw = raw[len(mark) :]
                wide = codec
                remarks.append(
                    "byte order mark (BOM) detected, encoding used: %s" % codec
                )
                break
        if wide is None:
            wide = utf32_without_bom(raw)
            if wide is not None:
                remarks.append(
                    "three null bytes out of four and no byte "
                    "order mark, encoding used: %s" % wide
                )
        if wide is None:
            wide = utf16_without_bom(raw)
            if wide is not None:
                remarks.append(
                    "one null byte out of two and no byte "
                    "order mark, encoding used: %s" % wide
                )
        if wide is not None:
            encoding = wide
            try:
                text = raw.decode(wide)
            except UnicodeDecodeError:
                text = raw.decode(wide, errors="replace")
                remarks.append(SEQUENCES_REMARK % wide)

    if text is None:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            trial = raw.decode("utf-8", errors="replace")
            invalid = trial.count("\ufffd")
            valid = sum(1 for c in trial if ord(c) > 127) - invalid
            if valid > 0 and invalid <= UTF8_TOLERANCE * valid:
                text = trial
                remarks.append(
                    "damaged UTF-8, %d invalid byte(s) "
                    "replaced by U+FFFD, encoding used: "
                    "utf-8" % invalid
                )
            else:
                try:
                    text = raw.decode("cp1252")
                    encoding = "cp1252"
                except UnicodeDecodeError:
                    text = raw.decode("latin-1")
                    encoding = "latin-1"
                remarks.append(
                    "the content is not UTF-8, encoding used: %s" % encoding
                )

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    controls = RE_CONTROLS.findall(text)
    if controls:
        text = RE_CONTROLS.sub(
            lambda m: " " if m.group() in "\x0b\x0c" else "", text
        )
        remarks.append(
            "%d control character(s) removed, %d of them NUL"
            % (len(controls), controls.count("\x00"))
        )
    return text, encoding, remarks


def read_text_file(
    path: pathlib.Path, role: str
) -> tuple[str, str, list[str]]:
    """
    Reads a text file whatever its encoding, and reports what departs from
    UTF-8 with a "Warning" line in the log.

    Returns the text, the encoding chosen and the remarks, like
    decode_bytes. Only an error accessing the file stops the script.
    """
    try:
        raw = path.read_bytes()
    except OSError as err:
        raise SystemExit("Cannot read (%s): %s" % (role, err)) from err
    text, encoding, remarks = decode_bytes(raw)
    for remark in remarks:
        log("Warning, %s: %s." % (role, remark))
    return text, encoding, remarks


def read_text(path: pathlib.Path, role: str) -> str:
    """
    Reads a text file, with a clear message on failure.

    The encoding is detected by read_text_file; this short form is
    used when only the text matters, for the instructions for example.
    """
    return read_text_file(path, role)[0]


def write_text(path: pathlib.Path, text: str) -> None:
    """
    Writes a text file in UTF-8, whatever the locale.

    A character that cannot be encoded in UTF-8, a lone surrogate coming
    from a badly encoded file name or input for example, is replaced by
    "?" instead of raising UnicodeEncodeError in the middle of the
    collection. Line ends stay LF on every platform. Access errors
    (OSError) go up to the caller.

    The writing goes through a neighboring file, ".<name>.partial", renamed
    once complete: an interruption (Ctrl-C) or an error along the way
    never leaves a truncated file under its final name. The file that
    already existed, if there was one, then stays intact, and the partial
    file is removed.
    """
    partial = path.with_name(".%s.partial" % path.name)
    try:
        with partial.open(
            "w", encoding="utf-8", errors="replace", newline="\n"
        ) as f:
            f.write(text)
        partial.replace(path)
    except BaseException:
        # BaseException and not Exception: KeyboardInterrupt must also trigger
        # the cleanup, before going up unchanged.
        with contextlib.suppress(OSError):
            partial.unlink()
        raise


def mask_home(value: str) -> str:
    """
    Writes a path under the home folder with "~", as the shell does: the
    name of that folder, the login of the user most often, does not go to
    the LLM with the archive. Any other value is returned as it is. A home
    folder reduced to "/" is not masked, every path would start with it.
    """
    home = os.path.expanduser("~").rstrip(os.sep)
    if home and (value == home or value.startswith(home + os.sep)):
        return "~" + value[len(home) :]
    return value


def plural(number: int, word: str) -> str:
    """ "1 day", "14 days", "0 days": the number, then the word, plural
    unless the number is 1."""
    return "%d %s%s" % (number, word, "s" if number != 1 else "")


def ordinal(number: int) -> str:
    """
    English ordinal of a rank: "1st", "2nd", "3rd", "4th", then "11th",
    "12th" and "13th", but "21st", "22nd", "23rd" and "101st". A list
    followed by a single suffix, as French allows ("1er", then "2e" and
    beyond), would write "21th" in English: the rule follows the last
    two digits.
    """
    if 11 <= number % 100 <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return "%d%s" % (number, suffix)
