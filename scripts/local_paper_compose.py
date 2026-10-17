"""Run the bounded local paper Compose actions with an explicit frontend image."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
BASE_COMPOSE = REPOSITORY_ROOT / "docker-compose.local-paper.yml"
ACTIVE_OVERLAY = REPOSITORY_ROOT / "docker-compose.local-paper.active.yml"
PROJECT = "quantdinger-local-paper"
IMAGE_FILE_VARIABLE = "LOCAL_PAPER_FRONTEND_IMAGE_FILE"
IMAGE_VARIABLE = "LOCAL_PAPER_FRONTEND_IMAGE"
IMAGE_ID_PATTERN = re.compile(r"sha256:[0-9a-f]{64}\Z")


def _read_image_id() -> str:
    image_path = os.environ.get(IMAGE_FILE_VARIABLE)
    if not image_path:
        raise ValueError(f"{IMAGE_FILE_VARIABLE} must point to the required image ID state file.")
    try:
        contents = Path(image_path).read_text(encoding="ascii")
    except (OSError, UnicodeError):
        raise ValueError("Unable to read the required frontend image ID state file.") from None

    image_id = contents[:-1] if contents.endswith("\n") else contents
    if not IMAGE_ID_PATTERN.fullmatch(image_id):
        raise ValueError(
            "The frontend image ID state file must contain exactly one sha256 image ID."
        )
    return image_id


def _compose_command(*arguments: str) -> list[str]:
    return [
        "docker",
        "compose",
        "--env-file=/dev/null",
        "-p",
        PROJECT,
        "-f",
        str(BASE_COMPOSE),
        "-f",
        str(ACTIVE_OVERLAY),
        *arguments,
    ]


def _run_config(image_id: str) -> int:
    environment = os.environ.copy()
    environment[IMAGE_VARIABLE] = image_id
    try:
        result = subprocess.run(
            _compose_command("config", "--quiet"),
            cwd=REPOSITORY_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        print("Docker Compose config could not be run.", file=sys.stderr)
        return 1
    if result.returncode != 0:
        print(f"Docker Compose config failed (exit code {result.returncode}).", file=sys.stderr)
        return 1
    return 0


def _inspect_local_image(image_id: str) -> bool:
    try:
        result = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image_id],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        result = None
    returned_id = "" if result is None else result.stdout
    if returned_id.endswith("\n"):
        returned_id = returned_id[:-1]
    if result is None or result.returncode != 0 or returned_id != image_id:
        print(
            "Required frontend image is not available locally or its inspected ID did not match; "
            "startup was not attempted.",
            file=sys.stderr,
        )
        return False
    return True


def _run_up(image_id: str, action: str) -> int:
    if _run_config(image_id) != 0 or not _inspect_local_image(image_id):
        return 1

    if action == "frontend-up":
        up_arguments = ("up", "-d", "--no-deps", "--pull", "never", "--no-build", "frontend")
    else:
        up_arguments = ("up", "-d", "--pull", "never", "--no-build")
    environment = os.environ.copy()
    environment[IMAGE_VARIABLE] = image_id
    try:
        result = subprocess.run(
            _compose_command(*up_arguments),
            cwd=REPOSITORY_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        print(f"Docker Compose {action} could not be run.", file=sys.stderr)
        return 1
    if result.returncode != 0:
        print(f"Docker Compose {action} failed (exit code {result.returncode}).", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1 or arguments[0] not in {"config", "frontend-up", "runtime-up"}:
        print(
            "Usage: local_paper_compose.py {config|frontend-up|runtime-up}",
            file=sys.stderr,
        )
        return 2
    try:
        image_id = _read_image_id()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    if arguments[0] == "config":
        return _run_config(image_id)
    return _run_up(image_id, arguments[0])


if __name__ == "__main__":
    raise SystemExit(main())
