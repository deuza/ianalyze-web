"""The page, driven in a real browser: Chromium, through Playwright."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import unittest

from .helpers import TESTS
from .test_front import FrontCase

NODE = shutil.which("node")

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
            played = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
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

    def test_questions_follow_the_game(self) -> None:
        self.play("questions")

    def test_settings_stay_in_the_browser(self) -> None:
        self.play("settings")

    def test_wait_reload_and_busy(self) -> None:
        self.play("waiting", FAKE_ENGINE_HANG="1")

    def test_page_under_the_content_security_policy(self) -> None:
        self.play("policy")

    def test_archive_under_the_content_security_policy(self) -> None:
        self.play("policyArchive")


if __name__ == "__main__":
    unittest.main()
