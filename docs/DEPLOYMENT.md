# Architecture, deployment and security

Next.js uses a same-origin rewrite to the secured FastAPI operator endpoints. The single-worker FastAPI process manages strategies and a durable SQLite command queue. Its separate bridge endpoint accepts snapshots pushed outbound by MT5. The native bridge compiles and requires an on-device URL allowlist, a shared signing key, and explicit demo execution permission. The current local verification used the Windows Python probe over the same signed protocol in read-only mode.

Supabase Auth can replace the local operator token. Configure a Supabase URL, publishable key and an authorized owner UUID on the backend. Configure the public Supabase URL and publishable key on the frontend. The service validates the bearer token with Supabase before reading private data. The SQL migration under `database/migrations` defines owner-scoped PostgreSQL tables and row-level read policies. The demo worker currently uses SQLite for its runtime queue and configuration. Productive writes to Supabase PostgreSQL and tenant isolation integration tests remain pending.

## Vercel Services

On a Windows PC already running the local dashboard and signed into Exness demo in MT5, open the hosted dashboard at `https://tradding-ashy.vercel.app`. Sign in with the separate hosted operator token, configured as a 64-character lowercase hex secret in Vercel's `GOLD_CLOUD_OPERATOR_TOKEN`. Select **Connect Desktop MT5** and approve access to demo controls in the loopback window. If local sign-in is needed, enter the local operator token in that window. Select **Finish desktop connection** and allow the browser's local network prompt. The approval window closes after authorizing the link, and the hosted tab talks directly to the loopback engine. The link is valid for up to 12 hours and is revoked when the underlying desktop session signs out. Remote devices still need the HTTPS engine and cloud sign-in described below.

Import the repository root into one Vercel project. The root `vercel.json` defines a public Next.js frontend and an internal FastAPI gateway. The browser uses the existing same-origin `/engine/*` routes. A Next.js route handler uses Vercel's runtime `BACKEND_URL` binding and maps those requests to the gateway's `/api/*` routes. Vercel injects `BACKEND_URL` automatically.

Set `GOLD_ENGINE_ORIGIN` in Vercel to the HTTPS origin of the persistent trading engine. The gateway forwards operator requests and their bearer tokens to that engine, where authorization and trading controls are enforced. Configure `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` on Vercel. Configure `GOLD_SUPABASE_URL`, `GOLD_SUPABASE_PUBLISHABLE_KEY` and `GOLD_OWNER_USER_ID` on the engine host. MT5 and its signed bridge connect directly to that host. Run the SQLite queue, strategy worker, and broker integration on the persistent host. The Vercel FastAPI service runs the stateless gateway.

Run `vercel dev --local` from the repository root to exercise the Vercel binding locally. The Windows launcher continues to run the dashboard against the local loopback engine with local operator sign-in.

## Persistent engine on OCI

1. In an OCI Always Free tenancy, verify home-region capacity for an AMD E2.1.Micro instance. Choose an image MetaQuotes' Wine setup supports. Keep wallet, broker and cloud credentials in their own approved stores. Recheck instance cost before provisioning.
2. Validate MT5 on the x86 host using [MetaQuotes' Linux installation guide](https://www.metatrader5.com/en/terminal/help/start_advanced/install_linux). Sign into a USD Exness demo account and benchmark memory before running the backend beside it. A separate Arm host can run the compatible Python service if allocation and capacity permit.
3. Populate the backend environment using `.env.example`. Provide a backend DNS hostname in `GOLD_DOMAIN`. Run `docker compose up -d --build` on the backend host. The included Caddy proxy terminates TLS. Allow inbound TCP 80/443 and restrict SSH to the operator's source addresses. Keep the database port, MT5 and port 8870 private.
4. Apply the Supabase migration through the SQL editor of a test project. Configure Auth and test signed-in access with the intended account before changing deployment settings. Keep execution disabled until demo testing and recovery checks pass.
5. Configure the persistent engine's HTTPS origin in the Vercel Services project as described above. The frontend can use the Vercel subdomain.
6. Configure the MQL5 bridge on the terminal host. Validate its signed request and response, then complete a controlled demo round trip and the requested 48-hour market-hours stability run.

Restarts are configured for the backend and HTTPS proxy. To own reliable MT5 restarts on an OCI desktop, validate the graphical session, Wine prefix, authenticated terminal startup and chart restoration on the actual host before enabling an operating-system service.

## Credentials and controls

- MT5 retains broker login details. The bridge emits account mode, broker status and financial values for the linked demo environment, without passwords or account identifiers.
- Use separate high-entropy bridge and local operator credentials. The bridge HMAC covers message direction, timestamp, nonce and body. The SQLite journal rejects replays. The terminal retains duplicate command markers. Requests and replies expire.
- Keep HTTPS on the cloud link. Only loopback is supported by the development HTTP path. Authentication tokens remain in the authenticated client session and backend configuration. Never route broker or OpenAI keys into frontend environment variables.
- Broker commands remain disabled by default. A missing quote, unauthorized terminal, stale snapshot, unresolved trade or missing required calendar prevents entries. An ambiguous broker result freezes new commands pending review in MT5. A queued command has a short lifetime, and an already delivered order may still be in flight when an operator stops the bot.
- Operator stop prevents new entries. Protective broker orders remain independent of the service. Emergency mode cancels queued entry commands and keeps broker protections and managed position monitoring active within a trading-enabled backend.
- A local operator can queue one 0.01-lot USD Exness demo order for dashboard verification while the strategy is stopped. Optional auto-resume requires its confirmed broker fill. A separate opt-in can allow one qualifying strategy position alongside that test on a hedging account. The strategy reserves the test order's intended risk against the daily and weekly limits, and the relay blocks a third position. Once the test position is gone, the ordinary single-position rule applies.

## Costs and current limits

Local mode uses the installed desktop and emits no OpenAI requests without API configuration. Compatible Vercel Hobby, OCI Always Free and Supabase Free usage may cost $0 within each service's eligibility and quotas. Native MT5 connectivity uses a custom bridge. OpenAI API usage is billed separately and the application reserves against a default $5 monthly estimate. Verify the exact model rates before entering them, and use a separate provider project spending limit where available. No paid service was activated.

Optional Telegram notifications support operator state changes and broker acknowledgements. Delivery is disabled until the operator enables it and supplies a server-side bot token and chat ID. Messages contain generic status and no account details. Delivery to Telegram has not been tested.

The live economic-calendar provider, PostgreSQL write-through, multi-tenant operation, full execution reconciliation, multi-period analytics and automated walk-forward testing are outstanding. The initial economic filter accepts a verified JSON file with `valid_until` and `events` containing `t`, `title` and `source`. Expired or missing coverage blocks new entries when enabled.
