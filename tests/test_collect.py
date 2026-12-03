"""A whole collection, with the fake engine and the fake explorer."""

import json
import unittest
import unittest.mock
import zipfile

from ianalyze_web import USER_AGENT, VERSION
from ianalyze_web.answers import parse_answers
from ianalyze_web.collect import Refusal, ServiceError, collect
from ianalyze_web.source import extract_id, side_in_address

from .helpers import FAKE_TOKEN, GAME, CollectionCase, FakeExplorer

ANSWERS = {
    "usernames": "MyUsername",
    "rating": "1500",
    "usual_time_control": "15+10",
    "goal": "the early queen sortie",
}


class Routes(CollectionCase):
    def test_summary_tells_why_the_explorer_rests(self) -> None:
        # After an HTTP 429 the worker has the next collections leave
        # Lichess alone: the data must not say "disabled".
        result = collect(
            self.config(enabled=True),
            parse_answers(ANSWERS),
            self.out,
            pgn=GAME,
            resting=True,
        )
        assert result.archive is not None
        with zipfile.ZipFile(result.archive) as archive:
            folder = result.archive.name[: -len(".zip")]
            summary = archive.read(folder + "/summary.md").decode("utf-8")
        self.assertIn(
            "Explorer collection not done: left alone after an HTTP 429 "
            "of Lichess.",
            summary,
        )
        self.assertEqual(FakeExplorer.requests, [])

    def test_archive_and_prompt(self) -> None:
        result = collect(
            self.config(), parse_answers(ANSWERS), self.out, pgn=GAME
        )
        assert result.archive is not None
        self.assertEqual(
            sorted(p.name for p in self.out.iterdir()),
            sorted([result.archive.name, result.prompt.name]),
        )
        folder = result.archive.name[: -len(".zip")]
        self.assertRegex(folder, r"^analysis-game-\d{8}-\d{6}$")
        self.assertEqual(result.prompt.name, folder + ".prompt.txt")
        with zipfile.ZipFile(result.archive) as archive:
            self.assertIsNone(archive.testzip())
            names = sorted(archive.namelist())
            files = {
                n: archive.read(n).decode("utf-8")
                for n in names
                if not n.endswith("/")
            }
        self.assertEqual(
            sorted(n[len(folder) + 1 :] for n in files),
            [
                "collection.json",
                "context.md",
                "game.pgn",
                "stockfish/evaluations.json",
                "summary.md",
            ],
        )
        self.assertEqual(files[folder + "/game.pgn"], GAME.decode())

        evaluations = json.loads(files[folder + "/stockfish/evaluations.json"])
        self.assertEqual([e["ply"] for e in evaluations], list(range(1, 10)))
        self.assertEqual(evaluations[0]["side_to_move"], "White")
        self.assertEqual(len(evaluations[0]["best"]), 3)

        parameters = json.loads(files[folder + "/collection.json"])
        self.assertEqual(parameters["source"], "pasted PGN")
        self.assertEqual(parameters["usernames"], ["MyUsername"])
        self.assertEqual(parameters["side"]["side"], "White")
        self.assertEqual(parameters["depth"], 4)
        self.assertIs(parameters["token_present"], False)
        self.assertIs(parameters["no_explorer"], True)
        self.assertEqual(parameters["prompt_written"], result.prompt.name)
        # Of each path of the server, the archive only carries the name:
        # the player learns which engine ran, not where it is kept.
        self.assertEqual(parameters["stockfish"], "fakefish")
        self.assertEqual(parameters["token_file"], "token")
        for name, text in files.items():
            with self.subTest(name=name):
                self.assertNotIn(str(self.tmp), text)

        summary = files[folder + "/summary.md"]
        self.assertIn("Engine: `fakefish`, depth 4", summary)
        self.assertIn(
            "Explorer collection not done: disabled in the configuration "
            "of the server.",
            summary,
        )
        self.assertIn("## Analysis instructions", summary)
        self.assertIn("the early queen sortie", summary)
        self.assertIn(
            "Explorer collection not done: disabled in the "
            "configuration of the server.",
            summary,
        )

        prompt = result.prompt.read_text(encoding="utf-8")
        self.assertIn("Prompt produced by ianalyze-web v%s" % VERSION, prompt)
        self.assertIn("for the archive %s" % result.archive.name, prompt)
        self.assertNotIn("{{", prompt)
        self.assertNotIn("#!", prompt)
        self.assertFalse(self.engine_alive())
        self.assertEqual(self.steps[-1], ("stockfish", 9, 9))

    def test_prompt_only(self) -> None:
        result = collect(
            self.config(),
            parse_answers(ANSWERS),
            self.out,
            pgn=GAME,
            prompt_only=True,
        )
        self.assertIsNone(result.archive)
        self.assertEqual(
            [p.name for p in self.out.iterdir()], [result.prompt.name]
        )
        prompt = result.prompt.read_text(encoding="utf-8")
        self.assertIn("1. e4 e5 2. Nf3 Nc6", prompt)
        self.assertIn("the early queen sortie", prompt)
        self.assertNotIn("{{", prompt)

    def test_language_of_the_analysis(self) -> None:
        # The language is written in the prompt, and nowhere else: the
        # archive of a game is the same in every language.
        asked = "This prompt is written in English, your answer is not"
        for prompt_only in (False, True):
            with self.subTest(prompt_only=prompt_only):
                prompts = {}
                for code in ("", "en", "fr"):
                    out = self.out / ("%s-%s" % (prompt_only, code))
                    out.mkdir(parents=True)
                    result = collect(
                        self.config(),
                        parse_answers(dict(ANSWERS, language=code)),
                        out,
                        pgn=GAME,
                        prompt_only=prompt_only,
                    )
                    text = result.prompt.read_text(encoding="utf-8")
                    # The name of the archive carries the time.
                    if result.archive is not None:
                        text = text.replace(result.archive.name, "ARCHIVE")
                    prompts[code] = text
                self.assertEqual(prompts[""], prompts["en"])
                self.assertIn("detailed, in English, ", prompts["en"])
                self.assertNotIn(asked, prompts["en"])
                self.assertNotIn("French", prompts["en"])
                self.assertIn("detailed, in French, ", prompts["fr"])
                self.assertIn(asked, prompts["fr"])
                self.assertNotIn("detailed, in English", prompts["fr"])
                self.assertNotIn("is in English", prompts["fr"])
                self.assertNotIn("{{", prompts["fr"])

    def prompt_for(self, name: str, prompt_only: bool, **chosen: str) -> str:
        out = self.out / name
        out.mkdir(parents=True)
        result = collect(
            self.config(),
            parse_answers(dict(ANSWERS, **chosen)),
            out,
            pgn=GAME,
            prompt_only=prompt_only,
        )
        text = result.prompt.read_text(encoding="utf-8")
        self.assertNotIn("{{", text)
        # The name of the archive carries the time.
        if result.archive is not None:
            text = text.replace(result.archive.name, "ARCHIVE")
        return text

    def test_choices_about_the_analysis(self) -> None:
        for prompt_only in (False, True):
            with self.subTest(prompt_only=prompt_only):
                plain = self.prompt_for("plain-%s" % prompt_only, prompt_only)
                # The defaults, said aloud, change nothing.
                self.assertEqual(
                    plain,
                    self.prompt_for(
                        "said-%s" % prompt_only,
                        prompt_only,
                        formality="",
                        commentary="standard",
                        tone="friendly",
                    ),
                )
                self.assertIn("in a friendly tone", plain)
                self.assertNotIn("Direct means", plain)
                self.assertNotIn("form of address", plain)
                # English has a single form of address: the choice is
                # left out there.
                self.assertEqual(
                    plain,
                    self.prompt_for(
                        "en-%s" % prompt_only, prompt_only, formality="formal"
                    ),
                )

                chosen = self.prompt_for(
                    "chosen-%s" % prompt_only,
                    prompt_only,
                    language="fr",
                    formality="informal",
                    commentary="light",
                    tone="direct",
                )
                self.assertIn("in a direct tone", chosen)
                self.assertNotIn("friendly", chosen)
                self.assertIn("Direct means that you say plainly", chosen)
                self.assertIn(
                    '"You" stands for the informal form of address (tu in '
                    "French, du in German),",
                    chosen,
                )
                self.assertNotIn("choose it once", chosen)
                if prompt_only:
                    self.assertIn("- comment on few moves:", chosen)
                    self.assertNotIn("- comment on few moves:", plain)
                else:
                    self.assertIn("Aim for 8 to 12 commented moves", chosen)
                    self.assertIn("3 to 5 over the", chosen)
                    self.assertIn("Aim for 15 to 25 commented moves", plain)

                detailed = self.prompt_for(
                    "detailed-%s" % prompt_only,
                    prompt_only,
                    language="fr",
                    formality="formal",
                    commentary="detailed",
                )
                self.assertIn("the formal form of address (vous in", detailed)
                self.assertIn(
                    "- comment on most of the moves"
                    if prompt_only
                    else "Aim for 25 to 40 commented moves",
                    detailed,
                )

    def test_filled_tags_keep_the_original(self) -> None:
        pgn = GAME.replace(b'[Black "Opponent"]', b'[Black "?"]')
        result = collect(
            self.config(),
            parse_answers({"side": "w", "opponent_name": "Bob"}),
            self.out,
            pgn=pgn,
        )
        assert result.archive is not None
        with zipfile.ZipFile(result.archive) as archive:
            names = [
                n.split("/", 1)[1]
                for n in archive.namelist()
                if not n.endswith("/")
            ]
            folder = result.archive.name[: -len(".zip")]
            game = archive.read(folder + "/game.pgn").decode()
            original = archive.read(folder + "/game-original.pgn")
        self.assertIn("game-original.pgn", names)
        self.assertIn('[Black "Bob"]', game)
        self.assertEqual(original, pgn)

    def test_converted_encoding_is_reported(self) -> None:
        pgn = GAME.replace(b"Opponent", "Noël".encode("cp1252"))
        result = collect(self.config(), parse_answers({}), self.out, pgn=pgn)
        assert result.archive is not None
        with zipfile.ZipFile(result.archive) as archive:
            folder = result.archive.name[: -len(".zip")]
            summary = archive.read(folder + "/summary.md").decode()
            game = archive.read(folder + "/game.pgn").decode()
        self.assertIn("Noël", game)
        self.assertIn("converted to UTF-8", summary)


