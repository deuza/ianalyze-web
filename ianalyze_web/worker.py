"""
The worker: one analysis at a time, and nothing left behind.

The web front never runs the engine and never reads the token. It drops
a request in the exchange directory, and reads the state that the worker
writes there. The worker is the long-lived process between the two: it
takes the request, runs the collection in a process of its own, watches
over it, and erases everything once the result is fetched or the player
is gone.

Exchange directory, /run/ianalyze-web by default:

    worker.lock            lock held as long as the worker lives
    incoming/              the only place the front writes in
        request.json       the single slot: the request being served
        beat.<id>          heartbeat, touched each time the page asks
                           for the state
        done.<id>          the page holds the result
        gone.<id>          the page says it is leaving, whatever the
                           state of its analysis
        back.<id>          the page says it is back, after a reload
    jobs/<id>/             what the front reads
        state.json         progress, then outcome
        *.zip, *.prompt.txt
    work/<id>/             input and outcome of the collection, for the
                           worker alone

The slot is what makes the machine serve one game at a time. The front
writes its request under a temporary name, then links it to
request.json: the link fails if the slot is taken, and the player is told
to try again. The worker leaves request.json in place until the
collection ends: there is no queue.

An identifier is 32 hexadecimal digits drawn by the front. It is the
only key to the state and to the result.

Nothing of a game goes to standard error, which a service sends to the
journal: neither a move, nor a name, nor an identifier, nor an address.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import fcntl
import json
import os
import pathlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from collections.abc import Callable

from .config import Config
from .text import RE_CONTROLS, write_text

#: Form of an identifier.
RE_ID = re.compile(r"[0-9a-f]{32}")

#: Form of the two files that a collection leaves.
RE_ARCHIVE = re.compile(r"analysis-[A-Za-z0-9]+-[0-9]{8}-[0-9]{6}\.zip")
RE_PROMPT = re.compile(r"analysis-[A-Za-z0-9]+-[0-9]{8}-[0-9]{6}\.prompt\.txt")

#: Keys accepted in a request. Anything else refuses it.
REQUEST_KEYS = frozenset(
    ("id", "ip", "pgn_base64", "source", "prompt_only", "answers")
)

#: Room left in a request beside the PGN: the answers, thirteen fields of
#: 255 characters at most, and the keys.
REQUEST_MARGIN = 65536

#: Longest message of a refusal passed on to the player.
MESSAGE_MAX = 2000

#: What a visitor reads when a game cannot be fetched from Lichess for
#: now: the pasted PGN always works.
REFUSAL_RESTING = (
    "Lichess asked this server to slow down: no game can be fetched from "
    "it for a while. Paste the PGN of the game instead."
)
REFUSAL_TOO_SOON = (
    "A game was fetched from Lichess a moment ago. Try again in a few "
    "seconds, or paste the PGN of the game."
)

#: Seconds after a mark of departure during which a heartbeat is not
#: taken for a page that came back: it was asked before the page left.
LEAVE_MARGIN = 1.0

#: Largest outcome read from a collection. The collection bounds what it
#: writes; this bound holds whatever it does.
OUTCOME_MAX = 65536

#: Bound of the game set by the front (IAW_PGN_BYTES_MAX in
#: www/lib/exchange.php). The request is read up to there even when
#: max_pgn_bytes is smaller: a game the front let through then reaches
#: the collection, whose refusal comes back to the player, instead of
#: being dropped here without a word.
FRONT_PGN_MAX = 200000

#: Seconds between two cleanups of the incoming directory, and age from
#: which a file that belongs to no analysis is removed from it.
CLEANUP_PERIOD = 30
STRAY_AGE = 60

#: Modes of the directories. The group is that of the worker, which the
#: user of the web server joins: it writes in incoming/ only, where the
#: setgid bit gives its files the group of the worker.
MODE_INCOMING = 0o2770
MODE_JOBS = 0o750
MODE_WORK = 0o700

#: Exit codes of "python3 -m ianalyze_web collect", which imports them
#: from here: 0 done, 3 the request of the player is refused, 4 a failure
#: of the server, 143 interrupted by SIGTERM.
EXIT_DONE = 0
EXIT_REFUSED = 3
EXIT_FAILED = 4
EXIT_INTERRUPTED = 143


def note(message: str) -> None:
    """
    Writes a line for the administrator on standard error, hence in the
    journal of the service. Never anything of a game.
    """
    sys.stderr.write(RE_CONTROLS.sub("", message) + "\n")
    sys.stderr.flush()


class BadRequest(Exception):
    """The request in the slot cannot be served; the reason is for the
    administrator."""


class Job:
    """An analysis: running, or finished and waiting to be fetched."""

    def __init__(self, identifier: str, address: str, folder: pathlib.Path):
        #: Identifier drawn by the front.
        self.identifier = identifier
        #: Address of the player, kept in memory only.
        self.address = address
        #: jobs/<id>, read by the front.
        self.folder = folder
        #: The collection, while it runs.
        self.process: subprocess.Popen | None = None
        #: File that receives the outcome of the collection.
        self.outcome: pathlib.Path | None = None
        #: Start, on the monotonic clock.
        self.started = time.monotonic()
        #: Last news of the page, on the monotonic clock: the start, then
        #: each round where the date of its heartbeat was seen to change.
        self.news_at = self.started
        #: Date of the heartbeat file at the last round, None without one.
        self.beat_stamp: float | None = None
        #: Date of the mark of departure at the last round, None without
        #: one, and the round where that date was first seen.
        self.gone_stamp: float | None = None
        self.gone_at = 0.0
        #: End of the collection, on the monotonic clock.
        self.finished = 0.0


class Worker:
    """
    Serves the requests of an exchange directory, one at a time.

    step() does one round: watch the collection under way, take a
    request if none is, erase the results that are held, left or
    expired. run() repeats it until asked to stop, close() stops the
    collection and erases everything.
    """

    def __init__(
        self,
        config: Config,
        config_path: str | None = None,
        command: list[str] | None = None,
    ):
        self.config = config
        #: Settings file passed on to each collection.
        self.config_path = config_path
        #: Start of the command line of a collection. The tests replace
        #: it to point the collection at a fake explorer.
        self.command = command or [sys.executable, "-m", "ianalyze_web"]
        #: Where the standard error of a collection goes: None for that
        #: of the worker, hence the journal. It only carries the messages
        #: meant for the administrator.
        self.child_stderr: int | None = None
        self.base = pathlib.Path(config.exchange_dir)
        self.incoming = self.base / "incoming"
        self.jobs = self.base / "jobs"
        self.work = self.base / "work"
        self.slot = self.incoming / "request.json"
        #: The analysis under way, if any.
        self.current: Job | None = None
        #: The finished ones, waiting to be fetched, by identifier.
        self.waiting: dict[str, Job] = {}
        #: Monotonic time until which Lichess is left alone, after an
        #: HTTP 429: no explorer, and no game fetched from an address.
        self.rest_until = 0.0
        #: Monotonic time before which no other game is fetched from
        #: Lichess: two downloads are spaced like two requests to the
        #: explorer.
        self.next_download = 0.0
        # Far enough back for the first round to clean, whatever the
        # monotonic clock reads on a machine that has just started.
        self._last_cleanup = time.monotonic() - CLEANUP_PERIOD

        # The exchange directory itself may come from the service
        # manager, with its own mode: it is created if missing, and its
        # mode is left alone.
        for folder, mode in (
            (self.base, None),
            (self.incoming, MODE_INCOMING),
            (self.jobs, MODE_JOBS),
            (self.work, MODE_WORK),
        ):
            try:
                folder.mkdir(parents=True, exist_ok=True)
                if mode is not None:
                    folder.chmod(mode)
            except OSError as err:
                raise SystemExit(
                    "Cannot prepare the exchange directory %s: %s"
                    % (folder, err)
                ) from err

        # The lock is held by the process, not by the file: it goes away
        # with the worker, however it dies, and no stale lock file ever
        # has to be removed by hand.
        try:
            self._lock = os.open(
                self.base / "worker.lock", os.O_RDWR | os.O_CREAT, 0o600
            )
        except OSError as err:
            raise SystemExit(
                "Cannot open the lock of %s: %s" % (self.base, err)
            ) from err
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self._lock)
            raise SystemExit(
                "Another worker already serves %s." % self.base
            ) from None

        # What a previous worker left: nothing of it can be served, its
        # collections are gone with it.
        for folder in (self.incoming, self.jobs, self.work):
            self._empty(folder)

    # -- Files ------------------------------------------------------------

    @staticmethod
    def _empty(folder: pathlib.Path) -> None:
        """Removes everything a directory holds, the directory stays."""
        try:
            entries = list(folder.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                with contextlib.suppress(OSError):
                    entry.unlink()

    def _write_state(self, job: Job, **state: object) -> None:
        """Writes the state of an analysis, readable by the front."""
        file = job.folder / "state.json"
        write_text(file, json.dumps(state, ensure_ascii=False))
        file.chmod(0o640)

    def _purge(self, job: Job) -> None:
        """Erases everything an analysis left."""
        shutil.rmtree(job.folder, ignore_errors=True)
        shutil.rmtree(self.work / job.identifier, ignore_errors=True)
        for name in ("beat", "done", "gone", "back"):
            with contextlib.suppress(OSError):
                (self.incoming / ("%s.%s" % (name, job.identifier))).unlink()
        self.waiting.pop(job.identifier, None)

    def _free_slot(self) -> None:
        """Removes the request served: the next one can come in."""
        try:
            self.slot.unlink()
        except IsADirectoryError:
            # Not a request, and nothing the front writes: a directory
            # there would hold the slot until the worker is restarted.
            # It is moved aside first, which only takes the rights of
            # the worker on incoming/: what it holds may belong to
            # another user, and resist: the slot is free all the same,
            # and what resists stays aside under its other name.
            aside = self.incoming / ("refused.%d" % time.monotonic_ns())
            try:
                os.rename(self.slot, aside)
            except OSError:
                aside = self.slot
            shutil.rmtree(aside, ignore_errors=True)
        except OSError:
            pass

    # -- The request ------------------------------------------------------

    def _read_slot(self) -> bytes | None:
        """
        Content of the request in the slot, or None when it is empty.

        The file comes from another user: it is opened without following
        a symbolic link, it must be a regular file, and its size is
        bounded before anything is read.
        """
        largest = max(self.config.max_pgn_bytes, FRONT_PGN_MAX)
        limit = largest * 4 // 3 + REQUEST_MARGIN
        try:
            descriptor = os.open(
                self.slot, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            )
        except FileNotFoundError:
            return None
        except OSError as err:
            raise BadRequest("cannot be opened (%s)" % err.strerror) from err
        try:
            status = os.fstat(descriptor)
            if not stat.S_ISREG(status.st_mode):
                raise BadRequest("not a regular file")
            if status.st_size > limit:
                raise BadRequest("larger than %d bytes" % limit)
            with os.fdopen(descriptor, "rb", closefd=False) as file:
                return file.read(limit + 1)
        except OSError as err:
            raise BadRequest("cannot be read (%s)" % err.strerror) from err
        finally:
            os.close(descriptor)

    @staticmethod
    def _parse(raw: bytes) -> dict:
        """Checks a request and returns it; raises BadRequest."""
        try:
            request = json.loads(raw)
        except (ValueError, RecursionError) as err:
            raise BadRequest("not JSON") from err
        if not isinstance(request, dict):
            raise BadRequest("not an object")
        if set(request) - REQUEST_KEYS:
            raise BadRequest("unknown key")
        identifier = request.get("id")
        if not isinstance(identifier, str) or not RE_ID.fullmatch(identifier):
            raise BadRequest("identifier missing or badly formed")
        address = request.get("ip", "")
        if not isinstance(address, str) or len(address) > 64:
            raise BadRequest("address badly formed")
        if ("pgn_base64" in request) == ("source" in request):
            raise BadRequest("exactly one of pgn_base64 and source expected")
        for key in ("pgn_base64", "source"):
            if key in request and not isinstance(request[key], str):
                raise BadRequest("%s is not a text" % key)
        if not isinstance(request.get("prompt_only", False), bool):
            raise BadRequest("prompt_only is not true or false")
        if not isinstance(request.get("answers", {}), dict):
            raise BadRequest("answers is not an object")
        if "pgn_base64" in request:
            try:
                request["pgn"] = base64.b64decode(
                    request["pgn_base64"], validate=True
                )
            except (binascii.Error, ValueError) as err:
                raise BadRequest("pgn_base64 is not base64") from err
        return request

    def _take_request(self) -> None:
        """Looks at the slot and starts the analysis found there."""
        try:
            raw = self._read_slot()
            if raw is None:
                return
            request = self._parse(raw)
        except BadRequest as err:
            # Not a request of the front: the slot is freed, and nothing
            # is served.
            note("Request refused: %s." % err)
            self._free_slot()
            return
        self._start(request)

    # -- The collection ---------------------------------------------------

    def _start(self, request: dict) -> None:
        """Starts the collection of a checked request."""
        identifier = request["id"]
        # A previous analysis of the same identifier, or of the same
        # address, still waiting: the player has moved on.
        for job in list(self.waiting.values()):
            if job.identifier == identifier or (
                request.get("ip") and job.address == request["ip"]
            ):
                self._purge(job)

        job = Job(identifier, request.get("ip", ""), self.jobs / identifier)
        work = self.work / identifier
        try:
            job.folder.mkdir(mode=MODE_JOBS)
            job.folder.chmod(MODE_JOBS)
            if "source" in request:
                # Each game given by its address is a request to Lichess
                # made from this server, on the word of a visitor: none
                # while Lichess rests, and never two in a row.
                now = time.monotonic()
                wait = None
                if now < self.rest_until:
                    wait = REFUSAL_RESTING
                elif now < self.next_download:
                    wait = REFUSAL_TOO_SOON
                if wait is not None:
                    self._settle(job, status="refused", message=wait)
                    return
                self.next_download = now + self.config.pause
            work.mkdir(mode=MODE_WORK)
            work.chmod(MODE_WORK)
            child: dict = {
                "prompt_only": request.get("prompt_only", False),
                "answers": request.get("answers", {}),
            }
            if "pgn" in request:
                (work / "input.pgn").write_bytes(request["pgn"])
                child["pgn_file"] = str(work / "input.pgn")
            else:
                child["source"] = request["source"]
            write_text(work / "request.json", json.dumps(child))
            self._write_state(
                job,
                status="running",
                phase="starting",
                done=0,
                total=0,
                message="",
            )
            command = [*self.command, "collect"]
            if self.config_path is not None:
                command += ["--config", self.config_path]
            command += [
                "--request",
                str(work / "request.json"),
                "--output",
                str(job.folder),
                "--state",
                str(job.folder / "state.json"),
            ]
            if time.monotonic() < self.rest_until:
                command.append("--no-explorer")
            # The outcome goes to a file, not to a pipe: a pipe is only
            # read once the collection has ended, and a collection that
            # writes more than a pipe holds would wait for ever, and keep
            # the slot.
            job.outcome = work / "outcome.json"
            # A session of its own: the collection and its engine form a
            # process group that can be killed as a whole. The umask
            # leaves its files readable by the group, hence by the front.
            with open(job.outcome, "wb") as sink:
                job.process = subprocess.Popen(
                    command,
                    cwd=pathlib.Path(__file__).resolve().parent.parent,
                    stdin=subprocess.DEVNULL,
                    stdout=sink,
                    stderr=self.child_stderr,
                    start_new_session=True,
                    umask=0o027,
                )
        except OSError as err:
            # The reason without the path, which holds the identifier.
            note("Cannot start a collection: %s." % (err.strerror or "error"))
            self._fail(job)
            return
        self.current = job
        note("Collection started.")

    def _stop(self, job: Job) -> None:
        """
        Stops a collection: SIGTERM, which it handles by stopping its
        engine and removing its partial files, then, after stop_grace
        seconds, the kill of its whole process group.
        """
        process = job.process
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(self.config.stop_grace)
            except subprocess.TimeoutExpired:
                note("Collection deaf to SIGTERM, its group is killed.")
        self._kill_group(process)
        process.wait()
        job.process = None

    @staticmethod
    def _kill_group(process: subprocess.Popen) -> None:
        """Kills what is left of the process group of a collection: an
        engine that outlived it, for example."""
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)

    def _fail(self, job: Job) -> None:
        """Ends an analysis on a failure of the server."""
        self._settle(job, status="failed")

    def _settle(self, job: Job, **state: object) -> bool:
        """
        Ends an analysis: its outcome is written for the front, only the
        files of that outcome stay, and the slot is freed. False when the
        outcome could not be written: the analysis is then erased, so that
        the page does not go on reading the last state of a collection
        that is over.
        """
        keep = {"state.json", state.get("archive"), state.get("prompt")}
        written = True
        try:
            for entry in job.folder.iterdir():
                if entry.name in keep:
                    continue
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    with contextlib.suppress(OSError):
                        entry.unlink()
            self._write_state(job, **state)
        except OSError as err:
            # The reason without the path, which holds the identifier.
            note(
                "Cannot write the outcome of a collection: %s."
                % (err.strerror or "error")
            )
            written = False
        if written:
            shutil.rmtree(self.work / job.identifier, ignore_errors=True)
            job.finished = time.monotonic()
            self.waiting[job.identifier] = job
        else:
            self._purge(job)
        if self.current is job:
            self.current = None
        self._free_slot()
        return written

    @staticmethod
    def _read_outcome(job: Job) -> dict:
        """What the collection wrote when it ended, {} if nothing."""
        raw = b""
        if job.outcome is not None:
            try:
                with open(job.outcome, "rb") as file:
                    raw = file.read(OUTCOME_MAX)
            except OSError:
                raw = b""
        try:
            outcome = json.loads(raw)
        except ValueError:
            outcome = None
        return outcome if isinstance(outcome, dict) else {}

    def _heed_rate_limit(self, outcome: dict) -> None:
        """
        Leaves Lichess alone after an HTTP 429, from its explorer or from
        the export of a game, however the collection ended: done, refused,
        failed, or stopped because the page left.
        """
        if outcome.get("rate_limited") is True:
            self.rest_until = time.monotonic() + self.config.explorer_rest
            note(
                "Lichess: HTTP 429 received, left alone for %d seconds."
                % self.config.explorer_rest
            )

    def _finish(self, job: Job, code: int) -> None:
        """Reads the outcome of a collection that has ended by itself."""
        process = job.process
        if process is None:
            return
        outcome = self._read_outcome(job)
        self._kill_group(process)
        job.process = None
        self._heed_rate_limit(outcome)

        if code == EXIT_DONE and outcome.get("status") == "done":
            archive, prompt = outcome.get("archive"), outcome.get("prompt")
            if (
                isinstance(prompt, str)
                and RE_PROMPT.fullmatch(prompt)
                and (job.folder / prompt).is_file()
                and (
                    archive is None
                    or (
                        isinstance(archive, str)
                        and RE_ARCHIVE.fullmatch(archive)
                        and (job.folder / archive).is_file()
                    )
                )
            ):
                if self._settle(
                    job, status="done", archive=archive, prompt=prompt
                ):
                    note("Collection done.")
                return
            note("Collection done, but its files are not the expected ones.")
        elif code == EXIT_REFUSED and isinstance(outcome.get("message"), str):
            if self._settle(
                job,
                status="refused",
                message=outcome["message"][:MESSAGE_MAX],
            ):
                note("Collection refused: the request of the player.")
            return
        else:
            note("Collection failed, exit code %d." % code)
        self._fail(job)

    def _abandon(self, job: Job, reason: str) -> None:
        """Stops an analysis and erases it: nobody waits for it."""
        note("Collection stopped: %s." % reason)
        self._stop(job)
        # A collection stopped by SIGTERM still says what it met.
        self._heed_rate_limit(self._read_outcome(job))
        self._purge(job)
        self.current = None
        self._free_slot()

    def _file_date(self, name: str) -> float | None:
        """Date of a regular file of incoming/, None without one."""
        try:
            status = os.lstat(self.incoming / name)
        except OSError:
            return None
        if not stat.S_ISREG(status.st_mode):
            return None
        return status.st_mtime

    def _observe(self, job: Job) -> None:
        """
        Notes what the page left since the last round.

        The dates of the files are only compared with themselves, from
        one round to the next: a date that changed is news. When it
        changed is read on the monotonic clock of the worker, so that
        neither a step of the system clock nor the few milliseconds
        between that clock and the one that dates the files can stop an
        analysis, or keep one that nobody waits for.
        """
        now = time.monotonic()
        beat = self._file_date("beat.%s" % job.identifier)
        if beat is not None and beat != job.beat_stamp:
            job.news_at = now
        job.beat_stamp = beat
        gone = self._file_date("gone.%s" % job.identifier)
        if gone is not None and gone != job.gone_stamp:
            job.gone_at = now
        job.gone_stamp = gone
        if gone is None:
            # A return with no departure to cancel: a duplicated tab, a
            # departure that was lost. Kept, it would be compared one day
            # with a departure dated by a clock that stepped back.
            with contextlib.suppress(OSError):
                (self.incoming / ("back.%s" % job.identifier)).unlink()

    def _page_left(self, job: Job) -> bool:
        """
        True if the page said it was leaving and did not come back.

        A page that is closed leaves a mark, gone.<id>. A page that is
        reloaded leaves the same one, then comes back and says so with
        its first request for news, which leaves back.<id>: a mark of
        return that is not older than the mark of departure cancels it.
        Both dates are those of files, given by the same clock.

        A plain heartbeat cancels the departure too, but only when it is
        seen well after the mark: a request for news already on its way
        when the page closed may be served after the mark is left, and
        is not a page that came back. This second way covers a return
        whose own mark was lost or overtaken by the departure.

        Without either after leave_grace seconds, the page is gone for
        good.
        """
        if job.gone_stamp is None:
            return False
        back = self._file_date("back.%s" % job.identifier)
        margin = min(LEAVE_MARGIN, self.config.leave_grace / 2)
        if (back is not None and back >= job.gone_stamp) or (
            job.news_at > job.gone_at + margin
        ):
            # The page is back: both marks are forgotten.
            for name in ("gone", "back"):
                with contextlib.suppress(OSError):
                    (
                        self.incoming / ("%s.%s" % (name, job.identifier))
                    ).unlink()
            job.gone_stamp = None
            return False
        return time.monotonic() - job.gone_at > self.config.leave_grace

    def _watch(self, job: Job) -> None:
        """Watches the collection under way."""
        if job.process is None:
            return
        code = job.process.poll()
        self._observe(job)
        if code is not None:
            self._finish(job, code)
        elif time.monotonic() - job.started > self.config.job_timeout:
            self._abandon(
                job, "longer than %d seconds" % self.config.job_timeout
            )
        elif self._page_left(job):
            self._abandon(job, "the page was closed")
        elif time.monotonic() - job.news_at > (self.config.heartbeat_timeout):
            self._abandon(
                job,
                "no news of the page for %d seconds"
                % self.config.heartbeat_timeout,
            )

    # -- Cleanup ----------------------------------------------------------

    def _collect_results(self) -> None:
        """
        Erases the analyses fetched, those whose page has left, and those
        nobody came for.

        A page that leaves says so whatever the state of its analysis: a
        result that waits is watched like a collection under way, and a
        page that comes back, after a reload, finds it.
        """
        now = time.monotonic()
        for job in list(self.waiting.values()):
            fetched = (self.incoming / ("done.%s" % job.identifier)).exists()
            self._observe(job)
            if (
                fetched
                or self._page_left(job)
                or now - job.finished > self.config.result_ttl
            ):
                self._purge(job)

    def _cleanup(self) -> None:
        """
        Removes from incoming/ what belongs to no analysis and is no
        longer being written: the temporary file of a request that never
        got the slot, the heartbeat of an analysis already erased.
        """
        known = set(self.waiting)
        if self.current is not None:
            known.add(self.current.identifier)
        limit = time.time() - STRAY_AGE
        try:
            entries = list(self.incoming.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.name == self.slot.name:
                continue
            kind, _, identifier = entry.name.partition(".")
            if (
                kind in ("beat", "done", "gone", "back")
                and identifier in known
            ):
                continue
            try:
                if entry.lstat().st_mtime > limit:
                    continue
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink()
            except OSError:
                continue

    # -- Life of the worker -----------------------------------------------

    def step(self) -> None:
        """One round: see the class."""
        if self.current is not None:
            self._watch(self.current)
        if self.current is None:
            self._take_request()
        self._collect_results()
        now = time.monotonic()
        if now - self._last_cleanup > CLEANUP_PERIOD:
            self._last_cleanup = now
            self._cleanup()

    def run(self, stopped: Callable[[], bool], tick: float = 0.25) -> None:
        """Repeats step() until `stopped` says true."""
        while not stopped():
            self.step()
            time.sleep(tick)

    def close(self) -> None:
        """Stops the collection under way, erases everything, and gives
        the lock back."""
        if self.current is not None:
            self._stop(self.current)
            self.current = None
        self.waiting.clear()
        for folder in (self.incoming, self.jobs, self.work):
            self._empty(folder)
        if self._lock >= 0:
            with contextlib.suppress(OSError):
                os.close(self._lock)
            # Closed once: the number may serve another file by now.
            self._lock = -1
