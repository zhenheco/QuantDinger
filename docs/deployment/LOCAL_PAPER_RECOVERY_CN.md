# QuantDinger 本地 paper runtime 復原操作指南

本指南說明如何用獨立的 `docker-compose.local-paper.yml` 檢查及復原本機服務。這份 13 服務基礎 Compose 不繼承升級用的主設定，並保留原有映像 digest、外部 volume 和 network。一般復原會再套用 `docker-compose.local-paper.active.yml`，只選取已記錄的本機 frontend image ID；服務只綁定 `127.0.0.1`。

本機離線 `config --quiet` 只驗證 Compose 設定，沒有啟動或停止服務、建立 volume/network、修改資料庫或 Kafka、呼叫外部模型/券商，或變更 Cloudflare。下列 wrapper 命令供後續操作人員使用；文件與測試中的 config-only 驗證不代表 runtime startup 或 rollback 已驗證。

## 復原邊界

- 專案名稱固定為 `quantdinger-local-paper`；五個 host port 綁在 loopback：backend `15000`、frontend `18888`、Kafka `12992`、PostgreSQL `15432`、cache Redis `16379`。
- 所有八個 volume 都是 `external: true`，只會掛載既有名稱：`quantdinger-local-paper-backend-data`、`quantdinger-local-paper-backend-logs`、`quantdinger-local-paper-kafka-data`、`quantdinger-local-paper-postgres-data`、`quantdinger-local-paper-celery-redis-data`、`816cd71ce9089086f6142ed161c51ac9f67ff37e28da7d6c289c9a6cd10b1d51`、`f5a689de3366b29737a27b95d3f5e375d8118ac108b4cf404f66f8e26b9790a5`、`e4594c2a1d7461241d14761bc2c34518bffddc9c85bb5f1f806a3f72f15a54a6`。
- 外部 network 固定為 `quantdinger-local-paper_quantdinger-network`。缺少 volume 或 network 時 Compose 應失敗；不要建立空白替代品、清除、搬移或 prune 任何資料。
- 基礎 Compose 的映像固定在觀察到的 digest，並設 `pull_policy: never`；一般復原的 frontend 由 active overlay 改用本機 image ID。該本機 image 以保留的原始 frontend digest 為基礎，只複製更新後 production build 的 `dist` 目錄。本檔沒有 build、source mount、`env-sync`、`migration`、`kafka-init`、mobile 或其他新服務。backend roles 設定 `SKIP_AUTO_MIGRATE=true`。
- Kafka 與 PostgreSQL 的三個不透明 volume 必須保留原內容。這份設定不會建立 Kafka topic 或執行 schema migration；它假設既有資料與 topic 已可供目前映像使用。

服務啟動依賴是從目前維護中的 Compose 拓撲推得：backend 等 PostgreSQL、Redis 和 redis-jobs 健康；工作進程等各自的 PostgreSQL、Redis、redis-jobs 或 Kafka 健康；frontend 等 backend 啟動。這是設定推論，尚未用容器啟動驗證。特別是 Kafka topic、持久資料相容性、健康檢查與回退程序仍待後續直接驗證。

## 離線檢查 Compose

Docker Compose v2 的 `config --quiet` 只解析設定，不啟動容器、不檢查 daemon，也不列印解析後的 environment。可用一次性的合成值檢查必填欄位：

```bash
env \
  ADMIN_PASSWORD=TEST_ONLY_ADMIN_PASSWORD \
  POSTGRES_PASSWORD=TEST_ONLY_DATABASE_PASSWORD \
  SECRET_KEY=TEST_ONLY_SECRET_KEY \
  CREDENTIAL_ENCRYPTION_KEY=TEST_ONLY_CREDENTIAL_KEY \
  DATABASE_URL=postgresql://quantdinger:TEST_ONLY_DATABASE_PASSWORD@postgres:5432/quantdinger \
  docker compose --env-file=/dev/null -f docker-compose.local-paper.yml config --quiet
```

這些 `TEST_ONLY` 值只供設定解析，不可用來啟動服務。`--env-file=/dev/null` 會避免 Compose 讀取工作目錄中任何既有 `.env`。缺少 `ADMIN_PASSWORD`、`POSTGRES_PASSWORD`、`SECRET_KEY`、`CREDENTIAL_ENCRYPTION_KEY` 或衍生後的 `DATABASE_URL` 時，解析必須明確失敗。不要執行 `docker compose config` 的一般輸出模式，因為它會顯示解析後的設定。

## 1Password references 與執行時 DATABASE_URL