class Refusals(CollectionCase):
    def refused(
        self,
        pgn: bytes | None = None,
        source: str | None = None,
        settings: dict | None = None,
    ) -> str:
        with self.assertRaises(Refusal) as refusal:
            collect(
                self.config(**(settings or {})),
                parse_answers({}),
                self.out,
                pgn=pgn,
                source=source,
            )
        # Nothing is written for a refused request.
        self.assertEqual(list(self.out.iterdir()), [])
        return str(refusal.exception)

    def test_not_a_pgn(self) -> None:
        self.assertIn("Corrupt PGN", self.refused(pgn=b"hello, world"))

    def test_illegal_move(self) -> None:
        self.assertIn("Ke3", self.refused(pgn=b"1. e4 e5 2. Ke3 *\n"))

    def test_too_large(self) -> None:
        message = self.refused(pgn=GAME, settings={"max_pgn_bytes": 50})
        self.assertEqual(message, "PGN too large: 50 bytes at most.")

    def test_too_long(self) -> None:
        message = self.refused(pgn=GAME, settings={"max_game_plies": 8})
        self.assertEqual(
            message, "Game too long: 9 plies, 8 at most on this server."
        )

    def test_unknown_encoding(self) -> None:
        self.assertIn(
            "encoding not recognized", self.refused(pgn=GAME + b"\x81")
        )

    def test_source_not_understood(self) -> None:
        for source in ("", "nothing", "../../etc/passwd", "abcdefg"):
            with self.subTest(source=source):
                self.assertIn(
                    "Source not understood", self.refused(source=source)
                )

    def test_url_outside_lichess(self) -> None:
        for source in (
            "https://example.org/abcdefgh",
            "https://lichess.org/study/abcdefgh",
            "https://lichess.org/training",
        ):
            with self.subTest(source=source):
                self.assertIn(
                    "URL not recognized as a Lichess game",
                    self.refused(source=source),
                )

    def test_lichess_source_is_downloaded(self) -> None:
        with unittest.mock.patch(
            "ianalyze_web.collect.download_pgn", return_value=GAME.decode()
        ) as download:
            result = collect(
                self.config(),
                parse_answers({}),
                self.out,
                source="https://lichess.org/AbCdEfGh/black",
            )
        download.assert_called_once_with("AbCdEfGh", 30)
        assert result.archive is not None
        self.assertTrue(result.archive.name.startswith("analysis-AbCdEfGh-"))


