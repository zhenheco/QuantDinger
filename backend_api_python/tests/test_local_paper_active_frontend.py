"""Offline tests for selecting the retained local paper frontend image."""

from __future__ import annotations

import copy
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BASE_COMPOSE = REPOSITORY_ROOT / "docker-compose.local-paper.yml"
ACTIVE_OVERLAY = REPOSITORY_ROOT / "docker-compose.local-paper.active.yml"
WRAPPER = REPOSITORY_ROOT / "scripts" / "local_paper_compose.py"
PROJECT = "quantdinger-local-paper"
COMPOSE_PREFIX = [
    "docker",
    "compose",
    "--env-file=/dev/null",
    "-p",
    PROJECT,
    "-f",
    str(BASE_COMPOSE),
    "-f",
    str(ACTIVE_OVERLAY),
]
SYNTHETIC_ENVIRONMENT = {
    "ADMIN_PASSWORD": "TEST_ONLY_admin_6f2b",
    "POSTGRES_PASSWORD": "TEST_ONLY_database_7c91",
    "SECRET_KEY": "TEST_ONLY_secret_4d35",
    "CREDENTIAL_ENCRYPTION_KEY": "TEST_ONLY_credential_2aa8",
    "DATABASE_URL": (
        "postgresql://quantdinger:TEST_ONLY_database_7c91"
        "@postgres:5432/quantdinger"
    ),
}
SYNTHETIC_IMAGE_ID = "sha256:" + "a" * 64


def _compose_plugin_dirs(docker_cli: str) -> list[str]:
    candidates = []
    for executable in (Path(docker_cli), Path(docker_cli).resolve()):
        prefix = executable.parent.parent
        candidates.extend(
            prefix / part / "docker" / "cli-plugins"
            for part in ("lib", "libexec")
        )
        candidates.append(prefix / "cli-plugins")
    return list(
        dict.fromkeys(
            str(directory.resolve())
            for directory in candidates
            if (directory / "docker-compose").is_file()
            and os.access(directory / "docker-compose", os.X_OK)
        )
    )


