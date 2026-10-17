# 自有 VPS 研究與回測部署手冊

本手冊描述隔離的研究用途部署。工作樹目前包含 Compose、映像建置檔、路由守門器、啟動器與 systemd template；變更仍待 host 的獨立 review。本手冊沒有執行遠端 SSH、映像建置、資料還原、服務啟動、Cloudflare 變更或正式流量切換。

## 用途與限制

使用者可以登入、查詢 SPY/BTC 市場資料、管理自己的腳本原始碼、編譯腳本，並在 Backtest Center 執行同步回測。回測參數透過 `POST /api/backtest/run` 傳入；結果透過 `/api/backtest/history` 與 `/api/backtest/get` 讀取。這條流程不使用 Agent Gateway 的非同步工作佇列。

研究版不提供下單、策略啟停或部署、腳本發布、Agent API/jobs、交易所或券商連線管理。`quick_trade` 可直接送出真實委託，沒有全域 live 開關可以保護，因此 API 必須經由研究版 WSGI 的 Flask endpoint/method allowlist 才能對外提供。一般應用程式的路由和本機 paper 部署保持原樣。原本冷停的 ARM 容器與其備份不在本次部署範圍內。

## 五個服務與資源上限

`docker-compose.vps-research.yml` 只定義 `postgres`、`redis`、`redis-jobs`、`api`、`frontend`。Compose 不會 build、pull、migration、初始化資料庫、啟動 worker、beat、scheduler、Kafka 或交易服務。

| 服務 | CPU 上限 | 記憶體 / swap 上限 | PID 上限 | 對外連接埠 |
| --- | ---: | ---: | ---: | --- |
| postgres | 0.50 | 1,024 MiB / 1,024 MiB | 128 | 無 |
| redis | 0.10 | 128 MiB / 128 MiB | 32 | 無 |
| redis-jobs | 0.10 | 256 MiB / 256 MiB | 32 | 無 |
| api | 1.00 | 1,280 MiB / 1,280 MiB | 128 | 無 |
| frontend | 0.25 | 256 MiB / 256 MiB | 32 | `127.0.0.1:18888` |
| **總計** | **1.95** | **2,944 MiB = 2.875 GiB** | 各容器設限 | 僅 frontend 綁 loopback |

API 不發布宿主機連接埠；只有 frontend 的 `127.0.0.1:18888:80` 可供宿主機上的 Cloudflare connector 連線。PostgreSQL 與 Redis 僅在專用 Docker 網路內。資料寫入全新的 `quantdinger-vps-research-postgres`、`quantdinger-vps-research-redis-jobs`、`quantdinger-vps-research-backend-data` volumes；沒有引用任何舊 local-paper volume 或 source mount。

API 明確使用 `QD_PROCESS_ROLE=api`、`SKIP_STARTUP_HOOKS=true`、`SKIP_AUTO_MIGRATE=true`、`CELERY_TASKS_ENABLED=false`。目前 app factory 仍會呼叫資料庫初始化檢查、管理員 reconcile 與內建 sample upgrade；這些動作只能作用在新的 VPS 資料副本。`SKIP_AUTO_MIGRATE` 會跳過自動 `init.sql` 遷移路徑，並不代表所有啟動程式碼都唯讀。Redis 與 Celery 的密碼及 broker/result URL 保持空值，不會啟動 Celery worker。

## 路由守門器

守門器安裝在研究版 Docker image 專用的 `deployment.vps_research.wsgi` 入口，在 app factory 註冊 Flask routes 後、處理 HTTP request 前啟用。啟動時會檢查所有必要 endpoint/method 是否存在；少一個就讓 API 啟動失敗，不會擴大預設權限。request 依 Flask 已解析的 `request.url_rule.endpoint` 與 HTTP method 判斷；未知 route、方法不符或未列入 allowlist 的 endpoint 一律回傳 JSON HTTP 403，並在 view 執行前攔截。沒有使用原始 path 前綴比對。

允許的 endpoint 與方法清單：

