"""Contract tests for the bounded VPS research deployment."""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest
from flask import Flask, jsonify

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

EXPECTED_ROUTE_METHODS = frozenset(
    {
        ("auth.get_security_config", "GET"),
        ("auth.login", "POST"),
        ("auth.logout", "POST"),
        ("auth.get_user_info", "GET"),
        ("health.api_health_check", "GET"),
        ("kline.get_kline", "GET"),
        ("market.get_public_config", "GET"),
        ("market.get_market_types", "GET"),
        ("market.get_menu_footer_config", "GET"),
        ("market.search_symbols", "GET"),
        ("market.get_hot_symbols", "GET"),
        ("market.get_watchlist", "GET"),
        ("market.add_watchlist", "POST"),
        ("market.remove_watchlist", "POST"),
        ("market.get_watchlist_prices", "GET"),
        ("market.get_price", "GET"),
        ("settings.get_public_config", "GET"),
        ("settings.get_brand_config", "GET"),
        ("settings.get_market_catalog", "GET"),
        ("policy.get_broker_market_policy", "GET"),
        ("strategy.verify_strategy", "POST"),
        ("strategy.get_strategy_workspace", "GET"),
        ("strategy.get_unread_notification_count", "GET"),
        ("strategy.get_strategy_notifications", "GET"),
        ("strategy.list_script_templates", "GET"),
        ("strategy.list_script_sources", "GET"),
        ("strategy.get_script_source_detail", "GET"),
        ("strategy.create_script_source", "POST"),
        ("strategy.update_script_source", "POST"),
        ("strategy.update_script_source", "PUT"),
        ("strategy.compile_script_source_v2", "POST"),
        ("strategy.delete_script_source", "DELETE"),
        ("strategy.delete_script_source", "POST"),
        ("strategy.list_script_source_versions", "GET"),
        ("strategy.get_script_source_version", "GET"),
        ("strategy.restore_script_source_version", "POST"),
        ("backtest_center.run_strategy_backtest", "POST"),
        ("backtest_center.list_strategy_backtests", "GET"),
        ("backtest_center.get_strategy_backtest", "GET"),
    }
)

SOURCE_ROUTE_MODULES = {
    "backend_api_python/app/openapi/routes/health.py": {"blp": "health"},
    "backend_api_python/app/routes/auth.py": {"auth_blp": "auth"},
    "backend_api_python/app/routes/kline.py": {"kline_blp": "kline"},
    "backend_api_python/app/routes/market.py": {"market_blp": "market"},
    "backend_api_python/app/routes/settings.py": {"settings_blp": "settings"},
    "backend_api_python/app/routes/policy.py": {"policy_blp": "policy"},
    "backend_api_python/app/routes/strategy_notifications.py": {"strategy_blp": "strategy"},
    "backend_api_python/app/routes/strategy.py": {"strategy_blp": "strategy"},
    "backend_api_python/app/routes/script_source_routes.py": {"strategy_blp": "strategy"},
    "backend_api_python/app/routes/backtest_center.py": {"backtest_center_blp": "backtest_center"},
}


def _source_route_methods() -> set[tuple[str, str]]:
    pairs = set()
    for relative_path, blueprint_names in SOURCE_ROUTE_MODULES.items():
        source = (REPOSITORY_ROOT / relative_path).read_text(encoding="utf-8")
        module = ast.parse(source, filename=relative_path)
        for node in ast.walk(module):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if (
                    not isinstance(decorator, ast.Call)
                    or not isinstance(decorator.func, ast.Attribute)
                    or decorator.func.attr != "route"
                    or not isinstance(decorator.func.value, ast.Name)
                ):
                    continue
                blueprint = blueprint_names.get(decorator.func.value.id)
                methods = next(
                    (keyword.value for keyword in decorator.keywords if keyword.arg == "methods"),
                    None,
                )
                if blueprint is None or not isinstance(methods, (ast.List, ast.Tuple)):
                    continue
                pairs.update(
                    (f"{blueprint}.{node.name}", method.value)
                    for method in methods.elts
                    if isinstance(method, ast.Constant) and isinstance(method.value, str)
                )
    return pairs


