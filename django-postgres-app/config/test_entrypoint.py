import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory

from django.conf import settings
from django.test import SimpleTestCase


PREPARATION_COMMANDS = [
    ["python", "manage.py", "collectstatic", "--noinput"],
    ["python", "manage.py", "ensure_schema"],
    ["python", "manage.py", "migrate", "--noinput"],
]


class EntrypointTests(SimpleTestCase):
    def run_entrypoint(self, **environment_overrides):
        with TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            log_path = directory / "startup.log"
            for command_name in ("python", "gunicorn"):
                executable = directory / command_name
                executable.write_text(
                    "#!/bin/sh\n"
                    f"printf '%s %s\\n' '{command_name}' \"$*\" >> \"$STARTUP_LOG\"\n"
                    'if [ "$FAIL_COMMAND" = "$*" ]; then exit 1; fi\n'
                )
                executable.chmod(0o755)

            environment = {
                "PATH": f"{directory}{os.pathsep}{os.defpath}",
                "STARTUP_LOG": str(log_path),
                **environment_overrides,
            }
            result = subprocess.run(
                ["/bin/bash", str(settings.BASE_DIR / "entrypoint.sh")],
                cwd=settings.BASE_DIR,
                env=environment,
                capture_output=True,
                text=True,
                timeout=10,
            )
            commands = [shlex.split(line) for line in log_path.read_text().splitlines()]
        return result, commands

    def test_default_concurrency_and_preparation_order(self):
        result, commands = self.run_entrypoint()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(commands[:-1], PREPARATION_COMMANDS)
        self.assertEqual(
            commands[-1],
            [
                "gunicorn",
                "config.wsgi:application",
                "--bind",
                "0.0.0.0:8000",
                "--worker-class",
                "gthread",
                "--workers",
                "2",
                "--threads",
                "4",
            ],
        )

    def test_port_and_concurrency_can_be_configured(self):
        result, commands = self.run_entrypoint(
            DATABRICKS_APP_PORT="9000", WEB_CONCURRENCY="3", GUNICORN_THREADS="6"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        options = dict(zip(commands[-1][2::2], commands[-1][3::2]))
        self.assertEqual(options["--bind"], "0.0.0.0:9000")
        self.assertEqual(options["--workers"], "3")
        self.assertEqual(options["--threads"], "6")

    def test_empty_concurrency_settings_use_defaults(self):
        result, commands = self.run_entrypoint(WEB_CONCURRENCY="", GUNICORN_THREADS="")
        self.assertEqual(result.returncode, 0, result.stderr)
        options = dict(zip(commands[-1][2::2], commands[-1][3::2]))
        self.assertEqual(options["--workers"], "2")
        self.assertEqual(options["--threads"], "4")

    def test_preparation_failures_prevent_starting_gunicorn(self):
        for position, command in enumerate(PREPARATION_COMMANDS):
            with self.subTest(command=command):
                result, commands = self.run_entrypoint(FAIL_COMMAND=" ".join(command[1:]))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(commands, PREPARATION_COMMANDS[: position + 1])
