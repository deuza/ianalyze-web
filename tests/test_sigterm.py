"""SIGTERM: the collection stops cleanly, the engine with it."""

import json
import os
import pathlib
import signal
import subprocess
import sys
import time
import unittest

from .helpers import GAME, TESTS, CollectionCase

#: Runs the command line of the package with the explorer of the tests.
RUNNER = (
    "import sys\n"
    "from ianalyze_web import explorer\n"
    "from ianalyze_web.__main__ import main\n"
    "explorer.EXPLORER_DATABASES['lichess']['url'] = sys.argv[1]\n"
    "raise SystemExit(main(sys.argv[2:]))\n"
)


class Sigterm(CollectionCase):
    def start(self, settings: str, **environment: str) -> subprocess.Popen:
        (self.tmp / "conf.ini").write_text(
            "[engine]\nstockfish = %s\nthreads = 1\nhash = 16\ndepth = 4\n"
            "[explorer]\ncatalog = %s\ntoken_file = %s\n%s"
            % (self.engine, self.tmp, self.tmp / "token", settings),
            encoding="utf-8",
        )
        self.config()  # writes the catalog and the token
        (self.tmp / "game.pgn").write_bytes(GAME)
        (self.tmp / "request.json").write_text(
            json.dumps(
                {"pgn_file": str(self.tmp / "game.pgn"), "answers": {}}
            ),
            encoding="utf-8",
        )
        self.state = self.tmp / "state.json"
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                RUNNER,
                self.url,
                "collect",
                "--config",
                str(self.tmp / "conf.ini"),
                "--request",
                str(self.tmp / "request.json"),
                "--output",
                str(self.out),
                "--state",
                str(self.state),
            ],
            cwd=TESTS.parent,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=dict(os.environ, **environment),
        )
        self.addCleanup(process.kill)
        return process

    def wait_for(self, phase: str, process: subprocess.Popen) -> None:
        """Waits until the state file reports the phase."""
        limit = time.monotonic() + 30
        while time.monotonic() < limit:
            try:
                if json.loads(self.state.read_text())["phase"] == phase:
                    return
            except (OSError, ValueError):
                pass
            if process.poll() is not None:
                break
            time.sleep(0.05)
        self.fail(
            "phase %s never reached: %s" % (phase, process.communicate())
        )

    def partial_files(self) -> list[pathlib.Path]:
        return [p for p in self.tmp.rglob("*") if ".partial" in p.name]

    def test_during_the_engine(self) -> None:
        process = self.start("enabled = no\n", FAKE_ENGINE_HANG="1")
        self.wait_for("stockfish", process)
        self.assertTrue(self.engine_alive())
        start = time.monotonic()
        process.send_signal(signal.SIGTERM)
        output, errors = process.communicate(timeout=30)
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(process.returncode, 143)
        self.assertEqual(
            json.loads(output),
            {"status": "interrupted", "rate_limited": False},
        )
        self.assertEqual(errors, "")
        self.assertFalse(self.engine_alive())
        self.assertEqual(self.partial_files(), [])
        # Neither an archive nor a prompt: only the working folder.
        self.assertEqual([p.suffix for p in self.out.iterdir()], [""])

    def test_during_the_pause_of_the_explorer(self) -> None:
        # A pause of one minute: the stop must not wait for its end.
        process = self.start("enabled = yes\nexhaustive = yes\npause = 60\n")
        self.wait_for("explorer", process)
        time.sleep(0.5)
        start = time.monotonic()
        process.send_signal(signal.SIGTERM)
        output, errors = process.communicate(timeout=30)
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(process.returncode, 143)
        self.assertEqual(
            json.loads(output),
            {"status": "interrupted", "rate_limited": False},
        )
        self.assertEqual(errors, "")
        self.assertEqual(self.partial_files(), [])
        self.assertFalse(self.pid_file.exists() and self.engine_alive())

    def test_second_sigterm_is_ignored(self) -> None:
        process = self.start("enabled = no\n", FAKE_ENGINE_HANG="1")
        self.wait_for("stockfish", process)
        process.send_signal(signal.SIGTERM)
        process.send_signal(signal.SIGTERM)
        output, _errors = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 143)
        self.assertEqual(
            json.loads(output),
            {"status": "interrupted", "rate_limited": False},
        )
        self.assertFalse(self.engine_alive())

    def test_state_file_and_outcome(self) -> None:
        process = self.start("enabled = no\n")
        output, errors = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0, errors)
        outcome = json.loads(output)
        self.assertEqual(outcome["status"], "done")
        self.assertTrue((self.out / outcome["archive"]).is_file())
        self.assertTrue((self.out / outcome["prompt"]).is_file())
        state = json.loads(self.state.read_text())
        self.assertEqual(
            (state["phase"], state["done"], state["total"]),
            ("stockfish", 9, 9),
        )
        # Nothing of the game on standard error, which a service sends
        # to the journal.
        self.assertEqual(errors, "")

    def test_refusal_is_for_the_player(self) -> None:
        process = self.start("enabled = no\n[limits]\nmax_game_plies = 3\n")
        output, errors = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 3)
        self.assertEqual(
            json.loads(output),
            {
                "status": "refused",
                "message": "Game too long: 9 plies, 3 at most on this server.",
            },
        )
        self.assertEqual(errors, "")


if __name__ == "__main__":
    unittest.main()