def _registered_application() -> Flask:
    from deployment.vps_research.guard import ALLOWED_ROUTE_METHODS, install_research_guard

    application = Flask("vps_research_test")
    application.config["TESTING"] = True
    methods_by_endpoint: dict[str, set[str]] = defaultdict(set)
    for endpoint, method in ALLOWED_ROUTE_METHODS:
        methods_by_endpoint[endpoint].add(method)

    paths = {
        "health.api_health_check": "/api/health",
        "auth.login": "/api/auth/login",
        "market.get_public_config": "/api/market/config",
        "policy.get_broker_market_policy": "/api/policy/broker-market",
        "strategy.verify_strategy": "/api/strategies/verify",
        "strategy.get_strategy_workspace": "/api/strategies/ai-workspace/1",
        "strategy.get_unread_notification_count": "/api/strategies/notifications/unread-count",
        "strategy.get_strategy_notifications": "/api/strategies/notifications",
        "backtest_center.run_strategy_backtest": "/api/backtest/run",
    }
    for index, (endpoint, methods) in enumerate(sorted(methods_by_endpoint.items())):
        path = paths.get(endpoint, f"/_route-contract/{index}")
        application.add_url_rule(
            path,
            endpoint=endpoint,
            view_func=lambda endpoint=endpoint, **_kwargs: jsonify({"view": endpoint}),
            methods=sorted(methods),
        )

    forbidden_routes = (
        ("/api/quick-trade/place-order", "quick_trade.place_order", ["POST"]),
        ("/api/strategies/<int:strategy_id>/start", "strategy.start_strategy", ["POST"]),
        (
            "/api/strategies/script-sources/publish",
            "strategy.publish_script_source",
            ["POST"],
        ),
        (
            "/api/strategies/ai-workspace/turn",
            "strategy.run_strategy_workspace_turn",
            ["POST"],
        ),
        ("/api/agent/v1/jobs", "agent_v1.list_user_jobs", ["GET"]),
    )
    for path, endpoint, methods in forbidden_routes:
        application.add_url_rule(
            path,
            endpoint=endpoint,
            view_func=lambda endpoint=endpoint, **_kwargs: jsonify({"view": endpoint}),
            methods=methods,
        )

    install_research_guard(application)
    return application


def test_research_guard_allows_only_research_views_before_dispatch():
    from deployment.vps_research.guard import ALLOWED_ROUTE_METHODS

    assert ALLOWED_ROUTE_METHODS == EXPECTED_ROUTE_METHODS
    application = _registered_application()
    denied_views: list[str] = []

    def view(name: str, *, denied: bool = False):
        def respond(*_args, **_kwargs):
            if denied:
                denied_views.append(name)
            return jsonify({"view": name})

        return respond

    application.view_functions["health.api_health_check"] = view("health.api_health_check")
    application.view_functions["auth.login"] = view("auth.login")
    application.view_functions["market.get_public_config"] = view("market.get_public_config")
    application.view_functions["backtest_center.run_strategy_backtest"] = view(
        "backtest_center.run_strategy_backtest"
    )
    application.view_functions["quick_trade.place_order"] = view("quick_trade.place_order", denied=True)
    application.view_functions["strategy.start_strategy"] = view("strategy.start_strategy", denied=True)
    application.view_functions["strategy.publish_script_source"] = view(
        "strategy.publish_script_source", denied=True
    )
    application.view_functions["agent_v1.list_user_jobs"] = view("agent_v1.list_user_jobs", denied=True)

    client = application.test_client()
    assert client.get("/api/health").get_json() == {"view": "health.api_health_check"}
    assert client.post("/api/auth/login", json={}).get_json() == {"view": "auth.login"}
    assert client.get("/api/market/config").get_json() == {"view": "market.get_public_config"}
    assert client.get("/api/policy/broker-market").get_json() == {
        "view": "policy.get_broker_market_policy"
    }
    assert client.post("/api/strategies/verify", json={}).get_json() == {
        "view": "strategy.verify_strategy"
    }
    assert client.get("/api/strategies/ai-workspace/1").get_json() == {
        "view": "strategy.get_strategy_workspace"
    }
    assert client.get("/api/strategies/notifications/unread-count").get_json() == {
        "view": "strategy.get_unread_notification_count"
    }
    assert client.get("/api/strategies/notifications").get_json() == {
        "view": "strategy.get_strategy_notifications"
    }
    assert client.post("/api/backtest/run", json={"params": {}}).get_json() == {
        "view": "backtest_center.run_strategy_backtest"
    }

    denied_requests = (
        ("POST", "/api/quick-trade/place-order"),
        ("POST", "/api/strategies/7/start"),
        ("GET", "/api/agent/v1/jobs"),
        ("POST", "/api/strategies/script-sources%2Fpublish"),
        ("POST", "/api/strategies/ai-workspace/turn"),
        ("GET", "/api/auth/login"),
        ("GET", "/api/no-such-endpoint"),
    )
    for method, path in denied_requests:
        response = client.open(path, method=method)
        assert response.status_code == 403
        assert "research" in response.get_json()["message"].lower()

    assert denied_views == []


