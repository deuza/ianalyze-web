"""The worker: one analysis at a time, and nothing left behind."""

import contextlib
import http.server
import io
import os
import pathlib
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable

from ianalyze_web import config
from ianalyze_web.worker import (
    REFUSAL_RESTING,
    REFUSAL_TOO_SOON,
    Worker,
)

from .helpers import (
    GAME,
    RUNNER,
    CollectionCase,
    FakeExplorer,
    FakeExport,
    FakeFront,
)


class WorkerCase(CollectionCase):
    def setUp(self) -> None:
        super().setUp()
        self.base = self.tmp / "exchange"
        self.front = FakeFront(self.base)
        self.workers: list[Worker] = []
        # The notes of the worker would clutter the report of the tests.
        self.notes = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
        self.addCleanup(self.notes.close)
        real = sys.stderr
        sys.stderr = self.notes
        self.addCleanup(setattr, sys, "stderr", real)

    def worker(self, settings: str = "", **environment: str) -> Worker:
        """Starts a worker on a settings file of the tests."""
        self.config()  # writes the catalog and the token
        file = self.tmp / "conf.ini"
        text = (
            "[engine]\nstockfish = %s\nthreads = 1\nhash = 16\ndepth = 4\n"
            "[explorer]\nenabled = no\ncatalog = %s\ntoken_file = %s\n"
            "exhaustive = yes\n"
            "[worker]\nexchange_dir = %s\nstop_grace = 5\n"
            % (self.engine, self.tmp, self.tmp / "token", self.base)
        )
        # A setting given again replaces the one above.
        lines = text.split("\n")
        for line in settings.split("\n"):
            key = line.split("=")[0].strip()
            lines = [row for row in lines if row.split("=")[0].strip() != key]
        section: dict[str, list[str]] = {}
        name = ""
        for row in lines:
            if row.startswith("["):
                name = row
                section.setdefault(name, [])
            elif row:
                section[name].append(row)
        for line in settings.split("\n"):
            if line:
                where = (
                    "[explorer]"
                    if line.split("=")[0].strip() in ("enabled", "pause")
                    else "[limits]"
                    if line.startswith("max_")
                    else "[worker]"
                )
                section.setdefault(where, []).append(line)
        file.write_text(
            "".join(
                "%s\n%s\n" % (name, "\n".join(rows))
                for name, rows in section.items()
            ),
            encoding="utf-8",
        )
        for name, value in environment.items():
            os.environ[name] = value
            self.addCleanup(os.environ.pop, name, None)
        worker = Worker(
            config.read_config(str(file)),
            str(file),
            command=[sys.executable, "-c", RUNNER, self.url],
        )
        worker.child_stderr = subprocess.DEVNULL
        self.workers.append(worker)
        self.addCleanup(worker.close)
        return worker

    def export(self, code: int = 200) -> None:
        """Starts the fake export of the games: see FakeExport."""
        FakeExport.code = code
        FakeExport.requests = []
        server = http.server.HTTPServer(("127.0.0.1", 0), FakeExport)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        os.environ["IANALYZE_WEB_TEST_EXPORT"] = (
            "http://127.0.0.1:%d/game/export/{id}" % server.server_port
        )
        self.addCleanup(os.environ.pop, "IANALYZE_WEB_TEST_EXPORT", None)

    def from_lichess(self, address: str = "192.0.2.1") -> str:
        """Drops a request for a game given by its Lichess address."""
        identifier = self.front.new_id()
        self.assertTrue(
            self.front.drop(
                {
                    "id": identifier,
                    "ip": address,
                    "source": "https://lichess.org/AbCdEfGh",
                    "answers": {},
                }
            )
        )
        return identifier

    def until(
        self, worker: Worker, reached: Callable[[], object], limit: float = 30
    ) -> None:
        """Runs the worker until the condition holds."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            worker.step()
            if reached():
                return
            time.sleep(0.02)
        self.fail("condition never reached")

    def status(self, identifier: str | None) -> str | None:
        assert identifier is not None
        state = self.front.state(identifier)
        return None if state is None else state["status"]

    def phase(self, identifier: str | None) -> str | None:
        assert identifier is not None
        state = self.front.state(identifier)
        return None if state is None else state.get("phase")

    def leftovers(self) -> list[str]:
        """Everything the exchange directory holds, but the lock."""
        return sorted(
            str(p.relative_to(self.base))
            for p in self.base.rglob("*")
            if p.name not in ("worker.lock", "incoming", "jobs", "work")
        )


class Service(WorkerCase):
    def test_directories(self) -> None:
        self.worker()
        modes = {
            name: stat.S_IMODE((self.base / name).stat().st_mode)
            for name in ("incoming", "jobs", "work")
        }
        self.assertEqual(
            modes, {"incoming": 0o2770, "jobs": 0o750, "work": 0o700}
        )

    def test_done_then_fetched(self) -> None:
        worker = self.worker()
        identifier = self.front.submit()
        assert identifier is not None
        worker.step()
        self.assertEqual(self.status(identifier), "running")
        self.assertTrue((self.base / "incoming" / "request.json").exists())
        self.until(worker, lambda: self.status(identifier) == "done")

        state = self.front.state(identifier)
        assert state is not None
        folder = self.base / "jobs" / identifier
        self.assertEqual(
            sorted(p.name for p in folder.iterdir()),
            sorted([state["archive"], state["prompt"], "state.json"]),
        )
        self.assertEqual(set(state), {"status", "archive", "prompt"})
        # Readable by the group, hence by the front; not by the others.
        for file in folder.iterdir():
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o750)
        # The slot is free again, the input of the collection is gone.
        self.assertFalse((self.base / "incoming" / "request.json").exists())
        self.assertEqual(list((self.base / "work").iterdir()), [])
        self.assertFalse(self.engine_alive())

        self.front.acknowledge(identifier)
        worker.step()
        self.assertEqual(self.leftovers(), [])

    def test_prompt_only(self) -> None:
        worker = self.worker()
        identifier = self.front.submit(prompt_only=True)
        self.until(worker, lambda: self.status(identifier) == "done")
        assert identifier is not None
        state = self.front.state(identifier)
        assert state is not None
        self.assertIsNone(state["archive"])
        prompt = self.base / "jobs" / identifier / state["prompt"]
        self.assertIn("1. e4 e5 2. Nf3 Nc6", prompt.read_text())

    def test_progress_is_readable_while_running(self) -> None:
        worker = self.worker(FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        self.until(worker, lambda: self.phase(identifier) == "stockfish")
        assert identifier is not None
        state = self.front.state(identifier)
        assert state is not None
        self.assertEqual(
            (state["status"], state["done"], state["total"]),
            ("running", 1, 9),
        )

    def test_busy_while_an_analysis_runs(self) -> None:
        worker = self.worker(FAKE_ENGINE_HANG="1")
        first = self.front.submit()
        self.until(worker, lambda: self.phase(first) == "stockfish")
        self.assertIsNone(self.front.submit())
        # Nothing of the refused request stays behind.
        self.assertEqual(
            sorted(p.name for p in (self.base / "incoming").iterdir()),
            ["request.json"],
        )

    def test_refused_request_of_the_player(self) -> None:
        worker = self.worker()
        identifier = self.front.submit(pgn=b"1. e4 e5 2. Ke3 *\n")
        self.until(worker, lambda: self.status(identifier) == "refused")
        assert identifier is not None
        state = self.front.state(identifier)
        assert state is not None
        self.assertIn("Ke3", state["message"])
        self.assertEqual(
            [p.name for p in (self.base / "jobs" / identifier).iterdir()],
            ["state.json"],
        )
        self.assertFalse((self.base / "incoming" / "request.json").exists())

    def test_refused_answers(self) -> None:
        worker = self.worker()
        identifier = self.front.submit(answers={"rating": "strong"})
        self.until(worker, lambda: self.status(identifier) == "refused")

    def test_failure_of_the_server(self) -> None:
        worker = self.worker()
        os.unlink(self.engine)
        identifier = self.front.submit()
        self.until(worker, lambda: self.status(identifier) == "failed")
        assert identifier is not None
        self.assertEqual(self.front.state(identifier), {"status": "failed"})

    def test_lichess_source(self) -> None:
        worker = self.worker()
        identifier = self.front.new_id()
        self.assertTrue(
            self.front.drop({"id": identifier, "source": "not a game"})
        )
        self.until(worker, lambda: self.status(identifier) == "refused")


class Departures(WorkerCase):
    def test_abandoned_without_heartbeat(self) -> None:
        worker = self.worker("heartbeat_timeout = 1", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        # News until the engine runs, however slow the machine is to get
        # there; then silence.
        end = time.monotonic() + 30
        while self.phase(identifier) != "stockfish":
            self.assertLess(time.monotonic(), end)
            self.front.beat(identifier)
            worker.step()
            time.sleep(0.02)
        self.assertTrue(self.engine_alive())
        self.until(worker, lambda: worker.current is None)
        self.assertFalse(self.engine_alive())
        self.assertEqual(self.leftovers(), [])
        # The machine serves again.
        self.assertIsNotNone(self.front.submit())

    def test_heartbeats_keep_it_alive(self) -> None:
        worker = self.worker("heartbeat_timeout = 1", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            self.front.beat(identifier)
            worker.step()
            time.sleep(0.05)
        self.assertIsNotNone(worker.current)
        self.assertEqual(self.status(identifier), "running")
        # Without news, it then goes away.
        self.until(worker, lambda: worker.current is None)
        self.assertEqual(self.leftovers(), [])

    def test_huge_refusal_does_not_hold_the_slot(self) -> None:
        # One error of python-chess per variation: the message of the
        # refusal once outgrew the pipe it was written to, and the
        # collection waited for ever with the slot.
        worker = self.worker()
        game = '[Event "x"]\n\n1. e4 ' + "(1. d4 Ke5) " * 2000 + "e5 1-0\n"
        identifier = self.front.submit(game.encode())
        assert identifier is not None
        self.until(worker, lambda: self.status(identifier) != "running")
        state = self.front.state(identifier)
        assert state is not None
        self.assertEqual(state["status"], "refused")
        self.assertRegex(state["message"], r"; and \d{4} more\Z")
        self.assertLess(len(state["message"]), 2001)
        self.assertFalse(worker.slot.exists())

    def test_messages_carry_no_path_of_the_server(self) -> None:
        worker = self.worker()
        identifier = self.front.submit()
        assert identifier is not None
        seen: list[str] = []
        end = time.monotonic() + 30
        while time.monotonic() < end:
            worker.step()
            state = self.front.state(identifier)
            if state and state.get("message"):
                seen.append(state["message"])
            if state and state["status"] != "running":
                break
        self.assertTrue(any("Working folder: analysis-" in m for m in seen))
        for message in seen:
            self.assertNotIn(str(self.base), message)
            self.assertNotIn(identifier, message)

    def test_journal_carries_no_identifier(self) -> None:
        FakeExplorer.refuse = {0: 401}
        worker = self.worker("enabled = yes")
        with tempfile.TemporaryFile() as journal:
            worker.child_stderr = journal.fileno()
            identifier = self.front.submit()
            assert identifier is not None
            self.until(worker, lambda: self.status(identifier) != "running")
            journal.seek(0)
            text = journal.read().decode()
        self.assertEqual(self.status(identifier), "failed")
        self.assertIn("HTTP 401", text)
        self.assertNotIn(identifier, text)
        self.assertNotIn(str(self.base), text)

    def test_page_that_left_and_did_not_come_back(self) -> None:
        worker = self.worker("leave_grace = 1", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: self.phase(identifier) == "stockfish")
        self.front.beat(identifier)
        time.sleep(0.05)
        (self.base / "incoming" / ("gone." + identifier)).touch()
        start = time.monotonic()
        self.until(worker, lambda: worker.current is None)
        # Well before the heartbeats run out, three minutes by default.
        self.assertLess(time.monotonic() - start, 10)
        self.assertFalse(self.engine_alive())
        self.assertEqual(self.leftovers(), [])

    def test_page_that_left_right_after_the_start(self) -> None:
        # The date of a file can be a few milliseconds behind the time
        # read at the start of the analysis: the mark must hold all the
        # same. Seen on a fast machine, where the mark was forgotten and
        # the analysis went on.
        worker = self.worker("leave_grace = 1", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: worker.current is not None)
        job = worker.current
        assert job is not None
        mark = self.base / "incoming" / ("gone." + identifier)
        mark.touch()
        before = time.time() - 0.5
        os.utime(mark, (before, before))
        worker.step()
        self.assertTrue(mark.exists())
        self.until(worker, lambda: worker.current is None, limit=10)
        self.assertFalse(self.engine_alive())
        self.assertEqual(self.leftovers(), [])

    def test_page_that_left_and_came_back(self) -> None:
        worker = self.worker("leave_grace = 1", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: self.phase(identifier) == "stockfish")
        mark = self.base / "incoming" / ("gone." + identifier)
        mark.touch()
        # A reloaded page asks for news again, and keeps asking.
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            self.front.beat(identifier)
            worker.step()
            time.sleep(0.05)
        self.assertFalse(mark.exists())
        self.assertIsNotNone(worker.current)

    def test_request_on_its_way_when_the_page_left(self) -> None:
        # The page asked for news, then closed: the request is served
        # after the mark is left. That heartbeat is not a page that came
        # back, and the analysis is stopped all the same.
        worker = self.worker("leave_grace = 4", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: self.phase(identifier) == "stockfish")
        mark = self.base / "incoming" / ("gone." + identifier)
        mark.touch()
        worker.step()
        time.sleep(0.05)
        self.front.beat(identifier)
        start = time.monotonic()
        self.until(worker, lambda: worker.current is None, limit=15)
        self.assertLess(time.monotonic() - start, 10)
        self.assertFalse(self.engine_alive())
        self.assertEqual(self.leftovers(), [])

    def test_page_that_says_it_is_back(self) -> None:
        # A reloaded page says so once, with its first request: that is
        # enough, even with a delay too short for a second request.
        worker = self.worker("leave_grace = 1", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: self.phase(identifier) == "stockfish")
        incoming = self.base / "incoming"
        (incoming / ("gone." + identifier)).touch()
        worker.step()
        (incoming / ("back." + identifier)).touch()
        self.front.beat(identifier)
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            worker.step()
            time.sleep(0.05)
        self.assertIsNotNone(worker.current)
        self.assertEqual(
            sorted(p.name.split(".")[0] for p in incoming.iterdir()),
            ["beat", "request"],
        )

    def test_return_without_a_departure_is_forgotten(self) -> None:
        worker = self.worker(FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: self.phase(identifier) == "stockfish")
        back = self.base / "incoming" / ("back." + identifier)
        back.touch()
        worker.step()
        self.assertFalse(back.exists())
        self.assertIsNotNone(worker.current)

    def test_return_older_than_the_departure_does_not_count(self) -> None:
        # The page came back from a first reload, then was closed.
        worker = self.worker("leave_grace = 1", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: self.phase(identifier) == "stockfish")
        incoming = self.base / "incoming"
        back = incoming / ("back." + identifier)
        back.touch()
        before = time.time() - 60
        os.utime(back, (before, before))
        (incoming / ("gone." + identifier)).touch()
        self.until(worker, lambda: worker.current is None, limit=10)
        self.assertEqual(self.leftovers(), [])

    def test_departure_just_before_the_end(self) -> None:
        # The page says it leaves, and the collection ends before the
        # delay runs out: the result does not wait a quarter of an hour
        # for a page that is gone.
        worker = self.worker("leave_grace = 1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: worker.current is not None)
        (self.base / "incoming" / ("gone." + identifier)).touch()
        start = time.monotonic()
        self.until(worker, lambda: self.status(identifier) is None)
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(worker.waiting, {})
        self.assertEqual(self.leftovers(), [])

    def test_departure_from_a_result_that_waits(self) -> None:
        worker = self.worker("leave_grace = 1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: self.status(identifier) == "done")
        (self.base / "incoming" / ("gone." + identifier)).touch()
        start = time.monotonic()
        self.until(worker, lambda: self.status(identifier) is None)
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(self.leftovers(), [])

    def test_reload_keeps_a_result_that_waits(self) -> None:
        # The reload of a page whose analysis has just ended: it says it
        # leaves, comes back, and finds its result.
        worker = self.worker("leave_grace = 1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: self.status(identifier) == "done")
        incoming = self.base / "incoming"
        (incoming / ("gone." + identifier)).touch()
        worker.step()
        (incoming / ("back." + identifier)).touch()
        self.front.beat(identifier)
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            worker.step()
            time.sleep(0.05)
        self.assertEqual(self.status(identifier), "done")
        self.assertIn(identifier, worker.waiting)

    def test_dates_of_the_files_are_not_read_as_times(self) -> None:
        # After a step of the system clock, the heartbeats carry dates
        # that are far from the time of the worker. They are news all the
        # same: only their change counts.
        worker = self.worker("heartbeat_timeout = 1", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        beat = self.base / "incoming" / ("beat." + identifier)
        end = time.monotonic() + 2.5
        shift = 0
        while time.monotonic() < end:
            shift += 1
            then = time.time() - 7200 + shift
            beat.touch()
            os.utime(beat, (then, then))
            worker.step()
            time.sleep(0.05)
        self.assertIsNotNone(worker.current)
        # And a heartbeat dated in the future does not keep the analysis
        # once the page is silent.
        later = time.time() + 7200
        os.utime(beat, (later, later))
        self.until(worker, lambda: worker.current is None, limit=10)

    def test_job_timeout(self) -> None:
        worker = self.worker("job_timeout = 1", FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        worker.step()
        self.assertIsNotNone(worker.current)
        end = time.monotonic() + 20
        while worker.current is not None or self.status(identifier):
            self.front.beat(identifier)
            worker.step()
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)
        self.assertFalse(self.engine_alive())
        self.assertEqual(self.leftovers(), [])

    def test_result_expires(self) -> None:
        worker = self.worker("result_ttl = 1")
        identifier = self.front.submit()
        self.until(worker, lambda: self.status(identifier) == "done")
        self.until(worker, lambda: self.status(identifier) is None)
        self.assertEqual(self.leftovers(), [])

    def test_same_address_replaces_the_waiting_result(self) -> None:
        worker = self.worker()
        first = self.front.submit()
        self.until(worker, lambda: self.status(first) == "done")
        other = self.front.submit(ip="192.0.2.2")
        self.until(worker, lambda: self.status(other) == "done")
        self.assertEqual(self.status(first), "done")
        second = self.front.submit()
        self.until(worker, lambda: self.status(second) == "done")
        self.assertIsNone(self.status(first))
        self.assertEqual(self.status(other), "done")

    def test_close_stops_and_erases(self) -> None:
        worker = self.worker(FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        self.until(worker, lambda: self.phase(identifier) == "stockfish")
        worker.close()
        self.assertFalse(self.engine_alive())
        self.assertEqual(self.leftovers(), [])

    def test_deaf_collection_is_killed(self) -> None:
        worker = self.worker("stop_grace = 1", FAKE_ENGINE_HANG="1")
        # A collection that ignores SIGTERM, and its engine with it.
        worker.command = [
            sys.executable,
            "-c",
            "import signal\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" + RUNNER,
            self.url,
        ]
        identifier = self.front.submit()
        self.until(worker, lambda: self.phase(identifier) == "stockfish")
        start = time.monotonic()
        worker.close()
        self.assertLess(time.monotonic() - start, 10)
        self.assertFalse(self.engine_alive())


class Requests(WorkerCase):
    def rejected(self, worker: Worker) -> None:
        worker.step()
        self.assertIsNone(worker.current)
        self.assertEqual(self.leftovers(), [])

    def test_invalid_requests_free_the_slot(self) -> None:
        worker = self.worker()
        good = "0" * 31 + "1"
        request: object
        for request in (
            [],
            {},
            {"id": "short", "source": "x"},
            {"id": "../../../../etc/" + "0" * 16, "source": "x"},
            {"id": good.upper().replace("0", "A"), "source": "x"},
            {"id": good},
            {"id": good, "source": "x", "pgn_base64": "eA=="},
            {"id": good, "source": 3},
            {"id": good, "pgn_base64": "not base64 !"},
            {"id": good, "source": "x", "extra": 1},
            {"id": good, "source": "x", "prompt_only": "yes"},
            {"id": good, "source": "x", "answers": []},
            {"id": good, "source": "x", "ip": 4},
        ):
            with self.subTest(request=request):
                self.assertTrue(self.front.drop(request))
                self.rejected(worker)

    def test_not_json(self) -> None:
        worker = self.worker()
        (self.base / "incoming" / "request.json").write_bytes(b"\xff{")
        self.rejected(worker)

    def test_too_large(self) -> None:
        worker = self.worker("max_pgn_bytes = 100")
        self.assertTrue(
            self.front.drop({"id": "0" * 32, "source": "x" * 340000})
        )
        self.rejected(worker)

    def test_directory_in_the_slot_does_not_hold_it(self) -> None:
        worker = self.worker()
        slot = self.base / "incoming" / "request.json"
        slot.mkdir()
        (slot / "inside").write_text("x")
        self.rejected(worker)
        # The machine serves again.
        self.assertIsNotNone(self.front.submit())

    def test_symbolic_link_is_not_followed(self) -> None:
        worker = self.worker()
        secret = self.tmp / "secret.json"
        secret.write_text('{"id": "%s", "source": "x"}' % ("0" * 32))
        os.symlink(secret, self.base / "incoming" / "request.json")
        self.rejected(worker)
        self.assertTrue(secret.exists())

    def test_directory_in_the_slot(self) -> None:
        worker = self.worker()
        (self.base / "incoming" / "request.json").mkdir()
        worker.step()
        self.assertIsNone(worker.current)

    def test_stray_files_are_cleaned(self) -> None:
        worker = self.worker()
        old = time.time() - 3600
        incoming = self.base / "incoming"
        for name in ("request.9.tmp", "beat." + "f" * 32, "done.x"):
            (incoming / name).touch()
            os.utime(incoming / name, (old, old))
        (incoming / "request.10.tmp").touch()
        worker.step()
        self.assertEqual(
            [p.name for p in incoming.iterdir()], ["request.10.tmp"]
        )


class Lock(WorkerCase):
    def test_second_worker_is_refused(self) -> None:
        self.worker()
        with self.assertRaises(SystemExit) as stop:
            self.worker()
        self.assertIn("Another worker", str(stop.exception.code))

    def test_lock_goes_with_the_worker(self) -> None:
        self.worker().close()
        self.worker()

    def test_leftovers_of_a_previous_worker_are_erased(self) -> None:
        for name in ("incoming", "jobs/" + "a" * 32, "work/" + "a" * 32):
            (self.base / name).mkdir(parents=True)
        (self.base / "incoming" / "request.json").write_text("{}")
        (self.base / "jobs" / ("a" * 32) / "state.json").write_text("{}")
        self.worker()
        self.assertEqual(self.leftovers(), [])


class ExplorerRest(WorkerCase):
    def test_explorer_left_alone_after_a_429(self) -> None:
        FakeExplorer.refuse = {1: 429}
        worker = self.worker("enabled = yes\npause = 2")
        first = self.front.submit()
        self.until(worker, lambda: self.status(first) == "done")
        self.assertEqual(len(FakeExplorer.requests), 2)
        self.assertGreater(worker.rest_until, time.monotonic())

        second = self.front.submit(ip="192.0.2.2")
        self.until(worker, lambda: self.status(second) == "done")
        # Not a single request more: the explorer rests.
        self.assertEqual(len(FakeExplorer.requests), 2)

        worker.rest_until = 0.0
        FakeExplorer.refuse = {}
        third = self.front.submit(
            ip="192.0.2.3", pgn=GAME[: GAME.index(b"2.")] + b"*\n"
        )
        self.until(worker, lambda: self.status(third) == "done")
        self.assertEqual(len(FakeExplorer.requests), 4)

    def test_429_heeded_when_the_page_leaves(self) -> None:
        # The collection does not reach its end: it is stopped during
        # the engine, after the explorer answered 429. The explorer is
        # left alone all the same.
        FakeExplorer.refuse = {1: 429}
        worker = self.worker(
            "enabled = yes\npause = 2\nheartbeat_timeout = 1",
            FAKE_ENGINE_HANG="1",
        )
        identifier = self.front.submit()
        assert identifier is not None
        end = time.monotonic() + 30
        while time.monotonic() < end:
            self.front.beat(identifier)
            worker.step()
            if self.phase(identifier) == "stockfish":
                break
            time.sleep(0.05)
        self.assertEqual(self.phase(identifier), "stockfish")
        self.assertEqual(worker.rest_until, 0.0)
        self.until(worker, lambda: worker.current is None)
        self.assertGreater(worker.rest_until, time.monotonic())

    def test_429_heeded_when_the_collection_fails(self) -> None:
        # What a collection writes when it fails after a 429: read like
        # any other outcome.
        worker = self.worker(FAKE_ENGINE_HANG="1")
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: worker.current is not None)
        job = worker.current
        assert job is not None and job.outcome is not None
        assert job.process is not None
        job.process.terminate()
        job.process.wait()
        job.outcome.write_text('{"status": "failed", "rate_limited": true}')
        self.assertEqual(worker.rest_until, 0.0)
        self.until(worker, lambda: worker.current is None)
        self.assertEqual(self.status(identifier), "failed")
        self.assertGreater(worker.rest_until, time.monotonic())


class Lichess(WorkerCase):
    """Games given by their address: requests to Lichess made from here."""

    def test_game_fetched_by_its_address(self) -> None:
        self.export()
        worker = self.worker()
        identifier = self.from_lichess()
        self.until(worker, lambda: self.status(identifier) == "done")
        self.assertEqual(FakeExport.requests, ["/game/export/AbCdEfGh"])

    def test_429_of_the_export_rests_lichess(self) -> None:
        self.export(429)
        worker = self.worker()
        first = self.from_lichess()
        self.until(worker, lambda: self.status(first) == "refused")
        state = self.front.state(first)
        assert state is not None
        self.assertIn("slow down", state["message"])
        self.assertIn("Paste its PGN", state["message"])
        self.assertGreater(worker.rest_until, time.monotonic())
        self.assertEqual(len(FakeExport.requests), 1)

        # While Lichess rests, no other game is asked of it: the refusal
        # comes at once, without a collection.
        second = self.from_lichess("192.0.2.2")
        worker.step()
        self.assertEqual(
            self.front.state(second),
            {"status": "refused", "message": REFUSAL_RESTING},
        )
        self.assertIsNone(worker.current)
        self.assertFalse(worker.slot.exists())
        self.assertEqual(len(FakeExport.requests), 1)

        # A pasted game is still analyzed, without the explorer.
        third = self.front.submit(ip="192.0.2.3")
        self.until(worker, lambda: self.status(third) == "done")

    def test_two_downloads_are_spaced(self) -> None:
        self.export()
        worker = self.worker("pause = 30")
        first = self.from_lichess()
        self.until(worker, lambda: self.status(first) == "done")
        second = self.from_lichess("192.0.2.2")
        worker.step()
        self.assertEqual(
            self.front.state(second),
            {"status": "refused", "message": REFUSAL_TOO_SOON},
        )
        self.assertEqual(len(FakeExport.requests), 1)
        # Once the pause is over, the next one is fetched.
        worker.next_download = 0.0
        third = self.from_lichess("192.0.2.3")
        self.until(worker, lambda: self.status(third) == "done")
        self.assertEqual(len(FakeExport.requests), 2)

    def test_export_error_other_than_429_does_not_rest(self) -> None:
        self.export(404)
        worker = self.worker()
        identifier = self.from_lichess()
        self.until(worker, lambda: self.status(identifier) == "refused")
        self.assertEqual(worker.rest_until, 0.0)


class Notes(WorkerCase):
    """What the worker tells the journal when a file resists."""

    def noted(self, worker: Worker, steps: int = 1) -> str:
        journal = io.StringIO()
        with contextlib.redirect_stderr(journal):
            for _ in range(steps):
                worker.step()
        return journal.getvalue()

    def test_collection_that_cannot_start(self) -> None:
        worker = self.worker()
        identifier = self.front.new_id()
        # jobs/<id> cannot be made: a file is in its place.
        (self.base / "jobs" / identifier).write_text("x")
        self.assertTrue(
            self.front.drop(
                {"id": identifier, "pgn_base64": "", "answers": {}}
            )
        )
        text = self.noted(worker)
        self.assertIn("Cannot start a collection: File exists.", text)
        self.assertNotIn(identifier, text)
        self.assertNotIn(str(self.base), text)
        self.assertFalse(worker.slot.exists())
        self.assertEqual(worker.waiting, {})

    def test_outcome_that_cannot_be_written(self) -> None:
        worker = self.worker()
        identifier = self.front.submit()
        assert identifier is not None
        self.until(worker, lambda: worker.current is not None)
        job = worker.current
        assert job is not None and job.process is not None
        job.process.wait()
        # The state can no longer be replaced: a directory holds its name.
        state = job.folder / "state.json"
        state.unlink()
        state.mkdir()
        text = self.noted(worker)
        self.assertIn("Cannot write the outcome of a collection:", text)
        self.assertNotIn("Collection done.", text)
        self.assertNotIn(identifier, text)
        self.assertNotIn(str(self.base), text)
        # Nothing stays that the page would go on reading.
        self.assertIsNone(self.status(identifier))
        self.assertEqual(worker.waiting, {})
        self.assertFalse(worker.slot.exists())


class CommandLine(WorkerCase):
    def test_worker_command_stops_on_sigterm(self) -> None:
        self.worker().close()  # writes conf.ini
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "ianalyze_web",
                "worker",
                "--config",
                str(self.tmp / "conf.ini"),
            ],
            cwd=pathlib.Path(__file__).resolve().parent.parent,
            stderr=subprocess.PIPE,
            text=True,
            env=dict(os.environ, FAKE_ENGINE_HANG="1"),
        )
        self.addCleanup(process.kill)
        # The worker empties the exchange directory when it starts: the
        # request is dropped once it says it serves.
        assert process.stderr is not None
        started = process.stderr.readline()
        self.assertIn("Worker started", started)
        identifier = self.front.submit()
        end = time.monotonic() + 30
        while self.phase(identifier) != "stockfish":
            self.assertLess(time.monotonic(), end)
            self.assertIsNone(process.poll())
            time.sleep(0.05)
        self.assertTrue(self.engine_alive())
        process.send_signal(signal.SIGTERM)
        _output, errors = process.communicate(timeout=30)
        errors = started + errors
        self.assertEqual(process.returncode, 0)
        self.assertFalse(self.engine_alive())
        self.assertEqual(self.leftovers(), [])
        # The journal of the service: no move, no name, no identifier.
        assert identifier is not None
        for word in (identifier, "MyUsername", "Nf3", "192.0.2.1"):
            self.assertNotIn(word, errors)
        self.assertIn("Worker started", errors)
        self.assertIn("Worker stopped.", errors)


if __name__ == "__main__":
    unittest.main()