def _compose_config(*, overlay: bool) -> dict:
    docker = shutil.which("docker")
    if docker is None:
        raise AssertionError("Docker CLI with Compose v2 is required; no daemon is used.")

    with tempfile.TemporaryDirectory(prefix="qd-local-paper-active-config-") as temp:
        runtime = Path(temp)
        home = runtime / "home"
        docker_config = runtime / "docker-config"
        xdg_config = runtime / "xdg-config"
        xdg_cache = runtime / "xdg-cache"
        xdg_data = runtime / "xdg-data"
        for directory in (home, docker_config, xdg_config, xdg_cache, xdg_data):
            directory.mkdir()
        plugin_dirs = _compose_plugin_dirs(docker)
        if plugin_dirs:
            (docker_config / "config.json").write_text(
                json.dumps({"cliPluginsExtraDirs": plugin_dirs}), encoding="utf-8"
            )

        environment = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(home),
            "DOCKER_CONFIG": str(docker_config),
            "XDG_CONFIG_HOME": str(xdg_config),
            "XDG_CACHE_HOME": str(xdg_cache),
            "XDG_DATA_HOME": str(xdg_data),
            "TMPDIR": str(runtime),
            **SYNTHETIC_ENVIRONMENT,
        }
        if overlay:
            environment["LOCAL_PAPER_FRONTEND_IMAGE"] = SYNTHETIC_IMAGE_ID

        command = [docker, "compose", "--env-file=/dev/null", "-p", PROJECT]
        command.extend(["-f", str(BASE_COMPOSE)])
        if overlay:
            command.extend(["-f", str(ACTIVE_OVERLAY)])
        command.extend(["config", "--format", "json"])
        result = subprocess.run(
            command,
            cwd=REPOSITORY_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0:
            raise AssertionError(f"Offline Compose config failed: {result.stderr.strip()}")
        return json.loads(result.stdout)


def _load_wrapper():
    spec = importlib.util.spec_from_file_location("local_paper_compose_test", WRAPPER)
    if spec is None or spec.loader is None:
        raise AssertionError("Could not load the local paper Compose wrapper.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_mocked_action(action: str, responses: list[subprocess.CompletedProcess]):
    module = _load_wrapper()
    with tempfile.TemporaryDirectory(prefix="qd-local-paper-wrapper-") as temp:
        state_file = Path(temp) / "frontend-image-id"
        state_file.write_text(SYNTHETIC_IMAGE_ID + "\n", encoding="ascii")
        environment = {
            "LOCAL_PAPER_FRONTEND_IMAGE_FILE": str(state_file),
            "LOCAL_PAPER_FRONTEND_IMAGE": "sha256:" + "b" * 64,
            **SYNTHETIC_ENVIRONMENT,
        }
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            patch.dict(os.environ, environment, clear=True),
            patch.object(module.subprocess, "run", side_effect=responses) as run,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            exit_code = module.main([action])
        return exit_code, run.call_args_list, stdout.getvalue(), stderr.getvalue()


class ActiveFrontendComposeTests(unittest.TestCase):
    def test_active_overlay_changes_only_frontend_image(self) -> None:
        baseline = _compose_config(overlay=False)
        active = _compose_config(overlay=True)

        self.assertEqual(active["services"]["frontend"]["image"], SYNTHETIC_IMAGE_ID)
        active_without_frontend_image = copy.deepcopy(active)
        active_without_frontend_image["services"]["frontend"]["image"] = baseline[
            "services"
        ]["frontend"]["image"]
        self.assertEqual(active_without_frontend_image, baseline)

    def test_image_state_file_is_required_exact_and_overrides_inherited_image(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qd-local-paper-image-state-") as temp:
            runtime = Path(temp)
            home = runtime / "home"
            docker_config = runtime / "docker-config"
            xdg_config = runtime / "xdg-config"
            xdg_cache = runtime / "xdg-cache"
            xdg_data = runtime / "xdg-data"
            bin_dir = runtime / "bin"
            for directory in (
                home,
                docker_config,
                xdg_config,
                xdg_cache,
                xdg_data,
                bin_dir,
            ):
                directory.mkdir()

            marker = runtime / "docker-called"
            fake_docker = bin_dir / "docker"
            fake_docker.write_text(
                "#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$DOCKER_MARKER\"\n"
                "printf 'IMAGE=%s\\n' \"$LOCAL_PAPER_FRONTEND_IMAGE\" >> \"$DOCKER_MARKER\"\n",
                encoding="utf-8",
            )
            fake_docker.chmod(0o755)

            base_env = {
                "PATH": f"{bin_dir}:{os.environ.get('PATH', os.defpath)}",
                "HOME": str(home),
                "DOCKER_CONFIG": str(docker_config),
                "XDG_CONFIG_HOME": str(xdg_config),
                "XDG_CACHE_HOME": str(xdg_cache),
                "XDG_DATA_HOME": str(xdg_data),
                "TMPDIR": str(runtime),
                "DOCKER_MARKER": str(marker),
                "LOCAL_PAPER_FRONTEND_IMAGE": "sha256:" + "b" * 64,
                **SYNTHETIC_ENVIRONMENT,
            }
            state_file = runtime / "frontend-image-id"
            invalid_contents = (
                ("missing", None),
                ("empty", ""),
                ("tag", "ghcr.io/example/frontend:latest\n"),
                ("short", "sha256:1234\n"),
                ("multiline", SYNTHETIC_IMAGE_ID + "\n" + SYNTHETIC_IMAGE_ID),
            )
            for label, content in invalid_contents:
                with self.subTest(state=label):
                    marker.unlink(missing_ok=True)
                    state_file.unlink(missing_ok=True)
                    if content is not None:
                        state_file.write_text(content, encoding="ascii")
                    environment = {
                        **base_env,
                        "LOCAL_PAPER_FRONTEND_IMAGE_FILE": str(state_file),
                    }
                    result = subprocess.run(
                        [sys.executable, str(WRAPPER), "config"],
                        cwd=REPOSITORY_ROOT,
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("image ID state file", result.stderr)
                    self.assertFalse(marker.exists(), "invalid image state must stop before Compose")
                    self.assertNotIn("TEST_ONLY_", result.stderr + result.stdout)

            state_file.write_text(SYNTHETIC_IMAGE_ID + "\n", encoding="ascii")
            result = subprocess.run(
                [sys.executable, str(WRAPPER), "config"],
                cwd=REPOSITORY_ROOT,
                env={
                    **base_env,
                    "LOCAL_PAPER_FRONTEND_IMAGE_FILE": str(state_file),
                },
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            invocation = marker.read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                invocation,
                COMPOSE_PREFIX[1:]
                + ["config", "--quiet", f"IMAGE={SYNTHETIC_IMAGE_ID}"],
            )

    def test_up_stops_after_config_or_local_image_inspect_failure(self) -> None:
        cases = (
            ("config failure", [subprocess.CompletedProcess([], 1, "", "private detail")]),
            (
                "image missing",
                [
                    subprocess.CompletedProcess([], 0, "", ""),
                    subprocess.CompletedProcess([], 1, "", "private detail"),
                ],
            ),
            (
                "image mismatch",
                [
                    subprocess.CompletedProcess([], 0, "", ""),
                    subprocess.CompletedProcess([], 0, "sha256:" + "c" * 64 + "\n", ""),
                ],
            ),
        )
        for label, responses in cases:
            with self.subTest(preflight=label):
                exit_code, calls, stdout, stderr = _run_mocked_action("frontend-up", responses)
                self.assertNotEqual(exit_code, 0)
                self.assertEqual(len(calls), len(responses))
                commands = [call.args[0] for call in calls]
                self.assertFalse(any("up" in command for command in commands))
                self.assertNotIn("private detail", stderr + stdout)
                self.assertNotIn("TEST_ONLY_", stderr + stdout)

    def test_up_actions_use_only_the_bounded_frontend_or_runtime_commands(self) -> None:
        successful_preflight = [
            subprocess.CompletedProcess([], 0, "", ""),
            subprocess.CompletedProcess([], 0, SYNTHETIC_IMAGE_ID + "\n", ""),
            subprocess.CompletedProcess([], 0, "", ""),
        ]
        expected_up_arguments = {
            "frontend-up": ["up", "-d", "--no-deps", "--pull", "never", "--no-build", "frontend"],
            "runtime-up": ["up", "-d", "--pull", "never", "--no-build"],
        }
        for action, expected in expected_up_arguments.items():
            with self.subTest(action=action):
                exit_code, calls, stdout, stderr = _run_mocked_action(
                    action, list(successful_preflight)
                )
                self.assertEqual(exit_code, 0, stderr)
                self.assertEqual(len(calls), 3)
                self.assertEqual(calls[0].args[0], COMPOSE_PREFIX + ["config", "--quiet"])
                self.assertEqual(
                    calls[1].args[0][-5:],
                    ["image", "inspect", "--format", "{{.Id}}", SYNTHETIC_IMAGE_ID],
                )
                self.assertEqual(calls[2].args[0], COMPOSE_PREFIX + expected)
                self.assertNotIn("TEST_ONLY_", stdout + stderr)

    def test_wrapper_rejects_unbounded_compose_arguments(self) -> None:
        module = _load_wrapper()
        with patch.object(module.subprocess, "run") as run:
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                exit_code = module.main(["up", "--remove-orphans"])
        self.assertEqual(exit_code, 2)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