def test_research_allowlist_pairs_exist_in_current_route_source():
    from deployment.vps_research.guard import ALLOWED_ROUTE_METHODS

    assert ALLOWED_ROUTE_METHODS == EXPECTED_ROUTE_METHODS
    assert ALLOWED_ROUTE_METHODS <= _source_route_methods()


def test_research_guard_fails_closed_when_required_route_is_missing():
    from deployment.vps_research.guard import install_research_guard

    application = Flask("vps_research_missing_route_test")
    application.add_url_rule(
        "/api/auth/login",
        endpoint="auth.login",
        view_func=lambda: "login",
        methods=["POST"],
    )

    with pytest.raises(RuntimeError, match="required research routes"):
        install_research_guard(application)

    assert application.before_request_funcs.get(None, []) == []


def test_research_compose_is_a_bounded_five_service_local_deployment(tmp_path: Path):
    image_digests = {
        "backend": "a" * 64,
        "frontend": "b" * 64,
        "postgres": "c" * 64,
        "redis": "d" * 64,
    }
    image_refs = {
        name: f"localhost/qd-vps-research-{name}:{digest}"
        for name, digest in image_digests.items()
    }
    compose_env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_RUNTIME_DIR": str(tmp_path / "runtime"),
        "TMPDIR": str(tmp_path),
        "QD_RESEARCH_PUBLIC_ORIGIN": "https://research.example.test",
        "QD_RESEARCH_BACKEND_IMAGE": image_refs["backend"],
        "QD_RESEARCH_FRONTEND_IMAGE": image_refs["frontend"],
        "QD_RESEARCH_POSTGRES_IMAGE": image_refs["postgres"],
        "QD_RESEARCH_REDIS_IMAGE": image_refs["redis"],
        "ADMIN_PASSWORD": "test-only-admin",
        "POSTGRES_PASSWORD": "compose@/db%pass",
        "SECRET_KEY": "test-only-session-key-0123456789abcdef",
        "CREDENTIAL_ENCRYPTION_KEY": "test-only-credential-key-0123456789abcdef",
        "DATABASE_URL": "postgresql://quantdinger:compose%40%2Fdb%25pass@postgres:5432/quantdinger",
    }
    compose_file = REPOSITORY_ROOT / "docker-compose.vps-research.yml"
    compose_command = ["docker-compose"] if shutil.which("docker-compose") else ["docker", "compose"]
    result = subprocess.run(
        [
            *compose_command,
            "--env-file",
            "/dev/null",
            "-f",
            str(compose_file),
            "config",
            "--format",
            "json",
        ],
        cwd=REPOSITORY_ROOT,
        env=compose_env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    config = json.loads(result.stdout)

    services = config["services"]
    assert set(services) == {"postgres", "redis", "redis-jobs", "api", "frontend"}
    expected_refs = {
        "postgres": image_refs["postgres"],
        "redis": image_refs["redis"],
        "redis-jobs": image_refs["redis"],
        "api": image_refs["backend"],
        "frontend": image_refs["frontend"],
    }
    cpu_total = 0.0
    memory_total = 0
    for name, service in services.items():
        assert service["image"] == expected_refs[name]
        assert service["pull_policy"] == "never"
        assert "build" not in service
        assert "env_file" not in service
        assert set(service.get("networks", {})) == {"research"}
        assert all(mount["type"] == "volume" for mount in service.get("volumes", []))
        assert "OP_SERVICE_ACCOUNT_TOKEN" not in service.get("environment", {})

        cpu_total += float(service["cpus"])
        memory = int(service["mem_limit"])
        swap = int(service["memswap_limit"])
        assert memory > 0
        assert swap == memory
        assert isinstance(service["pids_limit"], int) and 0 < service["pids_limit"] <= 256
        memory_total += memory

    assert cpu_total <= 2.0
    assert memory_total <= 3 * 1024**3

    assert services["api"].get("ports", []) == []
    assert services["postgres"].get("ports", []) == []
    assert services["redis"].get("ports", []) == []
    assert services["redis-jobs"].get("ports", []) == []
    frontend_ports = services["frontend"]["ports"]
    assert len(frontend_ports) == 1
    assert frontend_ports[0]["host_ip"] == "127.0.0.1"
    assert str(frontend_ports[0]["published"]) == "18888"
    assert frontend_ports[0]["target"] == 80

    api_env = services["api"]["environment"]
    assert api_env["QD_PROCESS_ROLE"] == "api"
    assert api_env["SKIP_STARTUP_HOOKS"] == "true"
    assert api_env["SKIP_AUTO_MIGRATE"] == "true"
    assert api_env["ADMIN_USER"] == "avy"
    assert api_env["ADMIN_PASSWORD"] == "test-only-admin"
    assert {name: api_env[name] for name in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM")} == {
        "SMTP_HOST": "",
        "SMTP_USER": "",
        "SMTP_PASSWORD": "",
        "SMTP_FROM": "",
    }
    assert api_env["QUANTDINGER_ENV_FILE"] == "/run/qd-vps-research-no-env/nonexistent.env"
    assert api_env["POSTGRES_USER"] == "quantdinger"
    assert api_env["POSTGRES_DB"] == "quantdinger"
    assert api_env["DATABASE_URL"] == compose_env["DATABASE_URL"]
    assert "POSTGRES_PASSWORD" not in api_env
    assert api_env["REDIS_PASSWORD"] == ""
    assert api_env["CELERY_REDIS_PASSWORD"] == ""
    assert api_env["CELERY_BROKER_URL"] == ""
    assert api_env["CELERY_RESULT_BACKEND"] == ""
    assert services["postgres"]["environment"]["POSTGRES_PASSWORD"] == "compose@/db%pass"
    assert services["frontend"]["environment"]["BACKEND_URL"] == "http://api:5000"

    expected_volumes = {
        "postgres_data": "quantdinger-vps-research-postgres",
        "redis_jobs_data": "quantdinger-vps-research-redis-jobs",
        "backend_data": "quantdinger-vps-research-backend-data",
    }
    assert {
        name: volume["name"]
        for name, volume in config["volumes"].items()
    } == expected_volumes
    assert not any(volume.get("external", False) for volume in config["volumes"].values())
    assert set(config["networks"]) == {"research"}
    assert config["networks"]["research"]["name"] == "quantdinger-vps-research"

    backend_dockerfile = (REPOSITORY_ROOT / "deployment/vps_research/Dockerfile.backend").read_text()
    frontend_dockerfile = (REPOSITORY_ROOT / "deployment/vps_research/Dockerfile.frontend").read_text()
    assert "ghcr.io/openbyteinc/quantdinger-backend@sha256:3730a3e9fcd17a21a77bc637b9edf561756cac6a73e38f76e42f789bdebd3226" in backend_dockerfile
    assert "requirements.lock" in backend_dockerfile
    assert "deployment.vps_research.wsgi:app" in backend_dockerfile
    assert "COPY . ." not in backend_dockerfile
    assert "ghcr.io/openbyteinc/quantdinger-frontend@sha256:54ae340bed13cdabc9b8d5f915a123d20e0c0067294714484d6ab80364eedad5" in frontend_dockerfile
    assert "COPY frontend-dist/ /usr/share/nginx/html/" in frontend_dockerfile
    assert "npm" not in frontend_dockerfile.lower()


def test_research_dockerfiles_use_the_public_repository_root_build_context():
    backend = (REPOSITORY_ROOT / "deployment/vps_research/Dockerfile.backend").read_text()
    frontend = (REPOSITORY_ROOT / "deployment/vps_research/Dockerfile.frontend").read_text()

    expected_backend_instructions = (
        "COPY backend_api_python/requirements.lock /tmp/requirements.lock",
        "COPY --chown=10001:10001 backend_api_python/app/ /app/app/",
        "COPY --chown=10001:10001 backend_api_python/migrations/ /app/migrations/",
        "COPY --chown=10001:10001 backend_api_python/gunicorn_config.py /app/gunicorn_config.py",
        "COPY --chown=10001:10001 deployment/vps_research/guard.py /app/deployment/vps_research/guard.py",
        "COPY --chown=10001:10001 deployment/vps_research/wsgi.py /app/deployment/vps_research/wsgi.py",
    )
    for instruction in expected_backend_instructions:
        assert instruction in backend
    assert "rm -rf /app/app /app/migrations /app/deployment/vps_research /app/gunicorn_config.py" in backend
    assert "COPY --from=" not in backend
    assert "COPY --from=" not in frontend
    assert "python -m pip install --no-cache-dir -r /tmp/requirements.lock" in backend
    assert "USER 10001:10001" in backend
    assert "ENTRYPOINT []" in backend
    assert "ENV SMTP_HOST= SMTP_USER= SMTP_PASSWORD= SMTP_FROM= " in backend
    assert "QUANTDINGER_ENV_FILE=/run/qd-vps-research-no-env/nonexistent.env" in backend
    assert "rm -f /app/.env" in backend
    assert "test ! -e /app/.env" in backend
    assert "test ! -e /run/qd-vps-research-no-env/nonexistent.env" in backend
    assert "COPY frontend-dist/ /usr/share/nginx/html/" in frontend


def test_research_systemd_unit_uses_only_encrypted_runtime_credentials():
    unit = (
        REPOSITORY_ROOT / "deployment/vps_research/quantdinger-vps-research.service"
    ).read_text(encoding="utf-8")
    encrypted_credentials = [
        line.split("=", 1)[1]
        for line in unit.splitlines()
        if line.startswith("LoadCredentialEncrypted=")
    ]

    assert {entry.split(":", 1)[0] for entry in encrypted_credentials} == {
        "ADMIN_PASSWORD",
        "POSTGRES_PASSWORD",
        "SECRET_KEY",
        "CREDENTIAL_ENCRYPTION_KEY",
    }
    assert len(encrypted_credentials) == 4
    assert all(entry.split(":", 1)[1].startswith("/etc/credstore.encrypted/") for entry in encrypted_credentials)
    assert "ExecStartPre=" in unit and " database-up" in unit
    assert "ExecStart=" in unit and " app-up" in unit
    assert "TimeoutStartSec=30min" in unit
    assert "Environment=QD_RESEARCH_PUBLIC_ORIGIN=" in unit
    assert "EnvironmentFile=" not in unit
    assert "LoadCredential=" not in unit
    assert "OP_SERVICE_ACCOUNT_TOKEN" not in unit
    assert "ADMIN_PASSWORD=" not in unit
    assert "POSTGRES_PASSWORD=" not in unit
    assert "SECRET_KEY=" not in unit
    assert "CREDENTIAL_ENCRYPTION_KEY=" not in unit


def _launcher_inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from scripts import vps_research_compose

    image_ids = {
        "backend": "sha256:" + "a" * 64,
        "frontend": "sha256:" + "b" * 64,
        "postgres": "sha256:" + "c" * 64,
        "redis": "sha256:" + "d" * 64,
    }
    manifest = tmp_path / "active-images.json"
    manifest.write_text(json.dumps({"schema_version": 1, "images": image_ids}), encoding="utf-8")
    manifest.chmod(0o600)

    monkeypatch.setenv("QD_RESEARCH_IMAGE_MANIFEST", str(manifest))
    monkeypatch.setenv("QD_RESEARCH_PUBLIC_ORIGIN", "https://research.example.test")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-only-admin")
    monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss:/%word")
    monkeypatch.setenv("SECRET_KEY", "synthetic-session-key-0123456789")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "synthetic-encryption-key-0123456789")  # gitleaks:allow: synthetic fixture
    monkeypatch.setenv("OP_SERVICE_ACCOUNT_TOKEN", "synthetic-op-token")
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    return vps_research_compose, manifest, image_ids


