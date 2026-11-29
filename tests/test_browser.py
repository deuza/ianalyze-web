"""The page, driven in a real browser: Chromium, through Playwright."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import unittest

from .helpers import TESTS
from .test_front import FrontCase

NODE = shutil.which("node")

#: The content security policy that the server sets on the page: the
#: browser plays the page under this very one.
POLICY = re.search(
    r'Header always set Content-Security-Policy "([^"]+)"',
    (TESTS.parent / "deploy" / "apache2" / "ianalyze-web.conf").read_text(
        encoding="utf-8"
    ),
)

#: Directory that receives a screenshot of each view, when it is named.
SCREENSHOTS = os.environ.get("IANALYZE_WEB_SCREENSHOTS")


def playwright_available() -> bool:
    """True if node is there and finds Playwright."""
    if NODE is None:
        return False
    found = subprocess.run(
        [NODE, "-e", "require('playwright')"],
        capture_output=True,
        check=False,
    )
    return found.returncode == 0


@unittest.skipUnless(playwright_available(), "node or Playwright is missing")
class Browser(FrontCase):
    def play(
        self, scenario: str, settings: str = "", **environment: str
    ) -> None:
        """Runs a scenario of browser.cjs while a worker serves."""
        worker = self.worker(settings, **environment)
        stop = threading.Event()

        def serve() -> None:
            while not stop.wait(0.05):
                worker.step()

        thread = threading.Thread(target=serve)
        thread.start()
        try:
            assert NODE is not None
            command = [NODE, str(TESTS / "browser.cjs"), scenario, self.site]
            if SCREENSHOTS:
                command.append(SCREENSHOTS)
            assert POLICY is not None
            played = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
                env=dict(os.environ, IANALYZE_WEB_CSP=POLICY.group(1)),
            )
        finally:
            stop.set()
            thread.join()
        self.assertEqual(played.returncode, 0, played.stderr)

    def test_archive_route(self) -> None:
        self.play("archive")
        self.assertEqual(self.leftovers(), [])

    def test_prompt_route(self) -> None:
        self.play("prompt")
        # The page had the server erase the result, without a button.
        self.assertEqual(self.leftovers(), [])

    def test_refused_game(self) -> None:
        self.play("refused")
        # The page had the server forget the refused request too.
        self.assertEqual(self.leftovers(), [])

    def test_questions_follow_the_game(self) -> None:
        self.play("questions")

    def test_settings_stay_in_the_browser(self) -> None:
        self.play("settings")

    def test_wait_reload_and_busy(self) -> None:
        self.play("waiting", FAKE_ENGINE_HANG="1")

    def test_unfinished_game(self) -> None:
        self.play("unfinished")
        self.assertEqual(self.leftovers(), [])

    def test_result_written_twice(self) -> None:
        self.play("doubled")
        self.assertEqual(self.leftovers(), [])

    def test_game_opened_from_a_file(self) -> None:
        self.play("file")
        self.assertEqual(self.leftovers(), [])

    def test_reload_just_after_the_end(self) -> None:
        self.play("ended", "leave_grace = 2")
        # The page came back, took its result, and had it erased.
        self.assertEqual(self.leftovers(), [])

    def test_tab_closed_while_it_takes_its_archive(self) -> None:
        self.play("leaving", "leave_grace = 2")
        self.assertEqual(self.leftovers(), [])

    def test_server_that_does_not_answer(self) -> None:
        self.play("silent", FAKE_ENGINE_HANG="1")

    def test_archive_that_never_arrives(self) -> None:
        self.play("stalled")

    def test_closed_tab_stops_its_analysis(self) -> None:
        self.play("closing", "leave_grace = 2", FAKE_ENGINE_HANG="1")
        self.assertEqual(self.leftovers(), [])
        self.assertFalse(self.engine_alive())

    def test_page_under_the_content_security_policy(self) -> None:
        self.play("policy")

    def test_archive_under_the_content_security_policy(self) -> None:
        self.play("policyArchive")


if __name__ == "__main__":
    unittest.main()
