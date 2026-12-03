"""What puts the application into service: the files of deploy/."""

import dataclasses
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

from ianalyze_web.answers import (
    ANSWER_FIELDS,
    CHOICES,
    COMMENTED_MOVES,
    LANGUAGES,
    MAX_ANSWER,
)
from ianalyze_web.config import Config, check_config, read_config
from ianalyze_web.worker import FRONT_PGN_MAX

from .helpers import TESTS

DEPLOY = TESTS.parent / "deploy"
APACHE = (DEPLOY / "apache2" / "ianalyze-web.conf").read_text(encoding="utf-8")
UNIT = (DEPLOY / "systemd" / "ianalyze-web.service").read_text(
    encoding="utf-8"
)
NGINX = (DEPLOY / "nginx" / "ianalyze-web.conf").read_text(encoding="utf-8")
INSTALL = (DEPLOY / "INSTALL.md").read_text(encoding="utf-8")
INSTALL_FR = (DEPLOY / "INSTALL.fr.md").read_text(encoding="utf-8")
SETTINGS = DEPLOY / "ianalyze-web.ini"


class SettingsFile(unittest.TestCase):
    def test_it_reads_as_the_defaults(self) -> None:
        self.assertEqual(read_config(str(SETTINGS)), check_config(Config()))

    def test_it_names_every_setting_at_its_default(self) -> None:
        text = SETTINGS.read_text(encoding="utf-8")
        written = dict(re.findall(r"^;(\w+) = (.*)$", text, re.MULTILINE))
        defaults = check_config(Config())
        self.assertEqual(
            sorted(written), sorted(f.name for f in dataclasses.fields(Config))
        )
        for name, value in written.items():
            if name in ("stockfish", "threads"):
                # Both depend on the machine.
                continue
            default = getattr(defaults, name)
            if isinstance(default, bool):
                default = "yes" if default else "no"
            self.assertEqual(value, str(default), name)

    def test_every_setting_can_be_switched_on(self) -> None:
        # The same file with each line uncommented is still accepted.
        text = SETTINGS.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as folder:
            file = pathlib.Path(folder) / "on.ini"
            file.write_text(
                re.sub(r"^;", "", text, flags=re.MULTILINE), encoding="utf-8"
            )
            config = read_config(str(file))
        self.assertEqual(config.depth, 18)
        self.assertEqual(config.exchange_dir, "/run/ianalyze-web")


class Unit(unittest.TestCase):
    def setting(self, name: str) -> str:
        found = re.findall(r"^%s=(.*)$" % name, UNIT, re.MULTILINE)
        self.assertEqual(len(found), 1, name)
        return found[0]

    def test_dedicated_user(self) -> None:
        self.assertEqual(self.setting("User"), "ianalyze-web")
        self.assertEqual(self.setting("Group"), "ianalyze-web")

    def test_exchange_directory_is_the_default_one(self) -> None:
        self.assertEqual(
            "/run/" + self.setting("RuntimeDirectory"), Config().exchange_dir
        )
        self.assertEqual(self.setting("RuntimeDirectoryMode"), "0750")
        self.assertEqual(self.setting("UMask"), "0027")

    def test_command(self) -> None:
        self.assertEqual(
            self.setting("ExecStart"),
            "/opt/ianalyze-web/venv/bin/python -m ianalyze_web worker "
            "--config /etc/ianalyze-web/ianalyze-web.ini",
        )
        self.assertEqual(
            self.setting("WorkingDirectory"), "/opt/ianalyze-web/app"
        )

    def test_engine_goes_with_the_service(self) -> None:
        self.assertEqual(self.setting("KillMode"), "control-group")
        # The worker gets more time to stop than it gives its collection.
        self.assertGreater(
            int(self.setting("TimeoutStopSec")), Config().stop_grace
        )

    def test_setgid_bit_stays_allowed(self) -> None:
        # The worker sets it on incoming/: see worker.py.
        self.assertNotRegex(UNIT, r"(?m)^RestrictSUIDSGID=")

    def test_priority(self) -> None:
        self.assertEqual(self.setting("Nice"), "-5")