- 登入與健康：`auth.get_security_config GET`、`auth.login POST`、`auth.logout POST`、`auth.get_user_info GET`、`health.api_health_check GET`。
- 市場資料與研究 watchlist：`kline.get_kline GET`；`market.get_public_config GET`、`market.get_market_types GET`、`market.get_menu_footer_config GET`、`market.search_symbols GET`、`market.get_hot_symbols GET`、`market.get_watchlist GET`、`market.add_watchlist POST`、`market.remove_watchlist POST`、`market.get_watchlist_prices GET`、`market.get_price GET`。
- 前端啟動設定：`settings.get_public_config GET`、`settings.get_brand_config GET`、`settings.get_market_catalog GET`。
- 編輯器支援：`policy.get_broker_market_policy GET`、`strategy.verify_strategy POST`、`strategy.get_strategy_workspace GET`、`strategy.get_unread_notification_count GET`、`strategy.get_strategy_notifications GET`。
- 自有腳本：`strategy.list_script_templates GET`、`strategy.list_script_sources GET`、`strategy.get_script_source_detail GET`、`strategy.create_script_source POST`、`strategy.update_script_source POST|PUT`、`strategy.compile_script_source_v2 POST`、`strategy.delete_script_source DELETE|POST`、`strategy.list_script_source_versions GET`、`strategy.get_script_source_version GET`、`strategy.restore_script_source_version POST`。
- 同步回測：`backtest_center.run_strategy_backtest POST`、`backtest_center.list_strategy_backtests GET`、`backtest_center.get_strategy_backtest GET`。

策略驗證只編譯草稿並推導合約，不會啟動策略或呼叫模型。AI workspace 的 GET 只會在還原後的研究副本讀寫 thread metadata；workspace turn/generation、workspace DELETE、通知寫入、策略啟停、腳本發布、factor research、Agent Gateway、quick trade、券商與交易所連線/委託等 routes 均未列入。Flask 原有登入驗證仍會在受保護的 endpoint 執行。Cloudflare Access 應維持原本的同一 Access app、兩個 email policy、必要的 origin JWT、route 與 404 fallback；API guard 不會略過 Access。API 登入沒有 legal-consent 欄位，本部署不推定使用者已同意。

## 映像來源與建置

後端基底是 `ghcr.io/openbyteinc/quantdinger-backend@sha256:3730a3e9fcd17a21a77bc637b9edf561756cac6a73e38f76e42f789bdebd3226`。建置時以目前 `backend_api_python/requirements.lock` 重裝 production dependencies，移除 base image 的 app、migrations、WSGI runtime config，再複製目前 worktree 的 `app/`、`migrations/`、`gunicorn_config.py`、研究 guard 與 WSGI entrypoint；複製檔案保留 UID/GID `10001:10001`。base image 本身不等同目前整份 source。前端基底是 `ghcr.io/openbyteinc/quantdinger-frontend@sha256:54ae340bed13cdabc9b8d5f915a123d20e0c0067294714484d6ab80364eedad5`，Dockerfile 複製外部提供的 production `frontend-dist/`，不在本機建置或發布前端 source。requirements 將 Werkzeug 下限提高至 3.1.9，並將 multidict 鎖定為 6.9.1；最終 canonical pip-audit 由 host 在完整候選上執行。

PostgreSQL 基底固定為 `postgres@sha256:1b13c640ae11f2f165d1e89667e5862b0017baf4c80fec2fb7377d86319859ba`；Redis 固定為 `redis@sha256:2d3814be5e9b06a30a0be54770b7e12052e7e79ec85271aefd34875c1f393b23`。主機端應由 owner 提供最終前端 dist 與四個本機 image ID，並確認映像均為 `linux/amd64`。兩個 Dockerfile 使用相同的 public-only repository-root build context，僅包含以下路徑：

```text
backend_api_python/app/
backend_api_python/migrations/
backend_api_python/gunicorn_config.py
backend_api_python/requirements.lock
deployment/vps_research/Dockerfile.backend
deployment/vps_research/Dockerfile.frontend
deployment/vps_research/guard.py
deployment/vps_research/wsgi.py
frontend-dist/
```

不要把 `.git`、`.env`、備份、application data 或 credentials 放進 build context。以下命令在該 staging context 根目錄執行；`QD_RESEARCH_PUBLIC_BUILD_CONTEXT` 必須指向只含上述公開路徑的目錄：

```bash
cd "$QD_RESEARCH_PUBLIC_BUILD_CONTEXT"
docker buildx build --load \
  --file deployment/vps_research/Dockerfile.backend \
  --tag qd-vps-research-backend:candidate \
  .
docker buildx build --load \
  --file deployment/vps_research/Dockerfile.frontend \
  --tag qd-vps-research-frontend:candidate \
  .
```

