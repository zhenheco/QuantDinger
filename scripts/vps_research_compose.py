#!/usr/bin/env python3
"""Bounded launcher for the self-owned VPS research Compose project."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = REPOSITORY_ROOT / "docker-compose.vps-research.yml"
MANIFEST_ENV = "QD_RESEARCH_IMAGE_MANIFEST"
IMAGE_NAMES = ("backend", "frontend", "postgres", "redis")
CREDENTIAL_NAMES = (
    "ADMIN_PASSWORD",
    "POSTGRES_PASSWORD",
    "SECRET_KEY",
    "CREDENTIAL_ENCRYPTION_KEY",
)
MAX_CREDENTIAL_BYTES = 4096
IMAGE_ID_PATTERN = re.compile(r"sha256:[0-9a-f]{64}\Z")
INSPECT_FORMAT = "{{.Id}}|{{.Os}}|{{.Architecture}}"
DOCKER_COMMAND_TIMEOUT_SECONDS = 30
COMPOSE_START_TIMEOUT_SECONDS = 660
DATABASE_WAIT_TIMEOUT_SECONDS = 180
APP_WAIT_TIMEOUT_SECONDS = 600
DOCKER_ENV_NAMES = (
    "PATH",
    "HOME",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_TLS_VERIFY",
    "DOCKER_CERT_PATH",
    "XDG_RUNTIME_DIR",
    "TMPDIR",
    "NO_COLOR",
)


class LaunchError(Exception):
    """Safe-to-display validation failure without input values."""


def _read_manifest(environ: dict[str, str]) -> dict[str, str]:
    raw_path = environ.get(MANIFEST_ENV, "")
    if not raw_path:
        raise LaunchError("active image manifest path is required")
    path = Path(raw_path)
    if not path.is_absolute():
        raise LaunchError("active image manifest path must be absolute")

    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise LaunchError("active image manifest must be a regular file")
        if before.st_uid != os.getuid() or before.st_mode & 0o077:
            raise LaunchError("active image manifest must be owner-only")
        if before.st_size > 4096:
            raise LaunchError("active image manifest is too large")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            opened = os.fstat(handle.fileno())
            if (
                not stat.S_ISREG(opened.st_mode)
                or opened.st_ino != before.st_ino
                or opened.st_uid != os.getuid()
                or opened.st_mode & 0o077
            ):
                raise LaunchError("active image manifest changed during validation")
            raw = handle.read(4097)
    except LaunchError:
        raise
    except (OSError, UnicodeError):
        raise LaunchError("active image manifest is unavailable") from None

    if len(raw) > 4096:
        raise LaunchError("active image manifest is too large")
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        raise LaunchError("active image manifest is invalid") from None
    if not isinstance(parsed, dict) or set(parsed) != {"schema_version", "images"}:
        raise LaunchError("active image manifest is invalid")
    if type(parsed["schema_version"]) is not int or parsed["schema_version"] != 1:
        raise LaunchError("active image manifest version is unsupported")
    images = parsed["images"]
    if not isinstance(images, dict) or set(images) != set(IMAGE_NAMES):
        raise LaunchError("active image manifest must name exactly four images")
    if any(not isinstance(images[name], str) or not IMAGE_ID_PATTERN.fullmatch(images[name]) for name in IMAGE_NAMES):
        raise LaunchError("active image manifest contains an invalid image ID")
    return {name: images[name] for name in IMAGE_NAMES}


def _read_credentials(environ: dict[str, str]) -> dict[str, str]:
    """Prefer systemd credentials; retain OP env injection and reject conflicts."""
    if "CREDENTIALS_DIRECTORY" not in environ:
        return _validated_environment_credentials(environ)

    raw_directory = environ.get("CREDENTIALS_DIRECTORY", "")
    directory = Path(raw_directory)
    if not raw_directory or not directory.is_absolute():
        raise LaunchError("systemd credential directory must be an absolute path")

    if not hasattr(os, "O_NOFOLLOW"):
        raise LaunchError("safe systemd credential reads are unavailable")
    directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    try:
        directory_fd = os.open(directory, directory_flags)
    except OSError:
        raise LaunchError("systemd credential directory is unavailable") from None

    try:
        if not stat.S_ISDIR(os.fstat(directory_fd).st_mode):
            raise LaunchError("systemd credential directory is invalid")
        try:
            entries = set(os.listdir(directory_fd))
        except OSError:
            raise LaunchError("systemd credential directory is unavailable") from None
        if entries != set(CREDENTIAL_NAMES):
            raise LaunchError("systemd credential directory must contain exactly four credentials")

        file_credentials: dict[str, str] = {}
        file_flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        for name in CREDENTIAL_NAMES:
            try:
                descriptor = os.open(name, file_flags, dir_fd=directory_fd)
            except OSError:
                raise LaunchError("systemd credential file is invalid") from None
            try:
                metadata = os.fstat(descriptor)
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
                    raise LaunchError("systemd credential file is invalid")
                if metadata.st_size > MAX_CREDENTIAL_BYTES:
                    raise LaunchError("systemd credential file exceeds the allowed size")
                chunks = []
                remaining = MAX_CREDENTIAL_BYTES + 1
                while remaining:
                    chunk = os.read(descriptor, remaining)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                contents = b"".join(chunks)
            except OSError:
                raise LaunchError("systemd credential file is invalid") from None
            finally:
                os.close(descriptor)
            if len(contents) > MAX_CREDENTIAL_BYTES:
                raise LaunchError("systemd credential file exceeds the allowed size")
            try:
                file_credentials[name] = contents.decode("utf-8")
            except UnicodeDecodeError:
                raise LaunchError("systemd credential file is invalid") from None

        file_credentials = _validated_credentials(file_credentials)
        environment_names = set(environ) & set(CREDENTIAL_NAMES)
        if environment_names:
            if environment_names != set(CREDENTIAL_NAMES):
                raise LaunchError("credential environment and systemd sources disagree")
            environment_credentials = _validated_environment_credentials(environ)
            if environment_credentials != file_credentials:
                raise LaunchError("credential environment and systemd sources disagree")
        return file_credentials
    finally:
        os.close(directory_fd)


def _validated_environment_credentials(environ: dict[str, str]) -> dict[str, str]:
    return _validated_credentials({name: environ.get(name, "") for name in CREDENTIAL_NAMES})


def _validated_credentials(credentials: dict[str, str]) -> dict[str, str]:
    for name in CREDENTIAL_NAMES:
        value = credentials.get(name, "")
        if not isinstance(value, str) or not value or not value.strip() or any(
            character in value for character in ("\x00", "\n", "\r")
        ):
            raise LaunchError(f"required credential input is missing or invalid: {name}")
    return {name: credentials[name] for name in CREDENTIAL_NAMES}


def _research_origin(environ: dict[str, str]) -> str:
    origin = environ.get("QD_RESEARCH_PUBLIC_ORIGIN", "")
    try:
        parts = urlsplit(origin)
        valid = (
            parts.scheme == "https"
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
            and parts.path in ("", "/")
            and not parts.query
            and not parts.fragment
        )
        _ = parts.port
    except ValueError:
        valid = False
    if not valid:
        raise LaunchError("public research origin must be a valid HTTPS origin")
    return origin.rstrip("/")


def _image_references(images: dict[str, str]) -> dict[str, str]:
    return {
        name: f"localhost/qd-vps-research-{name}:{image_id.removeprefix('sha256:')}"
        for name, image_id in images.items()
    }


def _docker_environment(environ: dict[str, str]) -> dict[str, str]:
    return {name: environ[name] for name in DOCKER_ENV_NAMES if environ.get(name) is not None}


def _compose_environment(
    environ: dict[str, str], credentials: dict[str, str], origin: str, images: dict[str, str]
) -> dict[str, str]:
    values = _docker_environment(environ)
    values.update(credentials)
    values.update(
        {
            "DATABASE_URL": (
                "postgresql://quantdinger:"
                + quote(credentials["POSTGRES_PASSWORD"], safe="")
                + "@postgres:5432/quantdinger"
            ),
            "QD_RESEARCH_PUBLIC_ORIGIN": origin,
            "QD_RESEARCH_BACKEND_IMAGE": images["backend"],
            "QD_RESEARCH_FRONTEND_IMAGE": images["frontend"],
            "QD_RESEARCH_POSTGRES_IMAGE": images["postgres"],
            "QD_RESEARCH_REDIS_IMAGE": images["redis"],
            "REDIS_PASSWORD": "",
            "CELERY_REDIS_PASSWORD": "",
            "CELERY_BROKER_URL": "",
            "CELERY_RESULT_BACKEND": "",
        }
    )
    return values


def _invoke(
    command: list[str],
    environment: dict[str, str],
    *,
    capture_stdout: bool = False,
    timeout_seconds: int = DOCKER_COMMAND_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            command,
            cwd=REPOSITORY_ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        raise LaunchError("bounded Docker command timed out") from None
    except OSError:
        return None


def _compose_prefix() -> list[str]:
    return [
        "docker",
        "compose",
        "--env-file",
        "/dev/null",
        "-f",
        str(COMPOSE_FILE),
    ]


def _validate_local_images(
    image_ids: dict[str, str], image_refs: dict[str, str], environment: dict[str, str]
) -> None:
    for name in IMAGE_NAMES:
        result = _invoke(
            ["docker", "image", "inspect", "--format", INSPECT_FORMAT, image_refs[name]],
            environment,
            capture_stdout=True,
        )
        if result is None or result.returncode != 0:
            raise LaunchError(f"local {name} image inspection failed")
        fields = (result.stdout or "").strip().split("|")
        if (
            len(fields) != 3
            or fields[0] != image_ids[name]
            or fields[1] != "linux"
            or fields[2] != "amd64"
        ):
            raise LaunchError(f"local {name} image does not match the manifest linux/amd64 ID")


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1 or arguments[0] not in {"config", "database-up", "app-up"}:
        print("usage: vps_research_compose.py {config|database-up|app-up}", file=sys.stderr)
        return 2

    command_name = arguments[0]
    try:
        image_ids = _read_manifest(os.environ)
        credentials = _read_credentials(os.environ)
        origin = _research_origin(os.environ)
        image_refs = _image_references(image_ids)
        compose_environment = _compose_environment(os.environ, credentials, origin, image_refs)
        docker_environment = _docker_environment(os.environ)

        configured = _invoke(
            _compose_prefix() + ["config", "--quiet"],
            compose_environment,
        )
        if configured is None or configured.returncode != 0:
            raise LaunchError("VPS research Compose configuration validation failed")
        _validate_local_images(image_ids, image_refs, docker_environment)

        if command_name == "config":
            print("VPS research Compose configuration and local images are valid")
            return 0
        if command_name == "database-up":
            start_command = _compose_prefix() + [
                "up",
                "-d",
                "--wait",
                "--wait-timeout",
                str(DATABASE_WAIT_TIMEOUT_SECONDS),
                "postgres",
                "redis",
                "redis-jobs",
            ]
        else:
            start_command = _compose_prefix() + [
                "up",
                "-d",
                "--no-deps",
                "--wait",
                "--wait-timeout",
                str(APP_WAIT_TIMEOUT_SECONDS),
                "api",
                "frontend",
            ]
        started = _invoke(
            start_command,
            compose_environment,
            timeout_seconds=COMPOSE_START_TIMEOUT_SECONDS,
        )
        if started is None or started.returncode != 0:
            raise LaunchError(f"VPS research {command_name} command failed")
        print(f"VPS research {command_name} command completed")
        return 0
    except LaunchError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
