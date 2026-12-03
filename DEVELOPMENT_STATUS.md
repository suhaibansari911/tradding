# Development status

| Phase | Status |
| --- | --- |
| Requirements and infrastructure | Repository inspected. OCI, Wine, wheel architecture and hosting constraints checked against primary documentation. Actual OCI tenancy capacity is unknown. |
| Broker proof of concept | Exness USD demo connectivity, fresh quotes, 220 candles on each of M5/M15/H1/H4, signed upload and signed acknowledgement passed. The native Gold AI bridge compiled with 0 errors and 0 warnings. Exness confirmed one 0.01-lot test BUY with both broker protection levels through the Windows relay. Native HTTPS and broker closure remain unverified. |
| Backend and storage | FastAPI, authenticated operator endpoints, SQLite state, replay protection, durable command queue and risk checks are implemented. Supabase Auth integration and PostgreSQL RLS schema are provided. Hosted authentication, PostgreSQL writes and tenant testing are pending. |
| Deterministic engine | Multi-timeframe scoring, contract-aware sizing, spread/margin/news filters, P&L monitoring, stop states and duplicate-order checks are implemented. Execution is disabled in the local run. Full trade reconciliation, changing broker stop levels and partial-fill handling are not verified. |
| OpenAI | Structured advisory, opt-in gating and a durable estimated token budget are implemented. No OpenAI key or paid call was used. Live API acceptance and eligible credits are unverified. |
| Frontend and research | Next.js and TypeScript production build passed. Authenticated browser login, live candle chart, disabled execution and 375px layout passed. Historical holdout backtest and CSV export are implemented. Live paper fills, walk-forward runs and extended performance analytics are pending. |
| Notifications and calendar | Dashboard alerts, an opt-in Telegram sender and verified-file calendar blackout are supported. Live Telegram delivery and an automatic economic data provider remain pending. |
| Cloud deployment | Blocked on access to the intended Vercel account, an OCI Always Free x86-64 machine and a Supabase project. Docker configuration and checks workflow are included. No cloud deployment or billing tier change was attempted. |
| Stability | The 48-hour supported-market-hours run requires a deployed, demo-authenticated environment and is pending. |

## Automated test results

- Python backend test suite passed 16 checks covering risk limits, lot sizing, indicator warm-up, durable order state, replay protection, stop control, signed requests, auth and spending reservations.
- Ruff checks, Next.js production build, TypeScript checks and native MetaEditor compilation passed. The first local frontend launch exposed a duplicate Node command resolution issue. The launcher was corrected and browser verification passed.
- The Windows read-only probe and browser were tested against the local backend. OpenAI calls, Docker deployment, hosted RLS and free cloud endurance remain untested.

## Windows live chart and execution controls

- The native local relay compiled without errors or warnings and received signed snapshots from the logged-in XAUUSD M15 demo terminal. Successive live snapshots showed both the bid and the forming candle close changing. Strategy analysis uses only closed candles.
- The current settings are 0.01 fixed lot, $10 estimated net target and $5 intended loss cap. The demo bridge reports trade permission. The operator must explicitly start the bot.
- Emergency stop is latched. The reset action returns the engine to Stopped. A separate Start action verifies the freshness of the demo execution heartbeat before enabling entries.
- The authorized dashboard test verified a broker fill, automatic scan resumption after confirmation and correct broker-side SL/TP. Companion eligibility was confirmed on the hedging demo account. A second order still requires a valid strategy signal and all risk checks, including the verified economic calendar. No companion order or test position closure was exercised.

## Local session and recovery

- The MT5 process was closed normally during a controlled test. The local watcher relaunched it with the saved demo session and a fresh broker feed returned within 5.5 seconds. The same open position remained present; the verification did not send any market close command.
- The dashboard keeps the last broker snapshot during a reconnect. Browser-tested local login remained valid after refresh and in a new tab, and sign-out revoked the session. The browser session expires after 30 days.
- Close trade was verified on the live dashboard with its confirmation dismissed. The backend suite exercised a close request against test data only. All 26 backend checks passed, along with the frontend production build and type checks.
