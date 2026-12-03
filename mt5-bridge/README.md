# Gold AI Trader MT5 bridge

Compile `GoldAIBridge.mq5` using MetaEditor. Put the generated EX5 in MT5's `MQL5/Experts` folder. Only Exness demo accounts in USD and supported gold symbols are accepted.

In MT5 **Tools → Options → Expert Advisors**, add the exact HTTPS backend origin to the allowed WebRequest list. Attach the EA to one gold chart and set `BridgeOrigin` without a trailing slash. Use a dedicated 32–64 character ASCII signing key that matches the backend. Leave `EnableDemoCommands` false while verifying snapshots. On localhost only, `LoopbackSmokeTest` permits the 127.0.0.1 origin. Keep the key out of templates, Git and chat.

The EA pushes bid/ask, account values, contract specs, positions, order counts, recent deals, closed M5/M15/H1/H4 candles, and command acknowledgements to `/bridge/v1/poll`. The backend response is signed and nonce-bound. The EA rechecks live distance, margin, spread and modeled order loss immediately before submitting a command. Closing commands apply only to positions owned by this EA. The bridge caps intended modeled loss at $5 independently of backend configuration.

For Windows localhost, `scripts/connect-demo-relay.ps1` installs the compiled EA, adds its local preset and starts the signed shared-folder relay. The current candle and quote are refreshed every two seconds. The forming candle is displayed for monitoring and remains outside strategy inputs.

On a PC with an Exness USD demo session open in MT5, run `pwsh -NoProfile -File scripts/start-local.ps1 -ConnectDesktopMT5` from the project root after installing project dependencies. The launcher compiles and attaches the bridge and the read-only calendar script. Add `-EnableDemoExecution` if the PC should be able to execute demo orders. The calendar fetches on connection, checks for MT5 changes every five seconds, and refreshes the full schedule every minute. The dashboard refreshes its Calendar tab automatically.

The current read-only local validation used the signed Windows probe. MetaEditor compiled the native bridge with no errors or warnings. Native HTTPS traffic, broker order execution/closure, post-fill change requests and 48-hour operation remain unverified. Inspect the terminal and Experts journals for WebRequest allowlist or broker errors.
