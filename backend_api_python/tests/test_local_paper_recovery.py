"""Offline Compose regressions for the standalone local paper recovery stack."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPOSITORY_ROOT / "docker-compose.local-paper.yml"
OP_TEMPLATE_FILE = REPOSITORY_ROOT / "local-paper.env.op.example"
OPERATOR_GUIDE = REPOSITORY_ROOT / "docs" / "deployment" / "LOCAL_PAPER_RECOVERY_CN.md"
USER_GUIDE = REPOSITORY_ROOT / "docs" / "product" / "LOCAL_PAPER_STRATEGY_GUIDE_CN.md"
CONTRACT_FILE = (
    REPOSITORY_ROOT
    / "backend_api_python"
    / "tests"
    / "fixtures"
    / "local_paper_runtime_contract.json"
)
REQUIRED_INPUTS = (
    "ADMIN_PASSWORD",
    "POSTGRES_PASSWORD",
    "SECRET_KEY",
    "CREDENTIAL_ENCRYPTION_KEY",
    "DATABASE_URL",
)
SYNTHETIC_INPUTS = {
    "ADMIN_PASSWORD": "TEST_ONLY_admin_password_6f2b",
    "POSTGRES_PASSWORD": "TEST_ONLY_database_password_7c91",
    "SECRET_KEY": "TEST_ONLY_secret_key_4d35",
    "CREDENTIAL_ENCRYPTION_KEY": "TEST_ONLY_credential_key_2aa8",
    "DATABASE_URL": (
        "postgresql://quantdinger:TEST_ONLY_database_password_7c91"
        "@postgres:5432/quantdinger"
    ),
}
OP_REFERENCES = {
    "ADMIN_PASSWORD": "op://Dev/Auto Stock QuantDinger Local/admin_password",
    "POSTGRES_PASSWORD": "op://Dev/Auto Stock QuantDinger Local/database_password",
    "SECRET_KEY": "op://Dev/Auto Stock QuantDinger Local/secret_key",
    "CREDENTIAL_ENCRYPTION_KEY": (
        "op://Dev/Auto Stock QuantDinger Local/credential_encryption_key"
    ),
}


def _runtime_interpolation(value):
    if isinstance(value, str):
        return value.replace("$$", "$")
    if isinstance(value, list):
        return [_runtime_interpolation(item) for item in value]
    if isinstance(value, dict):
        return {key: _runtime_interpolation(item) for key, item in value.items()}
    return value


def _compose_cli_plugin_dirs(docker_cli: str) -> list[str]:
    executable_paths = (Path(docker_cli), Path(docker_cli).resolve())
    candidates = []
    for executable in executable_paths:
        prefix = executable.parent.parent
        candidates.extend(
            (
                prefix / "lib" / "docker" / "cli-plugins",
                prefix / "libexec" / "docker" / "cli-plugins",
                prefix / "cli-plugins",
            )
        )

    return list(
        dict.fromkeys(
            str(directory.resolve())
            for directory in candidates
            if (directory / "docker-compose").is_file()
            and os.access(directory / "docker-compose", os.X_OK)
        )
    )


def _run_compose_config(
    *, missing: str | None = None, as_json: bool = False
) -> subprocess.CompletedProcess[str]:
    docker = shutil.which("docker")
    if docker is None:
        raise AssertionError(
            "Docker CLI with Compose v2 is required for config-only regressions; "
            "no container daemon is used."
        )
    with tempfile.TemporaryDirectory(prefix="qd-local-paper-config-") as runtime_dir:
        runtime = Path(runtime_dir)
        home = runtime / "home"
        docker_config = runtime / "docker-config"
        xdg_config = runtime / "xdg-config"
        xdg_cache = runtime / "xdg-cache"
        xdg_data = runtime / "xdg-data"
        for directory in (home, docker_config, xdg_config, xdg_cache, xdg_data):
            directory.mkdir()
        plugin_dirs = _compose_cli_plugin_dirs(docker)
        if plugin_dirs:
            (docker_config / "config.json").write_text(
                json.dumps({"cliPluginsExtraDirs": plugin_dirs}), encoding="utf-8"
            )

        env_file = runtime / "compose.env"
        env_file.write_text(
            "\n".join(
                f"{name}={value}"
                for name, value in SYNTHETIC_INPUTS.items()
                if name != missing
            )
            + "\n",
            encoding="utf-8",
        )
        environment = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(home),
            "DOCKER_CONFIG": str(docker_config),
            "XDG_CONFIG_HOME": str(xdg_config),
            "XDG_CACHE_HOME": str(xdg_cache),
            "XDG_DATA_HOME": str(xdg_data),
            "TMPDIR": str(runtime),
        }
        command = [
            docker,
            "compose",
            "--env-file",
            str(env_file),
            "-f",
            str(COMPOSE_FILE),
            "config",
        ]
        command.extend(["--format", "json"] if as_json else ["--quiet"])
        return subprocess.run(
            command,
            cwd=REPOSITORY_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )


class LocalPaperComposeConfigTests(unittest.TestCase):
    def test_docker_cli_finds_packaged_compose_plugin_without_path_binary(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qd-compose-plugin-") as install_dir:
            install = Path(install_dir)
            docker = install / "bin" / "docker"
            docker.parent.mkdir()
            docker.write_text("mock Docker CLI\n", encoding="utf-8")
            plugin_dir = install / "lib" / "docker" / "cli-plugins"
            plugin_dir.mkdir(parents=True)
            plugin = plugin_dir / "docker-compose"
            plugin.write_text(
                "mock packaged Compose v2 plugin\n", encoding="utf-8"
            )
            plugin.chmod(0o755)

            def which(executable: str) -> str | None:
                return str(docker) if executable == "docker" else None

            def run_fake_compose(command, *, cwd, env, **kwargs):
                # The fake CLI resolves the packaged plugin through its isolated config.
                self.assertEqual(command[:2], [str(docker), "compose"])
                self.assertEqual(command[-2:], ["config", "--quiet"])
                runtime = Path(env["TMPDIR"])
                self.assertEqual(Path(env["HOME"]).parent, runtime)
                docker_config = Path(env["DOCKER_CONFIG"])
                self.assertEqual(docker_config.parent, runtime)
                self.assertEqual(env["PATH"], str(docker.parent))
                self.assertFalse((docker.parent / "docker-compose").exists())
                self.assertTrue((plugin_dir / "docker-compose").is_file())
                config = json.loads((docker_config / "config.json").read_text())
                self.assertEqual(
                    config,
                    {"cliPluginsExtraDirs": [str(plugin_dir.resolve())]},
                )
                self.assertEqual(cwd, REPOSITORY_ROOT)
                return subprocess.CompletedProcess(command, 0, "", "")

            with patch.dict(os.environ, {"PATH": str(docker.parent)}):
                with patch("shutil.which", side_effect=which) as find_executable:
                    with patch("subprocess.run", side_effect=run_fake_compose) as run:
                        resolved = _run_compose_config()

        self.assertEqual(resolved.returncode, 0)
        find_executable.assert_called_once_with("docker")
        run.assert_called_once()

    def test_config_is_offline_and_fails_clearly_for_each_missing_input(self) -> None:
        resolved = _run_compose_config()
        self.assertEqual(resolved.returncode, 0, "placeholder-only config must succeed")
        self.assertEqual(resolved.stdout, "", "quiet config must not print resolved values")
        self.assertEqual(resolved.stderr, "", "quiet config must not print resolved values")

        for missing in REQUIRED_INPUTS:
            with self.subTest(missing=missing):
                rejected = _run_compose_config(missing=missing)
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn(missing, rejected.stderr)
                self.assertNotIn("TEST_ONLY_", rejected.stdout + rejected.stderr)

    def test_resolved_config_matches_the_scrubbed_runtime_contract(self) -> None:
        contract = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))
        resolved = _run_compose_config(as_json=True)
        detail = resolved.stderr
        for value in SYNTHETIC_INPUTS.values():
            detail = detail.replace(value, "<synthetic>")
        self.assertEqual(resolved.returncode, 0, f"Compose config failed: {detail.strip()}")
        try:
            config = json.loads(resolved.stdout)
        except json.JSONDecodeError:
            self.fail("Compose config did not return JSON; resolved output is suppressed")

        self.assertEqual(config.get("name"), contract["project_name"])
        expected_services = contract["services"]
        self.assertEqual(set(config.get("services", {})), set(expected_services))
        self.assertFalse(
            {"env-sync", "migration", "kafka-init", "mcp", "mobile"}
            & set(config.get("services", {}))
        )

        expected_volumes = set(contract["external_volumes"])
        self.assertEqual(set(config.get("volumes", {})), expected_volumes)
        for name, volume in config["volumes"].items():
            with self.subTest(volume=name):
                self.assertIs(volume.get("external"), True)
                self.assertEqual(volume.get("name"), name)

        self.assertEqual(set(config.get("networks", {})), {"quantdinger-network"})
        network = config["networks"][contract["network"]["logical_name"]]
        self.assertIs(network.get("external"), True)
        self.assertEqual(network.get("name"), contract["network"]["name"])

        for name, expected in expected_services.items():
            with self.subTest(service=name):
                actual = config["services"][name]
                self.assertEqual(actual.get("container_name"), expected["container_name"])
                self.assertEqual(actual.get("image"), expected["image"])
                self.assertTrue("@sha256:" in actual.get("image", ""))
                self.assertEqual(
                    _runtime_interpolation(actual.get("command")), expected["command"]
                )
                self.assertEqual(actual.get("entrypoint"), expected["entrypoint"])
                self.assertEqual(actual.get("restart"), expected["restart"])
                self.assertEqual(actual.get("init"), expected["init"])
                self.assertEqual(actual.get("security_opt"), expected["security_opt"])
                self.assertEqual(actual.get("pids_limit"), expected["pids_limit"])
                self.assertEqual(actual.get("pull_policy"), "never")
                self.assertNotIn("build", actual)
                self.assertEqual(set(actual.get("networks", {})), {expected["network"]})

                actual_environment = actual.get("environment", {})
                expected_environment = dict(expected["nonsecret_environment"])
                expected_environment.update(
                    {key: SYNTHETIC_INPUTS[key] for key in expected["required_secret_keys"]}
                )
                expected_environment.update(
                    {key: "" for key in expected["optional_empty_environment"]}
                )
                self.assertEqual(
                    set(actual_environment),
                    set(expected_environment),
                    f"environment key drift for {name}",
                )
                differing_environment_keys = sorted(
                    key
                    for key in expected_environment
                    if actual_environment[key] != expected_environment[key]
                )
                self.assertEqual(
                    differing_environment_keys,
                    [],
                    f"environment value drift for {name}: {differing_environment_keys}",
                )

                actual_ports = [
                    {
                        "host_ip": port.get("host_ip"),
                        "published": str(port.get("published")),
                        "target": port.get("target"),
                        "protocol": port.get("protocol", "tcp"),
                    }
                    for port in actual.get("ports", [])
                ]
                self.assertEqual(actual_ports, expected["ports"])
                self.assertTrue(
                    all(port["host_ip"] == "127.0.0.1" for port in actual_ports)
                )

                actual_mounts = [
                    {"source": mount.get("source"), "target": mount.get("target")}
                    for mount in actual.get("volumes", [])
                ]
                self.assertEqual(actual_mounts, expected["mounts"])
                self.assertTrue(
                    all(mount.get("type") == "volume" for mount in actual.get("volumes", []))
                )

                actual_health = _runtime_interpolation(actual.get("healthcheck"))
                if expected["healthcheck"] is None:
                    self.assertIsNone(actual_health)
                else:
                    self.assertIsNotNone(actual_health)
                    self.assertEqual(set(actual_health), set(expected["healthcheck"]))
                    for key, value in expected["healthcheck"].items():
                        self.assertEqual(actual_health.get(key), value)

                self.assertEqual(expected["memory"], 0)
                self.assertEqual(expected["nano_cpus"], 0)
                self.assertNotIn("mem_limit", actual)
                self.assertNotIn("cpus", actual)
                self.assertNotIn("deploy", actual)
                self.assertNotIn("env_file", actual)
                self.assertNotIn("OP_SERVICE_ACCOUNT_TOKEN", actual_environment)

    def test_operator_template_is_reference_only_and_token_stays_out_of_services(self) -> None:
        template = OP_TEMPLATE_FILE.read_text(encoding="utf-8")
        assignments = {}
        for line in template.splitlines():
            if not line.strip():
                continue
            name, value = line.split("=", 1)
            assignments[name] = value
        self.assertEqual(assignments, OP_REFERENCES)
        self.assertEqual(template.count("op://"), 4)
        self.assertNotIn("DATABASE_URL", assignments)
        self.assertNotIn("OP_SERVICE_ACCOUNT_TOKEN", template)

        checked_in_files = (COMPOSE_FILE, OP_TEMPLATE_FILE, CONTRACT_FILE)
        for path in checked_in_files:
            content = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertNotIn("secret_reference_required", content)
                for value in SYNTHETIC_INPUTS.values():
                    self.assertNotIn(value, content)

        resolved = _run_compose_config(as_json=True)
        detail = resolved.stderr
        for value in SYNTHETIC_INPUTS.values():
            detail = detail.replace(value, "<synthetic>")
        self.assertEqual(resolved.returncode, 0, f"Compose config failed: {detail.strip()}")
        config = json.loads(resolved.stdout)
        for name, service in config["services"].items():
            with self.subTest(service=name):
                self.assertNotIn(
                    "OP_SERVICE_ACCOUNT_TOKEN", service.get("environment", {})
                )
        self.assertFalse(any(value in resolved.stderr for value in SYNTHETIC_INPUTS.values()))

    def test_guides_match_verified_navigation_and_keep_execution_boundaries_clear(self) -> None:
        operator = OPERATOR_GUIDE.read_text(encoding="utf-8")
        user = USER_GUIDE.read_text(encoding="utf-8")
        english_index = (REPOSITORY_ROOT / "docs" / "README.md").read_text(encoding="utf-8")
        chinese_index = (REPOSITORY_ROOT / "README_CN.md").read_text(encoding="utf-8")

        self.assertIn("LOCAL_PAPER_RECOVERY_CN.md", english_index)
        self.assertIn("LOCAL_PAPER_STRATEGY_GUIDE_CN.md", english_index)
        self.assertIn("docs/deployment/LOCAL_PAPER_RECOVERY_CN.md", chinese_index)
        self.assertIn("docs/product/LOCAL_PAPER_STRATEGY_GUIDE_CN.md", chinese_index)

        for route in (
            "#/strategy-ide",
            "#/backtest-center",
            "#/strategy-center",
            "#/broker-accounts",
        ):
            with self.subTest(route=route):
                self.assertIn(route, user)
        for term in (
            "USStock:SPY",
            "Crypto:BTC/USDT@spot",
            "get_history(count, frequency, field, symbol)",
            "SPY S&P500 MA20 範例",
            "BTC MA20 範例",
            "ETH MA20 範例",
            "不需要 AI 或券商 API key",
            "隔離的虛擬帳本",
            "券商 paper account",
            "Jev",
            "pre-trade",
            "不是歷史回測",
            "不保證未來報酬",
        ):
            with self.subTest(term=term):
                self.assertIn(term, user)

        for term in (
            "docker compose --env-file=/dev/null -f docker-compose.local-paper.yml config --quiet",
            "--pull never --no-build",
            "op run --env-file",
            "urllib.parse.quote",
            "DATABASE_URL",
            "external: true",
            "SKIP_AUTO_MIGRATE",
            "未驗證",
        ):
            with self.subTest(operator_term=term):
                self.assertIn(term, operator)
        self.assertNotIn("docker compose down -v", operator)
        self.assertNotIn("docker volume rm", operator)


if __name__ == "__main__":
    unittest.main()