def test_launcher_reads_exact_systemd_credential_files_and_rejects_ambiguous_sources(
    tmp_path: Path,
):
    from scripts import vps_research_compose

    values = {
        "ADMIN_PASSWORD": "synthetic-admin-value",
        "POSTGRES_PASSWORD": "synthetic-postgres-value",
        "SECRET_KEY": "synthetic-session-value",
        "CREDENTIAL_ENCRYPTION_KEY": "synthetic-encryption-value",
    }
    credential_directory = tmp_path / "systemd-credentials"
    credential_directory.mkdir(mode=0o700)
    for name, value in values.items():
        path = credential_directory / name
        path.write_text(value, encoding="utf-8")
        path.chmod(0o600)

    file_environment = {"CREDENTIALS_DIRECTORY": str(credential_directory)}
    assert vps_research_compose._read_credentials(file_environment) == values
    assert vps_research_compose._read_credentials(values) == values
    assert vps_research_compose._read_credentials({**values, **file_environment}) == values

    with pytest.raises(vps_research_compose.LaunchError, match="sources disagree"):
        vps_research_compose._read_credentials(
            {**values, **file_environment, "ADMIN_PASSWORD": "different-synthetic-value"}
        )
    with pytest.raises(vps_research_compose.LaunchError, match="sources disagree"):
        vps_research_compose._read_credentials(
            {"ADMIN_PASSWORD": values["ADMIN_PASSWORD"], **file_environment}
        )

    unexpected = credential_directory / "EXTRA"
    unexpected.write_text("synthetic-extra", encoding="utf-8")
    with pytest.raises(vps_research_compose.LaunchError, match="exactly four"):
        vps_research_compose._read_credentials(file_environment)
    unexpected.unlink()

    outside_file = tmp_path / "outside-credential"
    outside_file.write_text("synthetic-outside-value", encoding="utf-8")
    (credential_directory / "ADMIN_PASSWORD").unlink()
    (credential_directory / "ADMIN_PASSWORD").symlink_to(outside_file)
    with pytest.raises(vps_research_compose.LaunchError) as error:
        vps_research_compose._read_credentials(file_environment)
    assert str(outside_file) not in str(error.value)
    assert "synthetic-outside-value" not in str(error.value)

    admin_password_file = credential_directory / "ADMIN_PASSWORD"
    admin_password_file.unlink()
    admin_password_file.write_text("x" * (vps_research_compose.MAX_CREDENTIAL_BYTES + 1), encoding="utf-8")
    admin_password_file.chmod(0o600)
    with pytest.raises(vps_research_compose.LaunchError, match="allowed size"):
        vps_research_compose._read_credentials(file_environment)