[`local-paper.env.op.example`](../../local-paper.env.op.example) 只包含四個既有 `op://` reference。不要把解析後的 secret 寫入 `.env`、shell history、報告或檔案；Compose 的 service `environment` 是明確列出的欄位，不會繼承 `OP_SERVICE_ACCOUNT_TOKEN`。

`DATABASE_URL` 不在 template 中。執行時從 `POSTGRES_PASSWORD` 以 Python URL-encode 後放入 shell process environment；使用者名稱、主機、port 和 database 分別沿用 `quantdinger`、`postgres`、`5432`、`quantdinger`。`LOCAL_PAPER_FRONTEND_IMAGE_FILE` 指向外部本機狀態檔；該檔只存一行 `sha256:<64 個小寫十六進位字元>`，不存憑證。先從已驗證的本機 frontend image 取得 Docker 回報的 image ID，再將該 ID 記錄到此檔；不要填入 tag、短 ID 或猜測值：

```bash
export LOCAL_PAPER_FRONTEND_IMAGE_FILE="$HOME/.local/state/quantdinger-local-paper/frontend-image-id"
mkdir -p "$(dirname "$LOCAL_PAPER_FRONTEND_IMAGE_FILE")"
docker image inspect --format '{{.Id}}' "$VERIFIED_FRONTEND_BUILD_IMAGE" > "$LOCAL_PAPER_FRONTEND_IMAGE_FILE"
```

`VERIFIED_FRONTEND_BUILD_IMAGE` 應指向由保留原始 digest 為基礎、只複製更新後 production build 的 `dist` 目錄的本機 image。wrapper 每次都要求該狀態檔，並以檔案內容覆蓋繼承的 `LOCAL_PAPER_FRONTEND_IMAGE`。檔案缺漏或內容不是單一完整 image ID 時會停止，不會退回原始 frontend image。

以下命令把解析後 URL 留在 shell process environment；Compose 僅讀取 `/dev/null` 作為 env file，並以 `config --quiet` 驗證基礎 Compose 加上 active frontend overlay：

```bash
op run --env-file=local-paper.env.op.example -- sh -ceu '
  export DATABASE_URL="$(python3 -c '\''import os, urllib.parse; print("postgresql://quantdinger:" + urllib.parse.quote(os.environ["POSTGRES_PASSWORD"], safe="") + "@postgres:5432/quantdinger")'\'')"
  export LOCAL_PAPER_FRONTEND_IMAGE_FILE="${LOCAL_PAPER_FRONTEND_IMAGE_FILE:?Set the frontend image ID state file path first}"
  exec python3 scripts/local_paper_compose.py config
'
```

`op run` 只把參照的憑證放在子程序環境；wrapper 不讀取 1Password、不輸出解析後的 Compose 或環境值。`config` 是離線解析檢查，不檢查 daemon 或啟動服務。實際 `up`、服務健康及 rollback 尚未驗證。

## 後續已授權啟動

一般復原啟動前，操作人員需確認八個外部 volume、外部 network 與所有基礎 digest 映像都已存在，且已記錄要使用的 frontend build image ID。wrapper 先執行 `config --quiet`，再以 `docker image inspect` 確認該 image ID 在本機存在且回傳 ID 相同；缺少 image 時會停止，不會 pull 或 build。確認資料和服務相容性後，沿用上方 `op run`/`DATABASE_URL` shell 區塊，將最後一行替換為：

```bash
exec python3 scripts/local_paper_compose.py runtime-up
```

只需更換 frontend 時，沿用同一個 `op run`/`DATABASE_URL` shell 區塊，最後執行 `python3 scripts/local_paper_compose.py frontend-up`；這會使用 `--no-deps`，不重啟其他服務。wrapper 只提供 `config`、`frontend-up`、`runtime-up` 三種動作，啟動時一律 `--pull never --no-build`，runtime-up 只啟動基礎檔中的 13 個服務，不含 helper。

## 明確回退至基礎檔的 frontend

只有要回退到原始 frontend digest 時，才略過 active overlay 並只更新 frontend。請沿用上方完整 `op run`/`DATABASE_URL` shell 區塊，不要單獨執行回退命令，並將該區塊的最後一行替換為：

```bash
exec docker compose --env-file=/dev/null -p quantdinger-local-paper -f docker-compose.local-paper.yml up -d --no-deps --pull never --no-build frontend
```

此命令不重啟全部 13 個服務，也不會 pull 或 build。實際 startup、服務健康與 rollback 尚未驗證；不要加 `down -v`、volume remove、prune、migration 或 Kafka 初始化。
