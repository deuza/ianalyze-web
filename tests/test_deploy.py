"""What puts the application into service: the files of deploy/."""

import dataclasses
import pathlib
import re
import tempfile
import unittest

from ianalyze_web.config import Config, check_config, read_config

from .helpers import TESTS

DEPLOY = TESTS.parent / "deploy"
APACHE = (DEPLOY / "apache2" / "ianalyze-web.conf").read_text(encoding="utf-8")
UNIT = (DEPLOY / "systemd" / "ianalyze-web.service").read_text(
    encoding="utf-8"
)
INSTALL = (DEPLOY / "INSTALL.md").read_text(encoding="utf-8")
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
        self.assertIn(
            "Alias /ianalyze-web /opt/ianalyze-web/app/www\n", APACHE
        )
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
        self.assertEqual(policy["connect-src"], "'self'")
        self.assertEqual(policy["frame-ancestors"], "'none'")
        self.assertNotIn("unsafe", policies[0])

    def test_no_listing_no_htaccess(self) -> None:
        self.assertIn("Options -Indexes", APACHE)
        self.assertIn("AllowOverride None", APACHE)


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