def _mock_launcher_docker(monkeypatch, launcher, image_ids, *, failure: str | None = None):
    launcher_calls = []
    image_refs = {
        name: f"localhost/qd-vps-research-{name}:{image_id.removeprefix('sha256:')}"
        for name, image_id in image_ids.items()
    }

    def fake_run(command, **kwargs):
        args = list(command)
        launcher_calls.append(
            {"args": args, "env": dict(kwargs["env"]), "timeout": kwargs.get("timeout")}
        )
        if args[-2:] == ["config", "--quiet"]:
            return subprocess.CompletedProcess(
                args,
                1 if failure == "config" else 0,
                stdout="",
                stderr="synthetic compose diagnostic",
            )
        if args[1:3] == ["image", "inspect"]:
            ref = args[-1]
            name = next(name for name, value in image_refs.items() if value == ref)
            if failure == "inspect":
                return subprocess.CompletedProcess(args, 1, stdout="", stderr="synthetic inspect diagnostic")
            actual_id = image_ids[name]
            if failure == "wrong-id" and name == "backend":
                actual_id = "sha256:" + "e" * 64
            architecture = "arm64" if failure == "architecture" and name == "backend" else "amd64"
            return subprocess.CompletedProcess(
                args,
                0,
                stdout=f"{actual_id}|linux|{architecture}\n",
                stderr="",
            )
        if "up" in args:
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected launcher command: {args}")

    monkeypatch.setattr(launcher.subprocess, "run", fake_run)
    return launcher_calls, image_refs


