# QuantDinger 本地策略與歷史回測指南

本指南聚焦已驗證的 Strategy API V2 source → 驗證/儲存 → 歷史回測路徑，使用 Crypto 現貨與 `USStock:SPY` 作例子。回測是研究工具，不保證未來報酬，也不代表券商、交易所或即時行情已就緒。

## 開啟策略編輯器與回測中心

本機 Web app 位於 `http://127.0.0.1:18888`。登入後可由左側選單選 **Strategy** 或 **Backtest**；對應路由為：

- Strategy IDE：`http://127.0.0.1:18888/#/strategy-ide`
- Backtest：`http://127.0.0.1:18888/#/backtest-center`
- Live：`http://127.0.0.1:18888/#/strategy-center`
- Account：`http://127.0.0.1:18888/#/broker-accounts`

圖表 Indicator 與 Strategy API V2 是不同功能：indicator 可以畫圖和顯示訊號，但不能建立交易委託。要回測策略，請在 Strategy IDE 建立 Strategy API V2 source，再儲存並執行 Verify，確認 manifest 的市場、標的、頻率和參數符合預期。

## SPY 20 日均線策略例子

這個例子只在收盤價高於 20 日均線時持有多頭目標部位，否則退出。它不呼叫 AI，也不需要 AI 或券商 API key；歷史行情仍由目前 Backtest source 選項和本機 runtime 提供。

```python
"""SPY 20-Day Moving Average"""

# @param period int 20 Moving-average period range=5:100:5
# @param target_pct float 0.95 Target weight range=0.1:1.0:0.05

def initialize(context):
    g.symbol = "USStock:SPY"
    context.set_universe([g.symbol])
    context.subscribe(frequency="1d", fields=["open", "high", "low", "close", "volume"])
    context.set_warmup(120)
    context.set_benchmark(g.symbol)

def handle_data(context, data):
    period = int(context.params.get("period", 20))
    target_pct = float(context.params.get("target_pct", 0.95))
    bars = get_history(period + 1, "1d", "close", g.symbol)
    if len(bars) < period:
        return
    price = float(bars["close"].iloc[-1])
    average = float(bars["close"].tail(period).mean())
    position = get_position(g.symbol)
    target = target_pct if price > average else 0.0
    if target > 0 and position.amount <= 0:
        order_target_percent(g.symbol, target, reason="ma_long_entry", stop_loss_pct=0.05)
    elif target == 0 and position.amount > 0:
        order_target_percent(g.symbol, 0.0, reason="ma_long_exit")
```

`get_history` 的參數順序是 `get_history(count, frequency, field, symbol)`；單一標的回傳 DataFrame。`get_position` 回傳 Position object。策略在 source 內宣告 universe、`1d` 訂閱和暖機 bars；回測表單提供日期、初始資金、commission、slippage 和參數，不會替 source 改標的或頻率。

若要以同一個簡單指標研究 BTC，將標的換成 `Crypto:BTC/USDT@spot`，並在 Verify 後重新檢查 manifest 和歷史資料覆蓋。Backtest source 下拉目前可見 `SPY S&P500 MA20 範例`、`BTC MA20 範例`、`ETH MA20 範例`；這些範例使用 `1d`，市場資料選擇由 source 控制。不要因下拉項目可選就假設每個日期都有完整 bars。

## 執行與閱讀回測

1. 在 Backtest 選擇已 Verify 的策略 source 或上述範例，設定涵蓋暖機期和多種市場狀態的日期區間。
2. 設定初始資金、手續費、滑點與策略參數；這些是假設值，要依研究標的和交易成本自行設定。`0.0005` 可以作為示範數值，但不是通用費率。
3. 檢查資料起訖時間、bar 數、warmup、benchmark、最大回撤與未建模項目，再抽查 executions、trades、order ledger 和持倉變化。
4. Crypto Strategy API V2 歷史回測目前不計 funding payments。槓桿 swap 的回測結果不能直接當成扣除 funding 後的實盤結果。
5. Backtest Center 的 Recent backtest runs 可打開已保存的紀錄。已讀到的一筆 SPY MA20 歷史紀錄標示 Event-driven Strategy API V2、收盤 signal 對應下一根 bar open，並顯示 ledger reconciled 與 trades。這是既有歷史紀錄，不是本次重跑，也不能當成目前績效；比較新 run 前仍要核對日期、source、參數和成本。

使用技術指標撰寫的 Strategy API V2 歷史回測不需要 AI provider API key 或券商憑據。行情來源可能受本機 runtime 與所選 market-data source 影響；本指南沒有驗證外部資料商的費用或即時可用性。回測結果僅供研究，不構成投資建議，也不保證未來報酬。

## Signal、paper account 與 live account 的差別

Strategy API V2 source 目前接受 `signal` 與 `live` execution mode，沒有通用的 `paper` execution mode。`signal` 會產生通知並記錄到隔離的虛擬帳本；虛擬委託可產生內部虛擬成交。它不是券商 paper account 的成交，也不表示已連接或驗證某個市場/券商帳戶。Signal mode 的虛擬帳本目前使用每次成交 0.05% commission 與 0.05% slippage；這與回測表單中的成本假設分開。

Live 與 Account 頁面可由上述路由開啟，但從回測/訊號切換到 paper 或 live 的市場與帳戶流程，以及選中帳戶是否為 sandbox，尚未在本次工作驗證。不要把 `signal` 當成券商模擬盤，也不要只因回測成功就啟動 live。

Jev 目前是 pre-trade/event radar，不是歷史回測資料源；台灣市場 adapter 尚未確認，依目前證據視為不支援。不要把它描述成可回放的台灣歷史行情或已驗證的回測整合。