class Apache(unittest.TestCase):
    def test_only_www_is_served(self) -> None:
        self.assertIn("Alias /ianalyze /opt/ianalyze-web/app/www\n", APACHE)
        self.assertEqual(
            re.findall(r"<Directory ([^>]+)>", APACHE),
            ["/opt/ianalyze-web/app/www", "/opt/ianalyze-web/app/www/lib"],
        )
        self.assertRegex(
            APACHE,
            r"<Directory /opt/ianalyze-web/app/www/lib>\s+Require all denied",
        )
        self.assertTrue((TESTS.parent / "www" / "lib").is_dir())

    def test_policy_allows_nothing_inline(self) -> None:
        policies = re.findall(
            r'Header always set Content-Security-Policy "([^"]+)"', APACHE
        )
        self.assertEqual(len(policies), 1)
        policy = dict(
            part.strip().split(" ", 1) for part in policies[0].split(";")
        )
        self.assertEqual(policy["default-src"], "'none'")
        self.assertEqual(policy["script-src"], "'self'")
        self.assertEqual(policy["style-src"], "'self'")
        # The icon of the page, and no other image.
        self.assertEqual(policy["img-src"], "'self'")
        self.assertEqual(policy["connect-src"], "'self'")
        self.assertEqual(policy["frame-ancestors"], "'none'")
        self.assertNotIn("unsafe", policies[0])

    def test_no_listing_no_htaccess(self) -> None:
        self.assertIn("Options -Indexes", APACHE)
        self.assertIn("AllowOverride None", APACHE)


class Nginx(unittest.TestCase):
    def test_same_policy_as_apache(self) -> None:
        apache = re.findall(
            r'Header always set Content-Security-Policy "([^"]+)"', APACHE
        )
        nginx = re.findall(
            r"map \$uri \$ianalyze_web_csp \{\s+"
            r'~\^/ianalyze\(/\|\$\) "([^"]+)";',
            NGINX,
        )
        self.assertEqual(len(nginx), 1)
        self.assertEqual(nginx, apache)

    def test_same_headers_as_apache(self) -> None:
        for name, value in (
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "no-referrer"),
        ):
            self.assertIn('Header always set %s "%s"' % (name, value), APACHE)
            # Under nginx the value comes from a map, which only gives
            # it under /ianalyze/: a site that shares the server
            # block keeps its own headers.
            found = re.search(
                r"add_header %s \$(ianalyze_web_\w+) always;" % name, NGINX
            )
            assert found is not None
            self.assertRegex(
                NGINX,
                r"map \$uri \$%s \{\s+"
                r'~\^/ianalyze\(/\|\$\) "%s";\s+default "";'
                % (found.group(1), value),
            )

    def test_only_www_is_served(self) -> None:
        self.assertIn("alias /opt/ianalyze-web/app/www/;", NGINX)
        self.assertRegex(NGINX, r"location \^~ /ianalyze/lib/ \{\s+deny all;")
        # Every path of the repository named there is under www/.
        for path in re.findall(r"/opt/ianalyze-web/app/(\S*?)[;$/ ]", NGINX):
            self.assertEqual(path.split("/")[0], "www", path)


