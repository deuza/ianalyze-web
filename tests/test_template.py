"""The prompt templates: those of the repository, and the refusals."""

import unittest

from ianalyze_web.template import (
    PROMPT_CONDITIONS,
    PROMPT_GAME_MARKER,
    PROMPT_VALUES,
    check_template,
    read_template,
    render_template,
    template_path,
    text_lines,
)


class Templates(unittest.TestCase):
    def test_templates_of_the_repository(self) -> None:
        for prompt_only in (False, True):
            with self.subTest(prompt_only=prompt_only):
                path = template_path(prompt_only)
                check_template(read_template(path), str(path))

    def test_every_known_condition_is_used(self) -> None:
        # A condition that no template tests is computed for nothing: it
        # does not come back without a template that needs it.
        used = set()
        for prompt_only in (False, True):
            for line in read_template(template_path(prompt_only)).split("\n"):
                words = line.split()
                if words[:2] == ["#!", "if"]:
                    used.add(words[-1])
        self.assertEqual(used, set(PROMPT_CONDITIONS))

    def test_short_template_places_the_game(self) -> None:
        template = read_template(template_path(True))
        self.assertTrue(
            any(PROMPT_GAME_MARKER in line for line in text_lines(template))
        )

    def test_render(self) -> None:
        conditions = dict.fromkeys(PROMPT_CONDITIONS, False)
        values = dict.fromkeys(PROMPT_VALUES, "x")
        text = (
            "#! note never copied\nfor {{SIDE}}\n#! if EXPLORER\nyes\n"
            "#! else\nno\n#! end\n"
        )
        values["SIDE"] = "White"
        self.assertEqual(
            render_template(text, conditions, values, "t"), "for White\nno\n"
        )
        conditions["EXPLORER"] = True
        self.assertEqual(
            render_template(text, conditions, values, "t"), "for White\nyes\n"
        )

    def test_eval_commands(self) -> None:
        # Both prompts ask for the evaluation of each move as an [%eval]
        # command, which chess software reads to draw its graph. No line
        # of a rendered prompt starts with a %, whatever the conditions:
        # an LLM that copies an example must not learn that form.
        values = dict.fromkeys(PROMPT_VALUES, "x")
        cases = [
            dict.fromkeys(PROMPT_CONDITIONS, False),
            dict.fromkeys(PROMPT_CONDITIONS, True),
        ]
        for name in PROMPT_CONDITIONS:
            cases.append(dict(cases[0], **{name: True}))
        for prompt_only in (False, True):
            path = template_path(prompt_only)
            template = read_template(path)
            for conditions in cases:
                with self.subTest(prompt_only=prompt_only, **conditions):
                    text = render_template(
                        template, conditions, values, str(path)
                    )
                    self.assertIn("[%eval 0.23]", text)
                    self.assertIn("[%eval -1.20]", text)
                    self.assertIn("[%eval #3]", text)
                    # The move that gives mate and a null move get none.
                    self.assertIn('"#+0"', text)
                    self.assertIn('"#-0"', text)
                    for line in text.split("\n"):
                        self.assertFalse(line.startswith("%"), line)

    def test_eval_commands_stop_with_the_engine(self) -> None:
        # With --stockfish-moves, the plies that the engine did not
        # evaluate get no command: the full prompt says so.
        path = template_path(False)
        template = read_template(path)
        values = dict.fromkeys(PROMPT_VALUES, "x")
        values["PLIES_EVALUATED"] = "40"
        sentence = "The engine evaluated only the first 40 plies"
        for partial in (False, True):
            conditions = dict.fromkeys(PROMPT_CONDITIONS, False)
            conditions["PARTIAL_COVERAGE"] = partial
            text = render_template(template, conditions, values, str(path))
            self.assertIn("=== EVAL COMMANDS ===", text)
            self.assertEqual(sentence in text, partial)

    def test_full_prompt_names_this_application(self) -> None:
        template = read_template(template_path(False))
        self.assertIn("Prompt produced by ianalyze-web v{{VERSION}}", template)

    def test_refusals(self) -> None:
        for text in (
            "{{NOPE}}\n",
            "{{ SIDE }}\n",
            "#! if NOPE\nx\n#! end\n",
            "#! if EXPLORER\nx\n",
            "#! end\n",
            "#! si EXPLORER\n",
            "#! note only a note\n",
            "x\n#! else\n",
        ):
            with self.subTest(text=text):
                with self.assertRaises(SystemExit) as stop:
                    check_template(text, "t.txt")
                self.assertIn("t.txt", str(stop.exception.code))


if __name__ == "__main__":
    unittest.main()