def test_launcher_bounds_docker_subprocesses_and_waits_for_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    launcher, _manifest, image_ids = _launcher_inputs(tmp_path, monkeypatch)
    calls, _image_refs = _mock_launcher_docker(monkeypatch, launcher, image_ids)

    assert launcher.main(["app-up"]) == 0
    assert all(
        isinstance(call["timeout"], (int, float)) and 0 < call["timeout"] <= 660
        for call in calls
    )
    assert "--wait" in calls[-1]["args"]
    wait_index = calls[-1]["args"].index("--wait-timeout")
    assert calls[-1]["args"][wait_index + 1] == "600"


def test_launcher_reports_timed_out_docker_without_echoing_diagnostics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    launcher, _manifest, _image_ids = _launcher_inputs(tmp_path, monkeypatch)

    def timeout_run(command, **kwargs):
        raise subprocess.TimeoutExpired(
            command,
            timeout=kwargs.get("timeout", 1),
            output="synthetic-sensitive-stdout",
            stderr="synthetic-sensitive-stderr",
        )

    monkeypatch.setattr(launcher.subprocess, "run", timeout_run)
    assert launcher.main(["config"]) != 0
    output = capsys.readouterr()
    assert "timed out" in output.err
    assert "synthetic-sensitive-stdout" not in output.out + output.err
    assert "synthetic-sensitive-stderr" not in output.out + output.err