class TwoSides(unittest.TestCase):
    """What the PHP front and the Python worker must name alike."""

    PHP = (TESTS.parent / "www" / "lib" / "exchange.php").read_text(
        encoding="utf-8"
    )

    def constant(self, name: str) -> str:
        found = re.search(r"const %s = ([^;]+);" % name, self.PHP)
        assert found is not None, name
        return found.group(1)

    def test_answer_fields(self) -> None:
        fields = re.findall(r"'(\w+)'", self.constant("IAW_ANSWER_FIELDS"))
        self.assertEqual(fields, list(ANSWER_FIELDS))
        script = (TESTS.parent / "www" / "app.js").read_text(encoding="utf-8")
        for field in fields:
            with self.subTest(field=field):
                self.assertIn("'%s'" % field, script)

    def test_languages(self) -> None:
        # Same codes, same names, same order: the page offers what the
        # core accepts, the default first.
        offered = re.findall(
            r"'(\w+)' => '(\w+)'", self.constant("IAW_LANGUAGES")
        )
        self.assertEqual(offered, list(LANGUAGES.items()))

    def test_choices(self) -> None:
        # The lists of the page carry the codes of the core, in its
        # order, the default first; and the page promises the figures
        # that the prompt asks for.
        page = (TESTS.parent / "www" / "index.php").read_text(encoding="utf-8")
        for name, codes in CHOICES.items():
            with self.subTest(name=name):
                found = re.search(
                    r'<select name="%s" id="%s">(.*?)</select>' % (name, name),
                    page,
                    re.DOTALL,
                )
                assert found is not None
                options = dict(
                    re.findall(
                        r'<option value="([a-z]*)">([^<]+)</option>',
                        found.group(1),
                    )
                )
                self.assertEqual(list(options), list(codes))
                self.assertEqual(found.group(1).count("<option"), len(codes))
                if name == "commentary":
                    for code, (moves, _opening) in COMMENTED_MOVES.items():
                        self.assertIn(moves, options[code])

    def test_bounds(self) -> None:
        self.assertEqual(int(self.constant("IAW_ANSWER_MAX")), MAX_ANSWER)
        self.assertEqual(
            int(self.constant("IAW_PGN_BYTES_MAX")), FRONT_PGN_MAX
        )

    def test_exchange_directory(self) -> None:
        self.assertEqual(
            self.constant("IAW_EXCHANGE_DIR").strip("'"),
            Config().exchange_dir,
        )

    def test_phases(self) -> None:
        phases = re.findall(r"'(\w+)'", self.constant("IAW_PHASES"))
        self.assertEqual(phases, ["starting", "explorer", "stockfish"])
        package = "".join(
            (TESTS.parent / "ianalyze_web" / name).read_text(encoding="utf-8")
            for name in ("worker.py", "explorer.py", "engine.py")
        )
        for phase in phases:
            with self.subTest(phase=phase):
                self.assertIn('"%s"' % phase, package)

    def test_marks(self) -> None:
        worker = (TESTS.parent / "ianalyze_web" / "worker.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('("beat", "done", "gone", "back")', worker)
        front = "".join(
            (TESTS.parent / "www" / name).read_text(encoding="utf-8")
            for name in ("status.php", "release.php")
        )
        self.assertEqual(
            sorted(set(re.findall(r"iaw_mark\('(\w+)'", front))),
            ["back", "beat", "done", "gone"],
        )


class Checks(unittest.TestCase):
    """What step 9 of INSTALL says the checks must print."""

    def test_expected_answers_are_the_real_ones(self) -> None:
        policy = re.search(
            r'Header always set Content-Security-Policy "([^"]+)"', APACHE
        )
        assert policy is not None
        submit = (TESTS.parent / "www" / "submit.php").read_text(
            encoding="utf-8"
        )
        refusal = re.search(r"iaw_refuse\('(Give either [^']+)'\);", submit)
        assert refusal is not None
        for document in (INSTALL, INSTALL_FR):
            outputs = re.findall(r"```text\n(.*?)```", document, re.DOTALL)
            self.assertEqual(
                outputs[1:4],
                [
                    "HTTP/1.1 200 OK\nContent-Security-Policy: %s\n"
                    % policy.group(1),
                    "403\n",
                    '{"status":"error","message":"%s"}\n' % refusal.group(1),
                ],
            )


class OwnDocumentation(unittest.TestCase):
    """The documentation stands on its own: the command-line tool that
    came first is named once, for the curious, and nothing is explained
    by sending the reader to it."""

    def test_the_other_repository_is_named_once(self) -> None:
        root = TESTS.parent
        link = "github.com/deuza/IAnalyze"
        for name, count in (
            ("README.md", 1),
            ("README.fr.md", 1),
            ("docs/TECHNICAL.md", 0),
            ("docs/TECHNICAL.fr.md", 0),
            ("deploy/INSTALL.md", 0),
            ("deploy/INSTALL.fr.md", 0),
        ):
            with self.subTest(document=name):
                text = (root / name).read_text(encoding="utf-8")
                self.assertEqual(text.count(link), count)
                # The name of this project apart, the word only appears
                # on the line that names the other tool.
                lines = [
                    line
                    for line in text.replace("IAnalyze-web", "").splitlines()
                    if "IAnalyze" in line
                ]
                self.assertEqual(len(lines), count, lines)


class Uninstall(unittest.TestCase):
    SCRIPT = DEPLOY / "uninstall.sh"

    def setUp(self) -> None:
        self.text = self.SCRIPT.read_text(encoding="utf-8")

    def test_it_removes_exactly_this(self) -> None:
        # Every removal, in full: no variable in a path, nothing more,
        # nothing less.
        wants = (
            "run rm -f /etc/systemd/system/multi-user.target.wants"
            "/ianalyze-web.service"
        )
        removals = [
            line.strip()
            for line in re.findall(r"^\s*run rm .*$", self.text, re.MULTILINE)
        ]
        self.assertEqual(
            sorted(removals),
            sorted(
                [
                    "run rm -f /etc/systemd/system/ianalyze-web.service",
                    wants,
                    "run rm -f /etc/apache2/conf-enabled/ianalyze-web.conf",
                    "run rm -f /etc/apache2/conf-available/ianalyze-web.conf",
                    "run rm -f /etc/nginx/sites-enabled/ianalyze-web.conf",
                    "run rm -rf /opt/ianalyze-web",
                    "run rm -rf /var/lib/ianalyze-web",
                    "run rm -rf /run/ianalyze-web",
                    "run rm -rf /etc/ianalyze-web",
                ]
            ),
        )
        # No other rm, chown or chmod than those that go through run.
        for line in self.text.splitlines():
            code = line.split("#", 1)[0]
            if re.search(r"\b(rm|chown|chmod|userdel|gpasswd)\b", code):
                with self.subTest(line=line.strip()):
                    self.assertRegex(
                        code, r"^\s*run (rm|chown|chmod|userdel|gpasswd) "
                    )
        for wanted in (
            "run a2disconf -q -p ianalyze-web",
            "run gpasswd -d www-data ianalyze-web",
            "run userdel ianalyze-web",
            "run chown -R root:root /etc/ianalyze-web",
            "run chmod -R go-rwx /etc/ianalyze-web",
            "groupdel ianalyze-web",
        ):
            with self.subTest(wanted=wanted):
                self.assertIn(wanted, self.text)

    def test_worker_first_user_last(self) -> None:
        steps = re.search(r"all_steps\(\) \{\n(.*?)\n\}", self.text, re.DOTALL)
        assert steps is not None
        self.assertEqual(
            steps.group(1).split(),
            [
                "remove_worker",
                "check_worker_stopped",
                "remove_apache",
                "remove_nginx",
                "leave_group",
                "remove_files",
                "remove_settings",
                "remove_user",
            ],
        )

    def test_dry_run_and_question_come_before_the_real_pass(self) -> None:
        real = self.text.rindex("TELL_ONLY=0\nall_steps")
        dry = self.text.index('if [ "$DRY_RUN" -eq 1 ]; then')
        asked = self.text.index("printf 'Proceed? [y/N] '")
        self.assertLess(dry, asked)
        self.assertLess(asked, real)
        # And the first pass, which only tells, is the only other one.
        self.assertEqual(self.text.count("all_steps\n"), 1)
        self.assertEqual(self.text.count("plan=$(all_steps)"), 1)

    def test_purge_puts_the_token_aside(self) -> None:
        # Moved before the directory is removed, to a fixed place or,
        # when a token is already there, to a dated one: never over it.
        saved = self.text.index(
            'run mv /etc/ianalyze-web/lichess_token "$SAVED_TOKEN"'
        )
        removed = self.text.index("run rm -rf /etc/ianalyze-web\n")
        self.assertLess(saved, removed)
        self.assertIn('run chmod 600 "$SAVED_TOKEN"', self.text)
        self.assertRegex(
            self.text,
            r"SAVED_TOKEN=/root/ianalyze-web\.lichess_token"
            r"\.\$\(date [^)]+\)\n"
            r"else\n\s+SAVED_TOKEN=/root/ianalyze-web\.lichess_token\n",
        )
        for document in (INSTALL, INSTALL_FR):
            self.assertIn("/root/ianalyze-web.lichess_token", document)

    def test_it_tells_a_shell_left_in_a_removed_directory(self) -> None:
        self.assertIn("STARTED_IN=$(pwd", self.text)
        self.assertRegex(
            self.text, r"/opt/ianalyze-web \| /opt/ianalyze-web/\*\)"
        )

    def test_nginx_file_of_the_administrator_is_kept(self) -> None:
        self.assertNotIn(
            "rm -f /etc/nginx/sites-available/ianalyze-web.conf", self.text
        )

    def test_settings_and_token_only_go_with_purge(self) -> None:
        # The one removal of /etc/ianalyze-web sits in the branch of
        # --purge, before its "else".
        self.assertEqual(self.text.count("rm -rf /etc/ianalyze-web"), 1)
        branch = self.text.index('        if [ "$PURGE" -eq 1 ]; then\n')
        removal = self.text.index("run rm -rf /etc/ianalyze-web\n")
        otherwise = self.text.index("        else\n", branch)
        self.assertLess(branch, removal)
        self.assertLess(removal, otherwise)

    def test_it_asks_or_refuses_before_anything(self) -> None:
        # Both answers come before the root check and before any step:
        # they are safe to run anywhere.
        shell = shutil.which("sh")
        assert shell is not None
        helped = subprocess.run(
            [shell, str(self.SCRIPT), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(helped.returncode, 0)
        self.assertIn("--dry-run", helped.stdout)
        self.assertIn("--purge", helped.stdout)
        unknown = subprocess.run(
            [shell, str(self.SCRIPT), "--everything"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("unknown option", unknown.stderr)

    def test_shell_reads_it(self) -> None:
        shell = shutil.which("sh")
        assert shell is not None
        read = subprocess.run(
            [shell, "-n", str(self.SCRIPT)], capture_output=True, check=False
        )
        self.assertEqual(read.returncode, 0, read.stderr)

    def test_install_documents_it(self) -> None:
        for document in (INSTALL, INSTALL_FR):
            self.assertIn("uninstall.sh --dry-run", document)
            self.assertIn("--purge", document)


class Documents(unittest.TestCase):
    """The documents only point at what exists."""

    FILES = (
        "README.md",
        "README.fr.md",
        "docs/TECHNICAL.md",
        "docs/TECHNICAL.fr.md",
        "deploy/INSTALL.md",
        "deploy/INSTALL.fr.md",
    )

    def test_relative_links_lead_somewhere(self) -> None:
        root = TESTS.parent
        for name in self.FILES:
            text = (root / name).read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)#][^)]*)\)", text):
                if target.startswith(("http://", "https://")):
                    continue
                with self.subTest(document=name, target=target):
                    path = (root / name).parent / target.split("#")[0]
                    self.assertTrue(path.exists(), path)

    def test_anchors_of_the_contents_exist(self) -> None:
        root = TESTS.parent
        for name in self.FILES:
            text = (root / name).read_text(encoding="utf-8")
            anchors = set()
            for title in re.findall(r"^#+ (.+)$", text, re.MULTILINE):
                # The rule of GitHub: letters, accented ones included,
                # digits, spaces and hyphens are kept.
                slug = re.sub(r"[^\w -]", "", title.lower())
                anchors.add(slug.replace(" ", "-"))
            for anchor in re.findall(r"\]\(#([^)]+)\)", text):
                with self.subTest(document=name, anchor=anchor):
                    self.assertIn(anchor, anchors)

    def test_readme_shows_the_three_views(self) -> None:
        for name in ("README.md", "README.fr.md"):
            text = (TESTS.parent / name).read_text(encoding="utf-8")
            self.assertEqual(
                re.findall(r"!\[[^\]]*\]\((docs/images/[^)]+)\)", text),
                [
                    "docs/images/form.png",
                    "docs/images/wait.png",
                    "docs/images/result.png",
                ],
                name,
            )

    def test_french_versions_follow_the_same_plan(self) -> None:
        # Same number of titles at each level, same commands.
        root = TESTS.parent
        for name in self.FILES:
            if name.endswith(".fr.md"):
                continue
            english = (root / name).read_text(encoding="utf-8")
            french = (root / name.replace(".md", ".fr.md")).read_text(
                encoding="utf-8"
            )
            with self.subTest(document=name):
                self.assertEqual(
                    [
                        len(m)
                        for m in re.findall(r"^(#+) ", french, re.MULTILINE)
                    ],
                    [
                        len(m)
                        for m in re.findall(r"^(#+) ", english, re.MULTILINE)
                    ],
                )
                self.assertEqual(
                    re.findall(r"```bash\n(.*?)```", french, re.DOTALL),
                    re.findall(r"```bash\n(.*?)```", english, re.DOTALL),
                )
                self.assertIn("English version", french)
                self.assertIn("Version française", english)

    def test_install_covers_both_web_servers(self) -> None:
        self.assertIn("a2enconf ianalyze-web", INSTALL)
        self.assertIn("nginx -t && systemctl reload nginx", INSTALL)


class Install(unittest.TestCase):
    def test_steps_name_the_files_and_paths_of_the_repository(self) -> None:
        for path in re.findall(r"/opt/ianalyze-web/app/(deploy/\S+)", INSTALL):
            self.assertTrue((TESTS.parent / path).exists(), path)
        for needed in (
            "adduser --system --group --no-create-home ianalyze-web",
            "usermod -aG ianalyze-web www-data",
            "a2enconf ianalyze-web",
            "systemctl enable --now ianalyze-web",
            "/etc/ianalyze-web/lichess_token",
        ):
            self.assertIn(needed, INSTALL)
        self.assertEqual(
            Config().token_file, "/etc/ianalyze-web/lichess_token"
        )
        self.assertEqual(Config().catalog, "/var/lib/ianalyze-web")


if __name__ == "__main__":
    unittest.main()
