"""The server settings: defaults, file, bounds."""

import contextlib
import io
import pathlib
import tempfile
import unittest

from ianalyze_web.__main__ import main
from ianalyze_web.config import Config, check_config, read_config
from tests.helpers import (
    FAKE_TOKEN,
    write_catalog,
    write_fake_engine,
    write_token,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent


class ReadConfig(unittest.TestCase):
    def read(self, text: str) -> Config:
        with tempfile.TemporaryDirectory() as folder:
            file = pathlib.Path(folder) / "conf.ini"
            file.write_text(text, encoding="utf-8")
            return read_config(str(file))

    def test_defaults(self) -> None:
        for config in (
            read_config(None),
            read_config("/nonexistent/x.ini"),
            self.read(""),
        ):
            self.assertEqual(
                (config.depth, config.multipv, config.hash), (18, 3, 256)
            )
            self.assertEqual(config.database, "lichess")
            self.assertEqual(
                config.speeds, "bullet,blitz,rapid,classical,correspondence"
            )
            self.assertEqual(config.pause, 2.0)
            self.assertTrue(config.enabled)

    def test_file(self) -> None:
        config = self.read(
            "[engine]\ndepth = 12\nthreads = 2\nstockfish = /x/sf\n"
            "[explorer]\nenabled = no\nspeeds = RAPID, blitz ,rapid\n"
            "min_frequency = 2.5\n[limits]\nmax_game_plies = 80\n"
        )
        self.assertEqual((config.depth, config.threads), (12, 2))
        self.assertEqual(config.stockfish, "/x/sf")
        self.assertFalse(config.enabled)
        self.assertEqual(config.speeds, "blitz,rapid")
        self.assertEqual(config.min_frequency, 2.5)
        self.assertEqual(config.max_game_plies, 80)

    def test_worker_section(self) -> None:
        config = self.read(
            "[worker]\nexchange_dir = /x/run\nheartbeat_timeout = 60\n"
        )
        self.assertEqual(config.exchange_dir, "/x/run")
        self.assertEqual(config.heartbeat_timeout, 60)
        self.assertEqual(
            (config.job_timeout, config.result_ttl, config.explorer_rest),
            (14400, 900, 900),
        )
        self.assertEqual((config.stop_grace, config.leave_grace), (15, 15))

    def test_percent_is_a_plain_character(self) -> None:
        self.assertEqual(
            self.read("[engine]\nstockfish = /x/%s\n").stockfish, "/x/%s"
        )

    def test_refusals(self) -> None:
        for text in (
            "depth = 12\n",
            "[engine\ndepth = 12\n",
            "[motor]\ndepth = 12\n",
            "[engine]\ndeepth = 12\n",
            "[engine]\npause = 3\n",
            "[engine]\ndepth = deep\n",
            "[engine]\ndepth = 0\n",
            "[engine]\ndepth = 61\n",
            "[engine]\nhash = 0\n",
            "[engine]\npv_length = -1\n",
            "[explorer]\npause = 1.9\n",
            "[explorer]\npause = nan\n",
            "[explorer]\nmin_frequency = 101\n",
            "[explorer]\nmin_frequency = inf\n",
            "[explorer]\ndatabase = other\n",
            "[explorer]\nspeeds = slow\n",
            "[explorer]\nratings = ,\n",
            "[explorer]\ndatabase = masters\nspeeds = blitz\n",
            "[explorer]\nenabled = perhaps\n",
            "[limits]\nmax_pgn_bytes = 0\n",
            "[limits]\nmax_game_plies = 0\n",
            "[worker]\nheartbeat_timeout = 0\n",
            "[worker]\nresult_ttl = 0\n",
            "[worker]\nstop_grace = soon\n",
            "[worker]\nleave_grace = 0\n",
            "[worker]\nexchange_dir = run/ianalyze-web\n",
            "[worker]\nexchange_dir =\n",
            "[worker]\nunknown = 1\n",
        ):
            with self.subTest(text=text):
                with self.assertRaises(SystemExit) as stop:
                    self.read(text)
                self.assertIn("Configuration", str(stop.exception.code))

    def test_masters_has_no_filters(self) -> None:
        config = check_config(Config(database="masters"))
        self.assertIsNone(config.speeds)
        self.assertIsNone(config.ratings)

    def test_collection_parameters(self) -> None:
        parameters = check_config(
            Config(enabled=False)
        ).collection_parameters()
        self.assertTrue(parameters["no_explorer"])
        self.assertEqual(parameters["depth"], 18)
        self.assertNotIn("max_pgn_bytes", parameters)


class CheckInstallation(unittest.TestCase):
    """check-config says what an analysis would miss on the machine."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = pathlib.Path(folder.name)

    def check(self, settings: str) -> tuple[int, str]:
        file = self.tmp / "conf.ini"
        file.write_text(settings, encoding="utf-8")
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            code = main(["check-config", "--config", str(file)])
        return code, said.getvalue()

    def test_everything_is_there(self) -> None:
        code, said = self.check(
            "[engine]\nstockfish = %s\n[explorer]\ntoken_file = %s\n"
            "catalog = %s\n"
            % (
                write_fake_engine(self.tmp),
                write_token(self.tmp),
                write_catalog(self.tmp),
            )
        )
        self.assertEqual(code, 0, said)
        for name in ("Stockfish", "Lichess token", "Catalog of openings"):
            self.assertIn("%s: ready." % name, said)
        # The token is read, never shown.
        self.assertNotIn(FAKE_TOKEN, said)
        # The installation guide shows these lines, in both languages.
        for name in ("INSTALL.md", "INSTALL.fr.md"):
            guide = (ROOT / "deploy" / name).read_text(encoding="utf-8")
            self.assertIn("\n".join(said.splitlines()[1:]) + "\n```", guide)

    def test_no_engine(self) -> None:
        code, said = self.check(
            "[engine]\nstockfish = %s\n[explorer]\nenabled = no\n"
            % (self.tmp / "absent")
        )
        self.assertEqual(code, 1)
        self.assertIn("Stockfish: Stockfish not found", said)
        self.assertIn("apt install stockfish", said)

    def test_explorer_disabled_needs_neither_token_nor_catalog(self) -> None:
        code, said = self.check(
            "[engine]\nstockfish = %s\n[explorer]\nenabled = no\n"
            "token_file = %s\ncatalog = %s\n"
            % (
                write_fake_engine(self.tmp),
                self.tmp / "absent",
                self.tmp / "nowhere",
            )
        )
        self.assertEqual(code, 0, said)
        self.assertIn("Explorer: disabled", said)
        self.assertNotIn("token:", said)

    def test_empty_token_and_no_catalog_are_both_told(self) -> None:
        token = self.tmp / "token"
        token.write_text("", encoding="ascii")
        token.chmod(0o600)
        code, said = self.check(
            "[engine]\nstockfish = %s\n[explorer]\ntoken_file = %s\n"
            "catalog = %s\n"
            % (write_fake_engine(self.tmp), token, self.tmp / "nowhere")
        )
        self.assertEqual(code, 1)
        self.assertIn("Stockfish: ready.", said)
        self.assertIn("Lichess token: The file", said)
        self.assertIn("Catalog of openings: Opening catalog missing", said)
        self.assertIn("install-catalog", said)


if __name__ == "__main__":
    unittest.main()