以上命令只建置候選映像；不代表 dist 已提供、映像已建置或遠端已部署。正式使用前必須記錄每個本機 image ID 與 `linux/amd64`，按 image ID 建立 launcher 要求的本機 tag。建立 owner-only `0600` JSON manifest，內容只有 schema version 與 backend、frontend、postgres、redis 四個完整 `sha256:<64 個小寫十六進位字元>` ID：

```json
{
  "schema_version": 1,
  "images": {
    "backend": "sha256:<backend-image-id>",
    "frontend": "sha256:<frontend-image-id>",
    "postgres": "sha256:<postgres-image-id>",
    "redis": "sha256:<redis-image-id>"
  }
}
```

Manifest 不含 secret。啟動器會檢查檔案 owner/mode、四個 ID、Compose 設定以及每個本機 image 的實際 ID/OS/架構；任一項不符便在 `up` 前停止。Compose 設定 `pull_policy: never`，啟動器沒有 build、pull 或任意 Compose args。

## 憑證與啟動器

啟動器只接受四個 secret inputs：`ADMIN_PASSWORD`、`POSTGRES_PASSWORD`、`SECRET_KEY`、`CREDENTIAL_ENCRYPTION_KEY`。手動 operator session 保留既有 1Password process-environment 注入方式。重開機使用 `deployment/vps_research/quantdinger-vps-research.service` 的四個 `LoadCredentialEncrypted`，systemd 在執行時將 credential 放進 `CREDENTIALS_DIRECTORY`；啟動器只讀取精確四個 bounded、regular、非 symlink 檔案。若環境變數與檔案同時存在，必須四項完整且完全相同；部分或不同值會拒絕，兩者相同時以 systemd 檔案為準。不要把 1Password 或 service-account token 裝到 VPS。unit template 尚未安裝或啟用，credential 加密及實際安裝由 host 在 review 後處理。

不要把 secret 放在 shell command argument、repository、Compose 檔、一般 `.env` 或輸出中。`QD_RESEARCH_IMAGE_MANIFEST` 指向上述 owner-only manifest；`QD_RESEARCH_PUBLIC_ORIGIN` 設為 HTTPS 公開 origin。不要讀取舊容器 `Config.Env`、舊 `.env`、rootfs 或 full16 設定匯出。啟動器使用 `--env-file /dev/null`，Compose 不含 `env_file`。Dockerfile 移除 `/app/.env`、重設 inherited entrypoint，並指定一個建置時驗證不存在的 `QUANTDINGER_ENV_FILE`；Compose 使用同一個不存在路徑。研究版在 image 與 Compose 明確將 `SMTP_HOST`、`SMTP_USER`、`SMTP_PASSWORD`、`SMTP_FROM` 設為空字串，因此 base image 或 dotenv 不會啟用 SMTP。既有登入服務仍可寫入還原副本的安全登入紀錄與 browser notification；private/loopback IP 沒有 public forwarded IP 時會略過 GeoIP lookup。登入 API 沒有 legal-consent 欄位，本變更不新增或推定 consent。

啟動器在程序記憶體內將資料庫密碼 URL encode 到 `DATABASE_URL`，不把密碼放在 argv 或自己的 log。Docker 子程序都有 bounded timeout；`up` 使用 Compose health wait，逾時只顯示安全錯誤，不輸出子程序 stdout/stderr。`ADMIN_USER=avy`、資料庫 user/name=`quantdinger` 依既有 local-paper contract 使用；它們不是新猜測的帳號。啟動前仍要核對原始角色與四項 secret references 的值對應，但不可顯示 secret。

可用命令只有：

```bash
python3 scripts/vps_research_compose.py config
python3 scripts/vps_research_compose.py database-up
python3 scripts/vps_research_compose.py app-up
```

在受控 operator session 中，先以 `config` 做純設定與本機 image 預檢。待新 PostgreSQL/Redis 容器健康、資料還原和資料檢查 gate 全部完成後，才執行 `app-up`。`database-up` 只啟動三個資料服務並等待健康；`app-up` 只啟動 API/frontend、使用 `--no-deps` 並等待健康，不會連帶啟動其他角色。systemd template 只在 restore gate 完成且四個 encrypted credentials、image manifest、research origin 已準備好後，由 host 安裝/啟用；它會先執行 `database-up` 再執行 `app-up`。不要改用原始 Compose `up --build`，也不要用任何刪除 volume 的命令。

