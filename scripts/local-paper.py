#!/usr/bin/env python3
"""Start and manage the isolated QuantDinger local PAPER stack."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from urllib.parse import quote


ROOT = Path(__file__).resolve().parent.parent
BASE_COMPOSE = ROOT / "docker-compose.ghcr.yml"
OVERLAY_COMPOSE = ROOT / "docker-compose.local-paper.yml"
REFERENCE_TEMPLATE = ROOT / "config" / "local-paper.env.example"
PROJECT_NAME = "quantdinger-local-paper"
DOTENV_PATH = "/proc/quantdinger-local-paper/no-dotenv"

EXPECTED_REFERENCES = {
    "LOCAL_PAPER_ADMIN_PASSWORD_REF": (
        "op://Dev/Auto Stock QuantDinger Local/admin_password",
        "ADMIN_PASSWORD",
    ),
    "LOCAL_PAPER_DATABASE_PASSWORD_REF": (
        "op://Dev/Auto Stock QuantDinger Local/database_password",
        "database password",
    ),
    "LOCAL_PAPER_SECRET_KEY_REF": (
        "op://Dev/Auto Stock QuantDinger Local/secret_key",
        "SECRET_KEY",
    ),
    "LOCAL_PAPER_CREDENTIAL_ENCRYPTION_KEY_REF": (
        "op://Dev/Auto Stock QuantDinger Local/credential_encryption_key",
        "CREDENTIAL_ENCRYPTION_KEY",
    ),
}

EXPECTED_CONTAINERS = {
    "env-sync": "quantdinger-local-paper-env-sync",
    "postgres": "quantdinger-local-paper-postgres",
    "redis": "quantdinger-local-paper-redis",
    "redis-jobs": "quantdinger-local-paper-redis-jobs",
    "kafka": "quantdinger-local-paper-kafka",
    "kafka-init": "quantdinger-local-paper-kafka-init",
    "migration": "quantdinger-local-paper-migration",
    "backend": "quantdinger-local-paper-backend",
    "trading-worker": "quantdinger-local-paper-trading-worker",
    "kafka-audit-worker": "quantdinger-local-paper-kafka-audit-worker",
    "strategy-dispatcher-worker": "quantdinger-local-paper-strategy-dispatcher-worker",
    "strategy-evaluator-worker": "quantdinger-local-paper-strategy-evaluator-worker",
    "scheduler-worker": "quantdinger-local-paper-scheduler-worker",
    "celery-worker": "quantdinger-local-paper-celery-worker",
    "celery-beat": "quantdinger-local-paper-celery-beat",
    "frontend": "quantdinger-local-paper-frontend",
    "mobile": "quantdinger-local-paper-mobile",
}

PYTHON_SERVICES = {
    "kafka-init",
    "migration",
    "backend",
    "trading-worker",
    "kafka-audit-worker",
    "strategy-dispatcher-worker",
    "strategy-evaluator-worker",
    "scheduler-worker",
    "celery-worker",
    "celery-beat",
}

EXPECTED_PORTS = {
    '"127.0.0.1:18888:80"',
    '"127.0.0.1:15000:5000"',
    '"127.0.0.1:15432:5432"',
    '"127.0.0.1:16379:6379"',
    '"127.0.0.1:12992:29092"',
}

DOCKER_ENV_KEYS = {
    "PATH",
    "HOME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "SSH_AUTH_SOCK",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_TLS",
    "DOCKER_TLS_VERIFY",
    "DOCKER_CERT_PATH",
}


class LocalPaperError(Exception):
    """A safe-to-display local PAPER bootstrap error."""


def parse_reference_template() -> dict[str, str]:
    if not REFERENCE_TEMPLATE.is_file():
        raise LocalPaperError(f"Missing reference template: {REFERENCE_TEMPLATE.relative_to(ROOT)}")

    values: dict[str, str] = {}
    for line_number, raw_line in enumerate(
        REFERENCE_TEMPLATE.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise LocalPaperError(
                f"Invalid reference template entry on line {line_number}; expected KEY=op://..."
            )
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key in values:
            raise LocalPaperError(f"Duplicate reference template key: {key}")
        values[key] = value

    expected_values = {key: expected[0] for key, expected in EXPECTED_REFERENCES.items()}
    if values != expected_values:
        missing = sorted(expected_values.keys() - values.keys())
        unexpected = sorted(values.keys() - expected_values.keys())
        changed = sorted(
            key for key in values.keys() & expected_values.keys() if values[key] != expected_values[key]
        )
        raise LocalPaperError(
            f"Reference template mismatch; missing={missing}, unexpected={unexpected}, changed={changed}."
        )
    return values


def service_blocks(compose_text: str) -> dict[str, str]:
    try:
        services_text = compose_text.split("services:\n", 1)[1].split("\nvolumes:", 1)[0]
    except IndexError as exc:
        raise LocalPaperError("The local PAPER Compose overlay has no services section.") from exc

    starts = list(re.finditer(r"(?m)^  ([a-z][a-z0-9-]*):\s*$", services_text))
    return {
        match.group(1): services_text[
            match.end() : starts[index + 1].start()
            if index + 1 < len(starts)
            else len(services_text)
        ]
        for index, match in enumerate(starts)
    }


def run_static_check() -> None:
    for path in (BASE_COMPOSE, OVERLAY_COMPOSE, REFERENCE_TEMPLATE):
        if not path.is_file():
            raise LocalPaperError(f"Missing required file: {path.relative_to(ROOT)}")

    parse_reference_template()
    overlay = OVERLAY_COMPOSE.read_text(encoding="utf-8")
    services = service_blocks(overlay)

    if services.keys() != EXPECTED_CONTAINERS.keys():
        missing = sorted(EXPECTED_CONTAINERS.keys() - services.keys())
        extra = sorted(services.keys() - EXPECTED_CONTAINERS.keys())
        raise LocalPaperError(f"Overlay service mismatch; missing={missing}, extra={extra}.")

    container_names = re.findall(r"(?m)^    container_name:\s*([^\s#]+)\s*$", overlay)
    if len(container_names) != len(EXPECTED_CONTAINERS) or set(container_names) != set(
        EXPECTED_CONTAINERS.values()
    ):
        raise LocalPaperError("Every upstream service must have its unique local-paper container name.")

    missing_ports = sorted(port for port in EXPECTED_PORTS if port not in overlay)
    if missing_ports:
        raise LocalPaperError(f"Missing required loopback port mappings: {missing_ports}.")

    if (
        "ghcr.io/openbyteinc/quantdinger-backend:5.5.1" not in overlay
        or "ghcr.io/openbyteinc/quantdinger-frontend:5.0.20" not in overlay
    ):
        raise LocalPaperError("The upstream backend and frontend image pins have changed.")
    if "!override" not in overlay or ".env:/app/.env" in overlay or "./:/workspace" in overlay:
        raise LocalPaperError("Overlay must remove every dotenv/workspace mount using Compose !override.")
    if "QUANTDINGER_ENV_FILE: " + DOTENV_PATH not in overlay:
        raise LocalPaperError("Backend dotenv loading must use the safe nonexistent path.")

    for service in PYTHON_SERVICES:
        if "environment: *local-paper-backend-environment" not in services[service]:
            raise LocalPaperError(f"Backend Python service {service} is missing inherited secrets.")

    if 'profiles: ["local-paper-disabled"]' not in services["mobile"]:
        raise LocalPaperError("The upstream mobile service must be disabled for the local PAPER stack.")


def onepassword_environment() -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if key in DOCKER_ENV_KEYS
    }
    environment.setdefault("PATH", os.defpath)
    environment.setdefault("HOME", str(Path.home()))
    for key, value in os.environ.items():
        if key.startswith("OP_SESSION_"):
            environment[key] = value
    for key in (
        "OP_SERVICE_ACCOUNT_TOKEN",
        "OP_CONNECT_HOST",
        "OP_CONNECT_TOKEN",
        "OP_ACCOUNT",
        "OP_ACCOUNT_ID",
    ):
        if key in os.environ:
            environment[key] = os.environ[key]
    return environment


def validate_secret(name: str, value: str) -> None:
    if not value or not value.strip():
        raise LocalPaperError(f"The 1Password value for {name} is empty.")
    if len(value.encode("utf-8")) > 4096:
        raise LocalPaperError(f"The 1Password value for {name} is too long.")
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise LocalPaperError(f"The 1Password value for {name} contains unsafe control characters.")
    if value != value.strip():
        raise LocalPaperError(f"The 1Password value for {name} has leading or trailing whitespace.")

    minimum_bytes = {
        "ADMIN_PASSWORD": 12,
        "database password": 24,
        "SECRET_KEY": 32,
        "CREDENTIAL_ENCRYPTION_KEY": 32,
    }[name]
    if len(value.encode("utf-8")) < minimum_bytes:
        raise LocalPaperError(
            f"The 1Password value for {name} is too short; it must be at least {minimum_bytes} bytes."
        )
    if value.lower() in {"123456", "quantdinger123", "password", "changeme", "change-me"}:
        raise LocalPaperError(f"The 1Password value for {name} is a public default and is unsafe.")


def read_onepassword_value(reference: str, name: str) -> str:
    executable = shutil.which("op")
    if not executable:
        raise LocalPaperError("The 1Password CLI (op) is required to resolve local PAPER secrets.")

    try:
        result = subprocess.run(
            [executable, "read", reference],
            stdin=None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=onepassword_environment(),
            timeout=90,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise LocalPaperError(f"Timed out while resolving the 1Password reference for {name}.") from exc
    except OSError as exc:
        raise LocalPaperError(f"Could not run 1Password CLI while resolving {name}.") from exc

    if result.returncode != 0:
        raise LocalPaperError(
            f"Could not resolve {name} from {reference}; confirm the Dev item field exists and op is signed in."
        )

    raw_value = result.stdout
    if raw_value.endswith(b"\r\n"):
        raw_value = raw_value[:-2]
    elif raw_value.endswith(b"\n"):
        raw_value = raw_value[:-1]
    try:
        value = raw_value.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LocalPaperError(f"The 1Password value for {name} is not valid UTF-8.") from exc
    validate_secret(name, value)
    return value


def resolve_secrets(references: dict[str, str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for reference_key, (_, name) in EXPECTED_REFERENCES.items():
        values[name] = read_onepassword_value(references[reference_key], name)

    if len(set(values.values())) != len(values):
        raise LocalPaperError("The four 1Password values must be distinct secrets.")
    return values


def docker_environment(secret_values: dict[str, str] | None = None) -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if key in DOCKER_ENV_KEYS
    }
    environment.setdefault("PATH", os.defpath)
    environment.setdefault("HOME", str(Path.home()))

    if secret_values is None:
        # Compose requires interpolation values to parse the model for ps/stop.
        # These sentinels are never used by up or applied to a container.
        environment.update(
            {
            "LOCAL_PAPER_ADMIN_PASSWORD": "local-paper-maintenance-only",
            "LOCAL_PAPER_DATABASE_PASSWORD": "local-paper-maintenance-only",
            "LOCAL_PAPER_DATABASE_URL": (
                "postgresql://quantdinger:maintenance-only@postgres:5432/quantdinger"
            ),
                "LOCAL_PAPER_SECRET_KEY": "local-paper-maintenance-only",
                "LOCAL_PAPER_CREDENTIAL_ENCRYPTION_KEY": "local-paper-maintenance-only",
            }
        )
        return environment

    database_password = secret_values["database password"]
    environment.update(
        {
            "LOCAL_PAPER_ADMIN_PASSWORD": secret_values["ADMIN_PASSWORD"],
            "LOCAL_PAPER_DATABASE_PASSWORD": database_password,
            "LOCAL_PAPER_DATABASE_URL": (
                "postgresql://quantdinger:"
                + quote(database_password, safe="")
                + "@postgres:5432/quantdinger"
            ),
            "LOCAL_PAPER_SECRET_KEY": secret_values["SECRET_KEY"],
            "LOCAL_PAPER_CREDENTIAL_ENCRYPTION_KEY": secret_values[
                "CREDENTIAL_ENCRYPTION_KEY"
            ],
        }
    )
    return environment


def compose_command(*arguments: str) -> list[str]:
    return [
        "docker",
        "compose",
        "--env-file",
        os.devnull,
        "--project-directory",
        str(ROOT),
        "--project-name",
        PROJECT_NAME,
        "--file",
        str(BASE_COMPOSE),
        "--file",
        str(OVERLAY_COMPOSE),
        *arguments,
    ]


def run_compose(
    arguments: tuple[str, ...], environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    if not shutil.which("docker"):
        raise LocalPaperError("Docker CLI is required; install Docker Desktop and ensure docker is on PATH.")
    try:
        result = subprocess.run(
            compose_command(*arguments),
            cwd=ROOT,
            env=environment,
            stdin=None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=900,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise LocalPaperError("Docker Compose timed out; no command output was printed.") from exc
    except OSError as exc:
        raise LocalPaperError("Could not run Docker Compose; no command output was printed.") from exc
    if result.returncode != 0:
        action = " ".join(arguments[:2])
        raise LocalPaperError(
            f"Docker Compose {action} failed with exit code {result.returncode}; "
            "output was suppressed to protect credentials."
        )
    return result


def run_up() -> None:
    run_static_check()
    references = parse_reference_template()
    secret_values = resolve_secrets(references)
    environment = docker_environment(secret_values)

    # Validate interpolation and Compose merging without printing or saving the rendered model.
    run_compose(("config", "--quiet"), environment)
    run_compose(("up", "--detach"), environment)
    print("Local PAPER services started. Use scripts/local-paper.py status to inspect them.")


def run_status() -> None:
    result = run_compose(("ps",), docker_environment())
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")


def run_stop() -> None:
    run_compose(("stop",), docker_environment())
    print("Local PAPER services stopped. Scoped data volumes were retained.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("up", "status", "stop", "check"))
    arguments = parser.parse_args(argv)

    try:
        if arguments.command == "check":
            run_static_check()
            print(
                "Local PAPER files and 1Password references are valid. "
                "This check did not run Docker or resolve credentials."
            )
        elif arguments.command == "up":
            run_up()
        elif arguments.command == "status":
            run_status()
        else:
            run_stop()
    except LocalPaperError as exc:
        print(f"local-paper: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
