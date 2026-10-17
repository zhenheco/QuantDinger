# VPS Research Deployment Specification

Status: implementation artifacts are present in this worktree; image builds,
backup restore, remote host changes, Access/Tunnel cutover, and live readback have
not been performed.

## Goal and boundary

Provide an isolated five-service deployment on the existing self-owned VPS for
human login, SPY/BTC market research, personal script authoring, compilation,
and synchronous Backtest Center runs. This is a research and backtest surface,
not a paper-trading runtime or a live-trading deployment.

The research surface must not reach order placement, strategy start/stop/deploy,
script publication, Agent Gateway or agent jobs, exchange/broker lifecycle, or
other unreviewed APIs. Existing general application routes and local-paper
contracts remain unchanged. A research-only WSGI entrypoint installs the route
guard after Flask route registration and before serving requests.

## HTTP contract

The guard allows these current Flask endpoint/method pairs only:

- Auth: `auth.get_security_config GET`, `auth.login POST`, `auth.logout POST`,
  `auth.get_user_info GET`.
- Health: `health.api_health_check GET`.
- Market: `kline.get_kline GET`; `market.get_public_config GET`,
  `market.get_market_types GET`, `market.get_menu_footer_config GET`,
  `market.search_symbols GET`, `market.get_hot_symbols GET`,
  `market.get_watchlist GET`, `market.add_watchlist POST`,
  `market.remove_watchlist POST`, `market.get_watchlist_prices GET`,
  `market.get_price GET`.
- Bootstrap/settings reads: `settings.get_public_config GET`,
  `settings.get_brand_config GET`, `settings.get_market_catalog GET`.
- Policy and strategy editor support: `policy.get_broker_market_policy GET`,
  `strategy.verify_strategy POST`, `strategy.get_strategy_workspace GET`,
  `strategy.get_unread_notification_count GET`, and
  `strategy.get_strategy_notifications GET`.
- Script source: `strategy.list_script_templates GET`,
  `strategy.list_script_sources GET`,
  `strategy.get_script_source_detail GET`,
  `strategy.create_script_source POST`,
  `strategy.update_script_source POST|PUT`,
  `strategy.compile_script_source_v2 POST`,
  `strategy.delete_script_source DELETE|POST`,
  `strategy.list_script_source_versions GET`,
  `strategy.get_script_source_version GET`,
  `strategy.restore_script_source_version POST`.
- Human backtests: `backtest_center.run_strategy_backtest POST`,
  `backtest_center.list_strategy_backtests GET`,
  `backtest_center.get_strategy_backtest GET`.

The source decorators and blueprint names are checked by a focused test. At
startup, the guard also verifies every required pair exists in the registered
Flask URL map. It checks the resolved Flask endpoint and method, not a raw path
prefix. Unknown routes and methods receive JSON HTTP 403 before a view runs.
This blocks the actual `quick_trade.place_order`, `strategy.start_strategy`,
`strategy.publish_script_source`, factor-research, and `agent_v1` route families.
Normal Flask authentication remains active on protected routes. Cloudflare
Access remains the external authentication boundary; the application guard
does not bypass it.

`verify_strategy` compiles the submitted draft and derives its contract without
starting a strategy or calling a model. `get_strategy_workspace` is a GET route
that may create or update only the restored copy's research thread metadata.
Workspace turn/generation, workspace delete, notification writes, strategy
lifecycle, and broker/exchange routes remain denied. Successful login keeps the
application's security log and browser notification path; SMTP is explicitly
disabled in this copy. The API login has no legal-consent field, and this
deployment does not infer consent.

The backtest contract is synchronous: parameters are submitted to
`POST /api/backtest/run`; saved runs and reports are read through
`GET /api/backtest/history` and `GET /api/backtest/get`. It does not use the
Agent Gateway's asynchronous job endpoints.

## Runtime topology and budgets

Exactly five Compose services are defined: `postgres`, `redis`, `redis-jobs`,
`api`, and `frontend`. Compose has no build step, image pull step, migration or
initializer role, event runtime, worker, scheduler, Celery worker, or beat
service. The app uses `QD_PROCESS_ROLE=api`, `SKIP_STARTUP_HOOKS=true`,
`SKIP_AUTO_MIGRATE=true`, and `CELERY_TASKS_ENABLED=false`.

The only published port is frontend `127.0.0.1:18888:80`. API, PostgreSQL, and
Redis have no host ports. The services use a new network and three fresh named
volumes: `quantdinger-vps-research-postgres`,
`quantdinger-vps-research-redis-jobs`, and
`quantdinger-vps-research-backend-data`. No existing local-paper volume or
source tree is mounted. The per-service limits sum to 1.95 CPU and 2.875 GiB
memory; each container's memory-swap limit equals its memory limit and each
container has a bounded PID limit.

Application startup still calls database initialization, admin reconciliation,
and the built-in sample upgrade path. `SKIP_AUTO_MIGRATE` prevents the automatic
`init.sql` migration path, and `SKIP_STARTUP_HOOKS` disables startup hook
registration. These remaining writes are confined to the restored cloud copy;
the cold local-paper services and backups remain untouched.

## Images and credentials