def test_launcher_rejects_malformed_image_manifest_and_missing_credentials_before_docker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    launcher, manifest, image_ids = _launcher_inputs(tmp_path, monkeypatch)
    manifest.write_text(
        json.dumps({"schema_version": 1, "images": {**image_ids, "backend": "sha256:" + "A" * 64}}),
        encoding="utf-8",
    )
    calls, _ = _mock_launcher_docker(monkeypatch, launcher, image_ids)
    assert launcher.main(["database-up"]) != 0
    assert calls == []

    manifest.write_text(json.dumps({"schema_version": 1, "images": image_ids}), encoding="utf-8")
    manifest.chmod(0o644)
    assert launcher.main(["config"]) != 0
    assert calls == []

    manifest.chmod(0o600)
    monkeypatch.delenv("ADMIN_PASSWORD")
    assert launcher.main(["database-up"]) != 0
    assert calls == []
    monkeypatch.setenv("ADMIN_PASSWORD", "test-only-admin")
    assert launcher.main(["app-up", "--force-recreate"]) != 0
    assert calls == []
    output = capsys.readouterr()
    assert "synthetic-op-token" not in output.out + output.err


@pytest.mark.parametrize("failure", ["config", "inspect", "wrong-id", "architecture"])
def test_launcher_preflight_failures_never_reach_compose_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
):
    launcher, _manifest, image_ids = _launcher_inputs(tmp_path, monkeypatch)
    calls, _ = _mock_launcher_docker(monkeypatch, launcher, image_ids, failure=failure)

    assert launcher.main(["app-up"]) != 0
    assert not any("up" in call["args"] for call in calls)
    assert calls[0]["args"][-2:] == ["config", "--quiet"]


@pytest.mark.parametrize("command", ["config", "database-up", "app-up"])
def test_launcher_uses_only_fixed_arrays_and_keeps_credentials_out_of_argv_and_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
):
    launcher, _manifest, image_ids = _launcher_inputs(tmp_path, monkeypatch)
    calls, image_refs = _mock_launcher_docker(monkeypatch, launcher, image_ids)

    assert launcher.main([command]) == 0

    compose_prefix = [
        "docker",
        "compose",
        "--env-file",
        "/dev/null",
        "-f",
        str(REPOSITORY_ROOT / "docker-compose.vps-research.yml"),
    ]
    expected = [compose_prefix + ["config", "--quiet"]]
    expected.extend(
        [
            "docker",
            "image",
            "inspect",
            "--format",
            "{{.Id}}|{{.Os}}|{{.Architecture}}",
            image_refs[name],
        ]
        for name in ("backend", "frontend", "postgres", "redis")
    )
    if command == "database-up":
        expected.append(
            compose_prefix
            + ["up", "-d", "--wait", "--wait-timeout", "180", "postgres", "redis", "redis-jobs"]
        )
    elif command == "app-up":
        expected.append(
            compose_prefix
            + ["up", "-d", "--no-deps", "--wait", "--wait-timeout", "600", "api", "frontend"]
        )
    assert [call["args"] for call in calls] == expected

    for call in calls:
        for value in ("test-only-admin", "p@ss:/%word", "synthetic-session-key-0123456789", "synthetic-encryption-key-0123456789"):  # gitleaks:allow: synthetic fixture
            assert value not in " ".join(call["args"])
        assert "OP_SERVICE_ACCOUNT_TOKEN" not in call["env"]

    compose_environment = calls[0]["env"]
    assert compose_environment["DATABASE_URL"] == (
        "postgresql://quantdinger:p%40ss%3A%2F%25word@postgres:5432/quantdinger"
    )
    assert compose_environment["REDIS_PASSWORD"] == ""
    assert compose_environment["CELERY_REDIS_PASSWORD"] == ""
    assert compose_environment["CELERY_BROKER_URL"] == ""
    assert compose_environment["CELERY_RESULT_BACKEND"] == ""
    output = capsys.readouterr()
    for value in ("test-only-admin", "p@ss:/%word", "synthetic-session-key-0123456789", "synthetic-encryption-key-0123456789"):  # gitleaks:allow: synthetic fixture
        assert value not in output.out + output.err
