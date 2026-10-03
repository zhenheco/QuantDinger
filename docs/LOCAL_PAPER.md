# QuantDinger 本機 PAPER 環境

本環境以 OpenByteInc 官方 [QuantDinger 專案](https://github.com/OpenByteInc/QuantDinger) 的 GHCR 映像搭配精簡本機 overlay。Backend 固定使用 `5.5.1`，frontend 固定使用 `5.0.20`；應用程式與服務仍由上游 Compose 設定及官方映像提供。

## 啟動與管理

請使用 Docker Desktop 與 Docker Compose v2.24.4 以上版本。主機需先登入 1Password CLI，並由主機建立 `Dev / Auto Stock QuantDinger Local` 項目，包含 `config/local-paper.env.example` 列出的四個欄位。

```sh
python3 scripts/local-paper.py check
python3 scripts/local-paper.py up
python3 scripts/local-paper.py status
python3 scripts/local-paper.py stop
```

`check` 只檢查本機檔案與 1Password 參照，不啟動 Docker，也不讀取憑證。`up` 會在執行時讀取四個 1Password 參照，靜默驗證合併後的 Compose 設定，再啟動服務。`status` 和 `stop` 不讀取憑證；`stop` 會保留隔離資料 volume。

此環境使用獨立的 `quantdinger-local-paper` 專案名稱、各自專用的 container 名稱，以及以 `quantdinger-local-paper-` 為前綴的 volume。服務只綁定本機 loopback：

本機降低 API、Celery 與 Kafka 的並行及記憶體用量，以配合 Docker VM 的有限記憶體。

- Frontend：`http://127.0.0.1:18888`
- Backend：`http://127.0.0.1:15000`
- PostgreSQL：`127.0.0.1:15432`
- Redis：`127.0.0.1:16379`
- Kafka host listener：`127.0.0.1:12992`

Mobile 服務停用。`env-sync` 是沒有 workspace 掛載的 no-op。Compose 不會載入或掛載 repository 的 `.env`。Backend Python 程序透過明確的 Compose environment 設定取得所需憑證，dotenv 路徑固定為 `/proc/quantdinger-local-paper/no-dotenv`；該路徑不存在且位於 `/proc`，dotenv 無法在此寫入憑證。

## PAPER 操作順序

先執行回測並檢視交易與回撤，再建立或執行 PAPER 策略。SPY（S&P 500 市場代理）與 BTC、ETH 同等優先。只使用模擬餘額與模擬委託；不要加入券商或交易所金鑰、API 憑證，也不要啟用實盤交易。

## 憑證處理

範本只保存 1Password 參照。啟動器會在啟動 Docker 前拒絕缺少、過短、使用公開預設值、多行或其他不安全的值。憑證只透過啟動器程序環境傳入明確的 Compose 設定，不會放入命令列參數、輸出、已渲染的 Compose 檔案或 repository。若參照讀取失敗，請確認主機上的 1Password CLI 登入狀態，以及主機建立的 Dev 項目是否包含對應欄位。
