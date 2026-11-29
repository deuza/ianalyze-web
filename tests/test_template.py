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
