from __future__ import annotations

import re

from .text import plural

#: Label of an unknown time control, when neither the TimeControl tag
#: nor the player give it.
DEFAULT_TIME_CONTROL = "unspecified"

#: Lichess time control categories, from the slowest to the fastest, each
#: with the estimated duration, in seconds, from which it applies. The
#: estimated duration of a game is the initial time plus ESTIMATED_MOVES
#: times the increment. Bounds and formula taken from the Lichess source
#: (scalachess: Speed.scala and Clock.scala). Beyond six hours, Lichess
#: speaks of correspondence; a time control entered as real time stays
#: "classical" here.
SPEED_CATEGORIES = (
    (1500, "classical"),
    (480, "rapid"),
    (180, "blitz"),
    (30, "bullet"),
    (0, "ultrabullet"),
)
ESTIMATED_MOVES = 40

#: Time control forms accepted from the player: "15+10", minutes per
#: player then increment in seconds, the Lichess way, and "14 days" for
#: correspondence. The other values of UNKNOWN_TIME_CONTROLS denote an
#: unknown time control.
RE_TC_REAL = re.compile(r"([0-9]{1,5})\s*\+\s*([0-9]{1,5})")
RE_TC_DAYS = re.compile(r"([0-9]{1,4})\s*(?:d|day|days)")

#: Correspondence by period: "10 moves in 50 days". This is the
#: so-called standard ICCF time control, the time saved over a period
#: being carried over to the next one.
RE_TC_PERIOD = re.compile(
    r"([0-9]{1,3})\s*moves?\s*in\s*([0-9]{1,4})\s*(?:d|day|days)"
)

#: Correspondence with a clock: "5 days + 36 hours", followed if need be
#: by ", maximum 20 days" and by ", bank 50 days". A clock is given at
#: the start, an increment is added to it at each move, a maximum may cap
#: it, and a bank may exist beside it, which the player draws from at
#: will. chess-mail.com is its simple form (5 days, 36 hours per move,
#: maximum of 20 days), the ICCF Triple Block its full form (50 days, an
#: increment in days, maximum of 50 days, bank of 50 or 75 days). The
#: increment carries its unit, hours or days: a day and a half cannot be
#: written in whole days.
RE_TC_CLOCK = re.compile(
    r"([0-9]{1,4})\s*(?:d|day|days)\s*\+\s*([0-9]{1,4})\s*"
    r"(h|hour|hours|d|day|days)"
    r"(?:\s*,?\s*maximum\s*([0-9]{1,4})\s*(?:d|day|days))?"
    r"(?:\s*,?\s*bank\s*([0-9]{1,4})\s*(?:d|day|days))?"
)
UNKNOWN_TIME_CONTROLS = ("", "?", "unknown", "unspecified")

#: TimeControl tag of the PGN standard, in its two most common forms:
#: "600+5", seconds then increment, and "300", time only.
RE_TIMECONTROL = re.compile(r"([0-9]{1,6})(?:\+([0-9]{1,5}))?")

#: Unknown time control, fallback value.
UNKNOWN_TIME_CONTROL = {"type": "unknown"}


def parse_time_control(text: str) -> dict | None:
    """
    Reads a time control as the player writes it.

    Returns None if the text has none of the accepted forms, "0+0"
    included: a game with neither time nor increment does not exist.
    """
    text = text.strip().casefold()
    if text in UNKNOWN_TIME_CONTROLS:
        return dict(UNKNOWN_TIME_CONTROL)
    found = RE_TC_REAL.fullmatch(text)
    if found:
        minutes, increment = int(found.group(1)), int(found.group(2))
        if minutes == 0 and increment == 0:
            return None
        return {
            "type": "real",
            "initial": 60 * minutes,
            "increment": increment,
        }
    found = RE_TC_DAYS.fullmatch(text)
    if found and int(found.group(1)) >= 1:
        return {"type": "correspondence", "days": int(found.group(1))}
    found = RE_TC_PERIOD.fullmatch(text)
    if found and int(found.group(1)) >= 1 and int(found.group(2)) >= 1:
        return {
            "type": "correspondence",
            "moves": int(found.group(1)),
            "period": int(found.group(2)),
        }
    found = RE_TC_CLOCK.fullmatch(text)
    if found:
        return clock_time_control(
            int(found.group(1)),
            increment_hours(int(found.group(2)), found.group(3)),
            int(found.group(4) or 0),
            int(found.group(5) or 0),
        )
    return None