class LichessAddress(CollectionCase):
    def test_forms_of_the_address(self) -> None:
        for source, identifier in (
            ("AbCdEfGh", "AbCdEfGh"),
            ("AbCdEfGhIjKl", "AbCdEfGh"),
            ("https://lichess.org/AbCdEfGh", "AbCdEfGh"),
            ("https://lichess.org/AbCdEfGh/black", "AbCdEfGh"),
            ("https://lichess.org/AbCdEfGhIjKl", "AbCdEfGh"),
            ("https://lichess.org/game/AbCdEfGh", "AbCdEfGh"),
            ("https://lichess.org/game/AbCdEfGh/white", "AbCdEfGh"),
            ("https://lichess.org/game/AbCdEfGhIjKl", "AbCdEfGh"),
            ("https://lichess.org/game/export/AbCdEfGh", "AbCdEfGh"),
            ("https://lichess.org/embed/game/AbCdEfGh", "AbCdEfGh"),
            (" https://www.lichess.org/game/AbCdEfGh ", "AbCdEfGh"),
            ("https://lichess.org/game/training", None),
            ("https://lichess.org/game", None),
            ("https://lichess.org/game/short", None),
            ("https://lichess.org/study/AbCdEfGh", None),
            ("https://lichess.org.evil.example/game/AbCdEfGh", None),
            ("https://example.org/game/AbCdEfGh", None),
        ):
            with self.subTest(source=source):
                self.assertEqual(extract_id(source), identifier)

    def test_side_in_the_address(self) -> None:
        for source, side in (
            ("https://lichess.org/AbCdEfGh/black", "Black"),
            ("https://lichess.org/game/AbCdEfGh/white", "White"),
            ("https://lichess.org/game/AbCdEfGh/BLACK", "Black"),
            ("https://lichess.org/game/AbCdEfGh", None),
            ("https://lichess.org/AbCdEfGh", None),
            ("AbCdEfGh", None),
            ("https://example.org/AbCdEfGh/black", None),
            ("https://lichess.org/study/AbCdEfGh/black", None),
        ):
            with self.subTest(source=source):
                self.assertEqual(side_in_address(source), side)

    def collected_side(self, source: str, **answers: str) -> dict:
        with unittest.mock.patch(
            "ianalyze_web.collect.download_pgn", return_value=GAME.decode()
        ):
            result = collect(
                self.config(), parse_answers(answers), self.out, source=source
            )
        assert result.archive is not None
        with zipfile.ZipFile(result.archive) as archive:
            folder = result.archive.name[: -len(".zip")]
            return json.loads(archive.read(folder + "/collection.json"))[
                "side"
            ]

    def test_address_gives_the_side_when_nothing_else_does(self) -> None:
        side = self.collected_side("https://lichess.org/game/AbCdEfGh/black")
        self.assertEqual((side["side"], side["origin"]), ("Black", "declared"))

    def test_answer_wins_over_the_address(self) -> None:
        side = self.collected_side(
            "https://lichess.org/game/AbCdEfGh/black", side="white"
        )
        self.assertEqual(side["side"], "White")

    def test_tags_win_over_the_address(self) -> None:
        side = self.collected_side(
            "https://lichess.org/game/AbCdEfGh/black", usernames="MyUsername"
        )
        self.assertEqual(
            (side["side"], side["origin"]),
            ("White", "deduced from the headers"),
        )

    def test_no_side_without_any_of_them(self) -> None:
        side = self.collected_side("https://lichess.org/game/AbCdEfGh")
        self.assertIsNone(side["side"])


