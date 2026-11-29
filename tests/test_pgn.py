"""The PGN: what is read, and what is refused rather than analyzed wrong."""

import unittest

from ianalyze_web import progress
from ianalyze_web.pgn import UNFINISHED, load_game
from ianalyze_web.text import decode_bytes

from .helpers import GAME, TESTS

#: The shortest stalemate known, ten moves, without a result.
STALEMATE = (
    "1. e3 a5 2. Qh5 Ra6 3. Qxa5 h5 4. h4 Rah6 5. Qxc7 f6 "
    "6. Qxd7+ Kf7 7. Qxb7 Qd3 8. Qxb8 Qh7 9. Qxc8 Kg6 10. Qe6 *"
)


class LoadGame(unittest.TestCase):
    def test_short_game(self) -> None:
        game = load_game(GAME.decode())
        self.assertEqual(len(list(game.mainline_moves())), 9)
        self.assertEqual(game.headers["White"], "MyUsername")

    def test_result_written_twice(self) -> None:
        # As chess-mail.com writes its games: no empty line after the
        # tags, long notation, the result twice, mixed line endings.
        text = (
            '[White "A"]\r\n[Black "B"]\r\n[Result "0-1"]\r\n[ECO ""]\r\n'
            "1.e4 e5\r\n2.Ng1f3 Nb8c6\r\n0-1\r\n\n\r0-1"
        )
        # The log goes to a sink: without one it would be written among
        # the dots of the test run.
        said: list[str] = []
        progress.set_sinks(said.append, lambda *step: None)
        self.addCleanup(progress.set_sinks)
        game = load_game(text)
        self.assertEqual(len(list(game.mainline_moves())), 4)
        self.assertEqual(game.headers["Result"], "0-1")
        self.assertEqual(len(said), 1)
        self.assertIn("Result repeated at the end of the file", said[0])

    def test_unfinished_game_is_refused(self) -> None:
        for text in (
            "1. e4 e5 2. Nf3 Nc6 *",
            "1. e4 e5 2. Nf3 Nc6",
            '[Result "*"]\n\n1. e4 e5 *',
        ):
            with self.subTest(text=text):
                with self.assertRaises(SystemExit) as stop:
                    load_game(text)
                self.assertEqual(stop.exception.code, UNFINISHED)
                # The refusal does not say how to get around it.
                for word in ("1-0", "0-1", "1/2", "write", "result"):
                    self.assertNotIn(word, UNFINISHED)

    def test_finished_games(self) -> None:
        for text, result in (
            # The result after the moves, without a tag, or under a tag
            # that does not know it yet.
            ("1. e4 e5 1-0", "1-0"),
            ('[Result "*"]\n\n1. e4 e5 0-1', "0-1"),
            ('[Result "1/2-1/2"]\n\n1. e4 e5 *', "1/2-1/2"),
            # Over on the board, whatever the text says: a mate, a
            # stalemate.
            ("1. f3 e5 2. g4 Qh4# *", "*"),
            (STALEMATE, "*"),
        ):
            with self.subTest(text=text):
                self.assertEqual(load_game(text).headers["Result"], result)

    def test_tricky_game(self) -> None:
        text = decode_bytes((TESTS / "test.pgn").read_bytes())[0]
        game = load_game(text)
        self.assertEqual(game.headers["Black"], "Müller, Noël")

    def test_refused_games(self) -> None:
        files = sorted((TESTS / "refused").glob("*.pgn"))
        self.assertEqual(len(files), 7)
        for file in files:
            with self.subTest(file=file.name):
                text = decode_bytes(file.read_bytes())[0]
                with self.assertRaises(SystemExit) as stop:
                    load_game(text)
                self.assertIsInstance(stop.exception.code, str)

    def test_french_notation_names_the_word(self) -> None:
        text = (TESTS / "refused" / "french-notation.pgn").read_text(
            encoding="utf-8"
        )
        with self.assertRaises(SystemExit) as stop:
            load_game(text)
        self.assertIn("Cf3", str(stop.exception.code))

    def test_illegal_move(self) -> None:
        with self.assertRaises(SystemExit) as stop:
            load_game("1. e4 e5 2. Ke3 *\n")
        self.assertIn("Ke3", str(stop.exception.code))

    def test_dots_alone_between_the_moves(self) -> None:
        # What some programs write between the move of White and that of
        # Black: python-chess skips these dots, and so does the check.
        for text in (
            "1.e4 . c6   2.d4 . d5   3.Nb1c3 . e6   4.Ng1f3 . Nb8d7 1-0",
            "1. e4 ... c6 2. d4 ... d5 0-1",
        ):
            with self.subTest(text=text):
                game = load_game(text)
                moves = [move.uci() for move in game.mainline_moves()]
                self.assertEqual(moves[:4], ["e2e4", "c7c6", "d2d4", "d7d5"])
        # A dot does not make a word a move.
        with self.assertRaises(SystemExit) as stop:
            load_game("1. e4 . hello *")
        self.assertIn("hello", str(stop.exception.code))

    def test_empty(self) -> None:
        for text in ("", "\n\n", "hello"):
            with self.subTest(text=text), self.assertRaises(SystemExit):
                load_game(text)


class DecodeBytes(unittest.TestCase):
    def test_utf8(self) -> None:
        self.assertEqual(decode_bytes("Noël".encode())[:2], ("Noël", "utf-8"))

    def test_bom_and_crlf(self) -> None:
        text, encoding, remarks = decode_bytes(b"\xef\xbb\xbfa\r\nb\rc")
        self.assertEqual(text, "a\nb\nc")
        self.assertTrue(remarks)
        self.assertTrue(encoding.startswith("utf-8"))

    def test_cp1252(self) -> None:
        text, encoding, _remarks = decode_bytes("Noël".encode("cp1252"))
        self.assertEqual((text, encoding), ("Noël", "cp1252"))

    def test_utf16(self) -> None:
        text, _encoding, _remarks = decode_bytes("1. e4 e5".encode("utf-16"))
        self.assertEqual(text, "1. e4 e5")


if __name__ == "__main__":
    unittest.main()