The backend Dockerfile starts from backend digest
`sha256:3730a3e9fcd17a21a77bc637b9edf561756cac6a73e38f76e42f789bdebd3226`,
reinstalls production dependencies from the current
`backend_api_python/requirements.lock`, removes the base image's app and
migration trees, then copies the current `app/`, `migrations/`,
`gunicorn_config.py`, research guard, and WSGI entrypoint from this worktree.
Copied backend files retain UID/GID `10001:10001`; the base image is not treated
as whole-source-equivalent to this repository. The lock raises Werkzeug's
minimum to 3.1.9 and pins multidict 6.9.1 for the two verified advisories; the
host runs the canonical final dependency scan. The
frontend Dockerfile starts from
`sha256:54ae340bed13cdabc9b8d5f915a123d20e0c0067294714484d6ab80364eedad5` and
copies only an externally supplied production `frontend-dist/`. It does not
build or publish frontend source.

Both Dockerfiles use conventional `COPY` paths from a public-only
repository-root build context. Stage only
`backend_api_python/{app,migrations,gunicorn_config.py,requirements.lock}`,
`deployment/vps_research/{guard.py,wsgi.py,Dockerfile.backend,Dockerfile.frontend}`,
and the supplied `frontend-dist/`. Do not include `.git`, `.env`, backups,
application data, or credentials in that context. No BuildKit named context is
required.

The pinned base image references are PostgreSQL
`postgres@sha256:1b13c640ae11f2f165d1e89667e5862b0017baf4c80fec2fb7377d86319859ba`
and Redis
`redis@sha256:2d3814be5e9b06a30a0be54770b7e12052e7e79ec85271aefd34875c1f393b23`.
Before any app start, the launcher requires an owner-only JSON manifest with
exactly four full local image IDs. It checks each Docker image ID and requires
`linux/amd64`; Compose uses local tags derived from those IDs with
`pull_policy: never`.

The only runtime secret inputs are `ADMIN_PASSWORD`, `POSTGRES_PASSWORD`,
`SECRET_KEY`, and `CREDENTIAL_ENCRYPTION_KEY`. Manual operator sessions may keep
the supported 1Password-injected process environment. For reboot recovery,
`quantdinger-vps-research.service` uses `LoadCredentialEncrypted` for exactly
those four values; the launcher reads bounded, regular, non-symlink files from
`CREDENTIALS_DIRECTORY`. If both sources are present, all four environment
values must match the files; partial or differing values fail closed. The
systemd source takes precedence when equal. The unit template is not installed
or enabled by this worktree; credential encryption and host installation remain
host-side steps after review. No 1Password service-account token is installed
on the VPS.

The launcher never reads the original containers' `Config.Env`, an existing
`.env`, a root filesystem export, or a general vault. It validates all inputs
and the Compose config before any `up`, percent-encodes the PostgreSQL password
into `DATABASE_URL` in process memory, and does not put secret values in argv or
its output. Docker subprocesses have bounded timeouts; `up` waits for the
requested services to become healthy and timeout diagnostics are suppressed.
Redis and Celery password and URL values are deliberately empty. The launcher
accepts exactly `config`, `database-up`, or `app-up`; it has no arbitrary
Compose argument passthrough, build, pull, down, or volume deletion command.

The backend image and Compose service explicitly blank `SMTP_HOST`, `SMTP_USER`,
`SMTP_PASSWORD`, and `SMTP_FROM`. The Dockerfile removes `/app/.env`, resets the
base entrypoint, and sets `QUANTDINGER_ENV_FILE` to a path verified absent;
Compose passes the same absent path and has no `env_file`. Private or loopback
login IPs skip the existing GeoIP lookup unless a public forwarded IP is
present. The restored owner database and existing login-consent behavior are
outside this change.

## Restore and cutover gates

The only in-scope backup inputs are private local copies of
`backup/private/db/postgres.dump`, `backup/private/db/postgres-globals.sql`,
`backup/private/volumes/backend-data.tar.gz`, and their recorded hashes. Do not
transfer `full16Config.Env`, root filesystems, `10.env`, or ARM PostgreSQL
`PGDATA`. Keep all original backups cold and unchanged until the new origin has
passed verification.

A fresh PostgreSQL restore is not proven. The previous logical restore relied
on roles from a physical clone; replaying globals into a fresh PostgreSQL 18
cluster has not been tested. Before the host restore, verify the original role
names, object owners, and non-revealing equivalence of the PostgreSQL,
application-session, and credential-encryption secrets. Run a complete restore
and ownership check against a disposable fresh PostgreSQL 18 instance first.
Resolve role collisions deliberately and require a clean restore exit; do not
ignore errors, remap owners, change encryption keys, or claim success from a
dump listing. No restore command is approved by this specification.

`SECRET_KEY` must retain the original session-signing value and
`CREDENTIAL_ENCRYPTION_KEY` must retain the value needed to read any restored
encrypted credential records. Confirm both through the approved secret
references without printing either value. The four known references do not
include a JEV key; JEV is not configured or claimed enabled. The Cloudflare
Tunnel token is a separate fifth reference,
`op://Dev/Auto Stock QuantDinger Tunnel/token`; no 1Password service-account
token belongs on the VPS.

Keep the existing Cloudflare Access application, its two-email policy, required
origin JWT, route, and 404 fallback. The existing Mac connector remains online
while the old origin containers are stopped. Cut over only after the new origin
and connector are healthy, then boot out the old LaunchAgent so an old replica
cannot continue serving traffic. Do not include personal email addresses or
host IPs in repository files.

## Acceptance evidence

The focused test file covers Flask route guard behavior, offline Compose
topology/resource limits, Dockerfile and systemd artifact contracts, and
launcher credential/timeout boundaries. Passing those checks proves the local
artifact contracts only. It does not prove image builds, role restore, data
fidelity, remote deployment, Cloudflare behavior, connector health, or
production requests. Those remain host-side gates after independent review.