class ServiceErrors(CollectionCase):
    def failed(self, **settings: object) -> str:
        with self.assertRaises(ServiceError) as error:
            collect(
                self.config(**settings), parse_answers({}), self.out, pgn=GAME
            )
        return str(error.exception)

    def test_engine_missing(self) -> None:
        self.assertIn(
            "Stockfish not found",
            self.failed(stockfish=str(self.tmp / "absent")),
        )
        self.assertEqual(list(self.out.iterdir()), [])

    def test_engine_option_out_of_bounds(self) -> None:
        self.assertIn(
            "out of the bounds of the engine", self.failed(multipv=6)
        )
        self.assertFalse(self.engine_alive())

    def test_token_missing(self) -> None:
        self.assertIn(
            "Token missing",
            self.failed(enabled=True, token_file=str(self.tmp / "absent")),
        )

    def test_catalog_missing(self) -> None:
        self.assertIn(
            "Opening catalog missing",
            self.failed(enabled=True, catalog=str(self.tmp / "absent")),
        )


@unittest.mock.patch("ianalyze_web.explorer.time.sleep")
class WithExplorer(CollectionCase):
    def test_explorer(self, sleep: unittest.mock.Mock) -> None:
        result = collect(
            self.config(enabled=True, exhaustive=True),
            parse_answers(ANSWERS),
            self.out,
            pgn=GAME,
        )
        self.assertFalse(result.rate_limited)
        self.assertEqual(
            [len(r["played"]) for r in FakeExplorer.requests], list(range(9))
        )
        # The pause is observed between two requests, not before the first.
        self.assertEqual(sleep.call_count, 8)
        sleep.assert_called_with(2.0)
        for request in FakeExplorer.requests:
            self.assertEqual(request["authorization"], "Bearer " + FAKE_TOKEN)
            self.assertEqual(request["agent"], USER_AGENT)
        assert result.archive is not None
        with zipfile.ZipFile(result.archive) as archive:
            names = archive.namelist()
            for name in names:
                self.assertNotIn(FAKE_TOKEN.encode(), archive.read(name))
            folder = result.archive.name[: -len(".zip")]
            parameters = json.loads(archive.read(folder + "/collection.json"))
        self.assertEqual(
            sum(1 for n in names if "/explorer/" in n and n[-1] != "/"), 9
        )
        self.assertIs(parameters["token_present"], True)
        self.assertNotIn(FAKE_TOKEN, result.prompt.read_text(encoding="utf-8"))
        self.assertNotIn(FAKE_TOKEN, "\n".join(self.log))
        self.assertIn(("explorer", 1, 9), self.steps)

    def test_first_429_stops_the_explorer(
        self, sleep: unittest.mock.Mock
    ) -> None:
        FakeExplorer.refuse = {3: 429}
        result = collect(
            self.config(enabled=True, exhaustive=True),
            parse_answers(ANSWERS),
            self.out,
            pgn=GAME,
        )
        self.assertTrue(result.rate_limited)
        # One request for the refused ply, none after it, and no pause of
        # one minute before a second try.
        self.assertEqual(
            [len(r["played"]) for r in FakeExplorer.requests], [0, 1, 2, 3]
        )
        self.assertNotIn(unittest.mock.call(60), sleep.call_args_list)
        # The engine evaluates the whole game all the same.
        self.assertEqual(self.steps[-1], ("stockfish", 9, 9))
        assert result.archive is not None

    def test_401_stops_everything_before_the_engine(
        self, _sleep: unittest.mock.Mock
    ) -> None:
        FakeExplorer.refuse = {0: 401}
        with self.assertRaises(ServiceError) as error:
            collect(
                self.config(enabled=True),
                parse_answers(ANSWERS),
                self.out,
                pgn=GAME,
            )
        self.assertIn("HTTP 401", str(error.exception))
        self.assertNotIn(FAKE_TOKEN, str(error.exception))
        self.assertFalse(self.pid_file.exists() and self.engine_alive())
        self.assertNotIn("stockfish", [s[0] for s in self.steps])
        self.assertEqual([p.name for p in self.out.iterdir() if p.suffix], [])


if __name__ == "__main__":
    unittest.main()
