# Gold AI Trader

Local Exness demo dashboard, Python trading worker, and outbound MT5 bridge. The current Windows dashboard receives live Exness demo candles through the signed native relay. The bot remains stopped until the operator starts it. The original Aurum Desk Expert Advisor has been stopped.

## Open the local dashboard

1. Open [http://127.0.0.1:3030](http://127.0.0.1:3030).
2. Open the private `.env.local` file at the root of this project in a text editor.
3. Copy only the value after `GOLD_OPERATOR_TOKEN=` into **Local operator token** and select **Sign in**. Keep the token on this device.

Market shows the latest closed candles and the candle currently forming on the Exness feed. The chart marks broker-confirmed entries and exits and shows open positions' entry, stop and target levels. The summary above the chart displays realized profit, realized loss and floating P&L separately. Technical signals use closed bars. Strategy and Risk expose the configured targets, costs and limits.

Local sign-in persists in the same browser for 30 days or until **Sign out**. **Close trade** appears next to each ready, managed demo position on the main chart and on the Positions page. Check the ticket in the confirmation dialog before submitting. The trade remains listed until MT5 reports the close.

The local Windows recovery watcher reopens Exness MT5 with the existing saved demo session when its process closes. Run `scripts/supervise-mt5.ps1` on the same Windows desktop after completing the MQL5 bridge setup. While reconnecting, the dashboard keeps the last broker snapshot and labels it with its time. To quietly pause automatic relaunch, create `data/mt5-recovery.paused` and remove it when ready. If Windows is off, a separate always-on broker host is required.

The native Windows relay can be attached with `scripts/connect-demo-relay.ps1` after compiling the MQL5 bridge. The Windows relay allows MT5 to send signed snapshots and receive signed demo commands through a private local folder. The backend still starts read-only unless restarted explicitly with `-EnableDemoExecution`. Reset emergency stop returns the bot to Stopped. Start bot is a separate action.

The intended strategy defaults are M15, $100 paper starting balance, 0.01 fixed lot, $10 estimated net target, no more than $5 modeled loss per trade, and one active position. At $100, a $5 loss is 5%. The risk screen accepts 0.5–1% as a conservative preset. The fixed lot is skipped if risk, margin or broker volume increments make it ineligible. Set fixed lot to zero in Strategy to opt into dynamic sizing. Live fills can differ from modeled amounts.

## Run on another Windows desktop

Install Python 3.12, Node 22+, and Exness MT5. In the project folder:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r backend/requirements-dev.txt MetaTrader5
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
pwsh -NoProfile -File scripts/start-local.ps1
```

Sign in to an Exness USD demo account in MT5. Keep MT5's **Algo Trading** off for the read-only probe. From a local PowerShell window, load the bridge key into that process from `.env.local` and run the probe:

```powershell
$goldLine = Get-Content .env.local | Where-Object { $_ -like 'GOLD_BRIDGE_KEY=*' }
$env:GOLD_BRIDGE_KEY = $goldLine.Substring('GOLD_BRIDGE_KEY='.Length)
.venv/Scripts/python.exe -m backend.app.windows_probe --terminal "C:/Program Files/MetaTrader 5 EXNESS/terminal64.exe" --watch
```

If the app says **MT5 offline**, confirm the demo login, enable the broker's gold symbol in Market Watch, and check that the probe is running on the same PC. If sign-in fails, check the local token and that port 8870 answers `/health`. The `data` folder contains local service output.

## Backtest input

Backtest accepts JSON with `start` and `end` as Unix seconds, a `timeframe`, and a `candles` object. Under each timeframe use sorted `{ "t": 1796300000, "o": 2700, "h": 2702, "l": 2698, "c": 2701 }` values from a source you are permitted to use. Supply at least 250 bars for the base timeframe and 200 for a higher timeframe. Optional fields include `initial`, `spread`, `commission`, `slippage` and `risk_pct`. The test enters on later candles, uses a chronological holdout, and reports trades, equity and drawdown. Its continuous position sizing and simple cost model differ from broker execution. Walk-forward testing and live paper fills remain pending.

## Project status

- [Development and test status](DEVELOPMENT_STATUS.md)
- [Free cloud feasibility](docs/FEASIBILITY.md)
- [Architecture, deployment and security](docs/DEPLOYMENT.md)
- [MT5 bridge setup](mt5-bridge/README.md)
