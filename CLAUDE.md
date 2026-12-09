# QuantDinger Claude Code Instructions

@AGENTS.md

## 使用者偏好（自 magpie 記憶搬入，2026-12-09）

### 規則

- QuantDinger-auto-stock-eval VPS 上的 CREDENTIAL_ENCRYPTION_KEY 只存在該主機；主機遺失或更換後已加密的憑證無法解密。在儲存任何交易所憑證之前，必須先把該 key 存進 1Password（截至 2026-11-01 qd_exchange_credentials 為 0 列）。（why：從 Hindsight 知識頁 QuantDinger VPS research backtest deployment 萃取（2026-11-13）；記錄於 2026-11-13）
- QuantDinger-auto-stock-eval 的部署版本推到私有 repo zhenheco/QuantDinger-private，不推公開 GitHub，因為公開 repo 會連部署腳本與規格文件一起曝光；該 repo 的 main 只做 fast-forward，不產生 merge commit。（why：從 Hindsight 知識頁 QuantDinger VPS research backtest deployment 與 Initiatives and enhancements 萃取（2026-11-13）；記錄於 2026-11-13）

### 做法

- QuantDinger-auto-stock-eval 的 VPS 部署步驟：每次部署建立新的 release 目錄，只複製有變動的檔案，重建 backend image，並保留舊 release、舊 image、舊 systemd unit 備份以便回滾；打包時要排除 macOS 產生的 ._ 檔（首次部署因其被打包而得重建重部署）。（why：從 Hindsight 知識頁 QuantDinger VPS research backtest deployment 萃取（2026-11-13）；記錄於 2026-11-13）
- QuantDinger-auto-stock-eval 在 VPS 上的備份：獨立的 quantdinger-backup.service 與 timer，每日 18:30 UTC（台北 02:30）備份到既有 R2 repo，內容含資料庫 dump、backend-data 與 redis-jobs volume、/opt/quantdinger-local-paper、加密憑證檔、兩個 systemd unit；刻意不放進主 manifest，因為主 manifest 會被 auto-scan 覆寫。每月 1 日 05:50 UTC 自動還原驗證（還原到臨時容器並回報 Sentry monitor quantdinger-restore-verify）；2026-10-31 驗證結果為 110 張表、38128 列，與線上一致。（why：從 Hindsight 知識頁 QuantDinger VPS research backtest deployment 萃取（2026-11-13）；記錄於 2026-11-13）

### 事實

- QuantDinger-auto-stock-eval 已部署在 VPS，網址 https://quant.zhenheai.com（自 2026-10-18 上線），僅供自用研究與同步回測，實單下單維持關閉；前面有 Cloudflare Access，只有允許的帳號能登入。（why：從 Hindsight 知識頁 QuantDinger VPS research backtest deployment 萃取（2026-11-13）；記錄於 2026-11-13）