## 尚未完成的資料還原 gate

唯一允許準備的備份輸入是 owner 私有備份的 `backup/private/db/postgres.dump`、`backup/private/db/postgres-globals.sql`、`backup/private/volumes/backend-data.tar.gz` 與對應 hashes。不要傳送 `full16Config.Env`、rootfs、`10.env`、ARM PostgreSQL `PGDATA` 或完整 container export。先在不改動來源的情況下核對檔案 hashes，原始 cold backup 全程保留。

全新 PostgreSQL 18 volume 上的 globals/roles 還原尚未驗證：過往 logical restore 借用了 physical clone 中的 roles；尚未證明 globals 檔可直接套到新 cluster。主機執行前必須在 disposable fresh PG18 上，驗證角色名稱、物件 owner、dump restore 完整性及 secret 等價性；確認角色衝突解法不改變原 owner/password 行為，且完整還原以成功狀態結束。不得忽略錯誤、改 owner、換 `SECRET_KEY` 或 `CREDENTIAL_ENCRYPTION_KEY`，也不得將 dump 清單當作已還原證據。此工作樹沒有核准或執行 restore 指令；未通過 disposable restore 前，不要在正式 VPS volume 還原或切流量。

`CREDENTIAL_ENCRYPTION_KEY` 必須與既有加密資料相容，`SECRET_KEY` 必須保留原 session signing 值，PostgreSQL 角色密碼必須與 launcher 注入的 `POSTGRES_PASSWORD` 相符。只能用不回顯值的方式核對四項既有 references。已知四項 references 不含 JEV key，因此不宣稱 JEV 已啟用。Cloudflare Tunnel token 是第五個獨立 reference：`op://Dev/Auto Stock QuantDinger Tunnel/token`；不要把 1Password service-account token 放到 VPS。

API 啟動會對新資料副本執行管理員 reconcile 與內建 sample upgrade；因此先完整檢查 restore 副本，再允許 app 啟動。保留所有原始冷備份，直到新 origin、登入、資料、回測與外部路由都完成驗證。

## 切換與讀回順序

1. 在主機上確認原冷停 ARM 容器和備份仍存在，核對限定的三份備份與 hashes，並取得四項 secret references。這份工作樹沒有讀取或複製這些資料。
2. 提供最終 frontend dist，建置並審核四個 `linux/amd64` 本機 image ID，產生 owner-only manifest。先執行 `config`，確認五個 Compose services、loopback port、資源和 fresh volume。
3. 執行 `database-up`，逐一核對新 DB/Redis 健康。先完成上述 disposable PG18 restore/roles gate，再將資料 restore 到新的 PG volume，將必要的 backend data 還原到新的 backend-data volume；檢查 row counts、owners、關鍵資料與 backtest snapshots，不要略過 restore error。
4. 只有 restore gate 通過後才執行 `app-up`。以 Docker health 狀態確認 API 與 frontend；API health endpoint 是內部 `GET /api/health`。登入、讀取 SPY/BTC 歷史資料、建立/編譯腳本、執行並讀回同步 backtest，各自留存無 secret 的結果證據。
5. 維持既有 Cloudflare Access app 與原 connector。從受控瀏覽器確認 Access email policy、必要 origin JWT、公開 route 與 404 fallback；先確認新 origin 與 connector 均健康，再切 origin，然後 bootout 舊 LaunchAgent，避免舊來源殘留服務副本。Repository 不寫入個人 email 或主機 IP。
6. 完成正式 readback 後才可評估備份保留政策；本 runbook 不授權刪除任何舊備份或原本冷停容器。

目前狀態（2026-10-17）：使用 Python 3.12.13、pytest 9.1.1 與 `--noconftest` 執行 `test_vps_research.py`，17 項 focused tests 通過；本機 temporary venv 缺 `flask_cors`，因此預設 pytest conftest collection 未完成。requirements lock guard 通過 36 項 direct requirements；`uv pip check` 只檢查該 venv 已安裝的 13 個套件且通過。Ruff 未安裝於本機，離線工具快取也沒有套件。這些不是完整 regression 或 canonical pip-audit 證據。production images、Docker build、systemd unit validation/installation、credential encryption、VPS restore、Docker daemon `up`、Cloudflare/Tunnel、browser login/backtest 和切流量都未執行。請勿把本機 focused/config 綠燈當成部署或客戶結果。