def increment_hours(number: int, unit: str) -> int:
    """Increment in hours, from a number and its unit, h or d."""
    return number * 24 if unit.startswith("d") else number


def increment_duration(hours: int) -> str:
    """ "36 hours", or "3 days" when the count falls exactly in days."""
    if hours and hours % 24 == 0:
        return plural(hours // 24, "day")
    return plural(hours, "hour")


def clock_time_control(
    clock: int, increment: int, maximum: int, bank: int = 0
) -> dict | None:
    """
    Correspondence time control with a clock, or None if it is
    inconsistent: neither clock nor increment, or a maximum below the
    starting clock. `increment` is in hours, the other durations in days.
    A zero maximum or bank means that there is none.
    """
    if clock == 0 and increment == 0:
        return None
    if maximum and maximum < max(clock, 1):
        return None
    return {
        "type": "correspondence",
        "clock": clock,
        "increment": increment,
        "maximum": maximum,
        "bank": bank,
    }


def time_control_from_tag(control: str) -> dict | None:
    """
    Reads a TimeControl tag of the form "600+5" or "300", in seconds.

    The other forms of the standard (moves per period, hourglass) and the
    free values give None: the tag is then quoted as it is.
    """
    found = RE_TIMECONTROL.fullmatch(control.strip())
    if not found:
        return None
    initial, increment = int(found.group(1)), int(found.group(2) or 0)
    if initial == 0 and increment == 0:
        return None
    return {"type": "real", "initial": initial, "increment": increment}


def speed_category(initial: int, increment: int) -> str:
    """Lichess category of a real-time time control (SPEED_CATEGORIES)."""
    estimated = initial + ESTIMATED_MOVES * increment
    # The last threshold is 0: one of them always matches.
    return next(
        name for threshold, name in SPEED_CATEGORIES if estimated >= threshold
    )


def describe_time_control(time_control: dict) -> str:
    """
    Sentence describing a time control, as it goes into context.md:
    "rapid, 15 minutes + 10 seconds per move", "blitz, 5 minutes
    without increment", "correspondence, 14 days per move",
    "correspondence, 10 moves in 50 days", "correspondence, clock of
    5 days + 36 hours per move, maximum of 20 days", or "unspecified".
    """
    if time_control["type"] == "correspondence" and "clock" in time_control:
        sentence = "correspondence, clock of %s + %s per move" % (
            plural(time_control["clock"], "day"),
            increment_duration(time_control["increment"]),
        )
        if time_control["maximum"]:
            sentence += ", maximum of %s" % plural(
                time_control["maximum"], "day"
            )
        if time_control["bank"]:
            sentence += ", bank of %s" % plural(time_control["bank"], "day")
        return sentence
    if time_control["type"] == "correspondence" and "moves" in time_control:
        return "correspondence, %s in %s" % (
            plural(time_control["moves"], "move"),
            plural(time_control["period"], "day"),
        )
    if time_control["type"] == "correspondence":
        return "correspondence, %s per move" % plural(
            time_control["days"], "day"
        )
    if time_control["type"] != "real":
        return DEFAULT_TIME_CONTROL
    minutes, seconds = divmod(time_control["initial"], 60)
    duration = []
    if minutes or not seconds:
        duration.append(plural(minutes, "minute"))
    if seconds:
        duration.append(plural(seconds, "second"))
    increment = (
        " + %s per move" % plural(time_control["increment"], "second")
        if time_control["increment"]
        else " without increment"
    )
    return "%s, %s%s" % (
        speed_category(time_control["initial"], time_control["increment"]),
        " ".join(duration),
        increment,
    )
