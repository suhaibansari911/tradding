"use client";

import { createClient } from "@supabase/supabase-js";
import { Activity, ArrowDownToLine, ChartCandlestick, CircleStop, LogOut, Moon, Play, ShieldCheck, Sun } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import MarketChart, { type Candle, type ChartDeal, type ChartPosition } from "../components/chart";
import SessionClock from "../components/session-clock";
import {hostedOrigin, useDesktopPairing} from "../components/desktop-pairing";

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
const supabaseKey = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
const auth = supabaseUrl && supabaseKey ? createClient(supabaseUrl, supabaseKey) : null;
const pages = ["Overview", "Market", "AI signals", "Positions", "Trade history", "Strategy", "Risk", "Backtest",
  "Performance", "Calendar", "Broker", "API settings", "API usage", "System logs", "Notifications", "Settings"] as const;
type View = typeof pages[number];

type Settings = Record<string, string | number | boolean>;
type Position = ChartPosition & {lots: number; net_floating: number; estimated_sl: number | null; estimated_tp: number | null};
type Deal = ChartDeal;
type EventRow = {id: number; t: number; code: string; detail: string};
type CalendarEvent = {t: number; title: string; source: string; currency: string; importance: string;
  timed: boolean; actual: number | null; forecast: number | null; previous: number | null};
type LiveQuote = {symbol: string; broker_ms: number; received_ms: number; bid: number; ask: number;
  digits: number; point: number; forming: Record<string, Candle | null>};
type Analysis = {side: string; score: number; reasons: string[]; indicators: Record<string, number | boolean | null>;
  candle_t?: number; evaluated_at?: number; patterns?: Record<string, string[]>; confirmations?: Record<string, boolean>};
type State = {
  connected: boolean; engine: string; execution_enabled: boolean; trade_ready: boolean; settings: Settings;
  feed: {status: "live" | "quote_paused" | "reconnecting" | "offline"; last_sync: number | null; recovery: boolean};
  account: {symbol: string; balance: number; equity: number; free_margin: number; bid: number; ask: number;
    tick_time: number; positions: Position[]; pending: number} | null;
  candles: Candle[]; forming_candle: Candle | null; decision: string | null;
  analysis: Analysis | null;
  analysis_preview?: Analysis | null;
  advisory: {decision: string; confidence: number; trend: string; reasoning: string; expires_at: string; risk_assessment: string} | null;
  performance: {today: number; realized: number; realized_profit: number; realized_loss: number; count: number; wins: number; losses: number; average_win: number | null;
    average_loss: number | null; profit_factor: number | null; drawdown_pct: number | null};
  calendar: {valid_until: number; observed_at: number | null; coverage_until: number | null;
    source: string; events: CalendarEvent[]} | null;
  market_context: {active: string[]} | null;
  usage: {calls: number; input_tokens: number; output_tokens: number; estimated_usd: number};
  deals: Deal[]; events: EventRow[];
  commands: {id: string; state: string; broker_code: number | null}[];
  entry_decisions?: {candle: string; checked_at: number; outcome: string; reason: string}[];
};
type Backtest = {count: number; net: number; ending_equity: number; max_drawdown: number;
  profit_factor: number | null; method: string; trades: {opened: number; side: string; net: number}[]};
type BacktestHistory = {timeframe: string; bars: number; start: number | null; end: number | null;
  ready: boolean; current: boolean; result: Backtest | null};
const fmt = (value?: number | null, precision = 2) => value == null ? "—" :
  value.toLocaleString("en-US", {maximumFractionDigits: precision, minimumFractionDigits: precision});
const usd = (value?: number | null) => value == null ? "—" : "$" + fmt(value);
const price = (value: number) => value > 0 ? fmt(value, 3) : "—";
const pnl = (value?: number | null) => value == null ? "—" : value < 0 ? "−" + usd(-value) : usd(value);
const at = (value?: number | null) => value ? new Date(value * 1000).toLocaleString() : "—";
const calendarClock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Karachi", dateStyle: "medium", timeStyle: "medium",
});
const calendarDay = new Intl.DateTimeFormat("en-GB", {timeZone: "Asia/Karachi", dateStyle: "medium"});
const readable = (value: string) => value.replaceAll("_", " ");
const PERIOD_SECONDS: Record<string, number> = {M1: 60, M5: 300, M15: 900, H1: 3600, H4: 14400};
const countdown = (seconds: number) => `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;

class EngineError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function fetchEngine<T>(path: string, token: string, init: RequestInit = {},
  transport?: (path: string, init: RequestInit) => Promise<Response>): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", "Bearer " + token);
  const response = transport ? await transport(path, init) :
    await fetch("/engine/" + path, {...init, cache: "no-store", credentials: "same-origin", headers});
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new EngineError(response.status, typeof data.detail === "string" ? data.detail : "The request could not be completed.");
  }
  return response.json();
}

function Card({title, children}: {title: string; children: React.ReactNode}) {
  return <section className="card"><h2>{title}</h2>{children}</section>;
}

function Metric({label, value, tone}: {label: string; value: React.ReactNode; tone?: "gain" | "loss"}) {
  return <article className="metric"><span>{label}</span><strong className={tone}>{value}</strong></article>;
}

function Rows({header, rows}: {header: string[]; rows: React.ReactNode[][]}) {
  if (!rows.length) return <p className="muted empty-data">No records available.</p>;
  return <div className="scroll-table"><table><thead><tr>{header.map(key => <th key={key}>{key}</th>)}</tr></thead>
    <tbody>{rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody></table></div>;
}

function exportCSV(deals: Deal[]) {
  const rows = deals.map(deal => [deal.ticket, new Date(deal.t * 1000).toISOString(), deal.side, deal.net].join(","));
  const url = URL.createObjectURL(new Blob([["ticket,utc,side,net_usd", ...rows].join("\n")], {type: "text/csv"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "gold-ai-demo-trades.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const riskFields = new Set(["daily_loss", "weekly_loss", "risk_percent", "max_consecutive_losses",
  "max_daily_trades", "loss_cooldown_minutes", "max_drawdown_pct", "max_spread", "max_atr", "min_free_margin",
  "require_news", "require_overlap", "blackout_before_min", "blackout_after_min"]);
const configFields = new Set(["timeframe", "profit_target", "loss_cap", "fixed_lot", "initial_capital", "session_start_utc",
  "session_end_utc", "estimated_round_trip_commission_per_lot", "estimated_swap_cost_per_lot", "slippage_ticks"]);
const exitPresets = [[3, 1], [4, 1.5], [5, 2], [6, 2.5], [7, 3],
  [8, 3], [8, 4], [9, 4], [10, 4], [10, 5]] as const;
const settingLabels: Record<string, string> = {fixed_lot: "Fixed lot (0 for dynamic)",
  profit_target: "Profit target (USD)", loss_cap: "Maximum loss (USD)", require_overlap: "Require overlapping sessions"};

function exitPresetValue(settings: Settings) {
  return exitPresets.find(([profit, loss]) => profit === settings.profit_target && loss === settings.loss_cap)?.join("/") ?? "";
}

function ExitPresetSelect({value, onChange, disabled = false, helpId}: {
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  helpId: string;
}) {
  return <label>Take-profit / stop-loss preset
    <select aria-describedby={helpId} value={value} disabled={disabled} onChange={e => onChange(e.target.value)}>
      <option value="" disabled>Custom amounts</option>
      {exitPresets.map(([profit, loss]) => <option key={`${profit}/${loss}`} value={`${profit}/${loss}`}>
        {usd(profit)} profit / {usd(loss)} max loss
      </option>)}
    </select>
  </label>;
}

export default function Page() {
  const [token, setToken] = useState("");
  const [localSession, setLocalSession] = useState(false);
  const [checkingSession, setCheckingSession] = useState(!auth);
  const [cloudSetupNeeded, setCloudSetupNeeded] = useState(false);
  const [canPairDesktop, setCanPairDesktop] = useState(false);
  const [hostedAccess, setHostedAccess] = useState(false);
  const [sessionProblem, setSessionProblem] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [view, setView] = useState<View>("Overview");
  const [state, setState] = useState<State | null>(null);
  const [quote, setQuote] = useState<LiveQuote | null>(null);
  const lastSnapshotEvent = useRef(0);
  const [light, setLight] = useState(false);
  const [message, setMessage] = useState("");
  const [settings, setSettings] = useState<Settings | null>(null);
  const [overviewPreset, setOverviewPreset] = useState<string | null>(null);
  const [testFile, setTestFile] = useState<File | null>(null);
  const [test, setTest] = useState<Backtest | null>(null);
  const [testHistory, setTestHistory] = useState<BacktestHistory | null>(null);
  const [autoTesting, setAutoTesting] = useState(false);
  const uploadedResults = useRef(false);
  const [testSource, setTestSource] = useState<"MT5 history" | "Uploaded candles">("MT5 history");
  const [working, setWorking] = useState(false);
  const [closeRequest, setCloseRequest] = useState<{ticket: string; id: string} | null>(null);
  const {connected: desktopConnected, approved: desktopApproved, connect, disconnect, finish, request, status: desktopStatus} = useDesktopPairing();
  const [clock, setClock] = useState(() => Date.now());
  useEffect(() => {
    const ticker = setInterval(() => setClock(Date.now()), 1000);
    return () => clearInterval(ticker);
  }, []);
  const engine = useCallback(<T,>(path: string, key: string, init?: RequestInit) =>
    fetchEngine<T>(path, key, init, desktopConnected ? request : undefined), [desktopConnected, request]);

  const refresh = useCallback(async (key: string, withSettings = false) => {
    try {
      const data = await engine<State>("dashboard", key);
      setState(data);
      if (withSettings) setSettings(data.settings);
    } catch (error) {
      if (error instanceof EngineError && error.status === 401) {
        if (desktopConnected) disconnect("The local session expired. Connect Desktop MT5 again.");
        if (!auth || desktopConnected) {
          setLocalSession(false);
          setState(null);
        }
      }
      setMessage(error instanceof Error ? error.message : "Backend unavailable.");
    }
  }, [engine, desktopConnected, disconnect]);

  useEffect(() => {
    if (!token && !localSession && !desktopConnected) return;
    void refresh(token, true);
    const refreshVisible = () => {if (!document.hidden) void refresh(token);};
    const interval = setInterval(() => {
      if (Date.now() - lastSnapshotEvent.current > 3000) refreshVisible();
    }, 2000);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      clearInterval(interval);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [token, localSession, desktopConnected, refresh]);

  useEffect(() => {
    if (!token && !localSession && !desktopConnected) return;
    const controller = new AbortController();
    async function subscribe() {
      while (!controller.signal.aborted) {
        try {
          const init = {signal: controller.signal, cache: "no-store" as const};
          const response = desktopConnected ? await request("quote-stream", init) :
            await fetch("/engine/quote-stream", {...init, headers: token ? {Authorization: "Bearer " + token} : {}});
          if (response.status === 401 || response.status === 404) return;
          if (!response.ok || !response.body) throw new Error("Stream unavailable");
          const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
          let buffer = "";
          try {
            while (!controller.signal.aborted) {
              const chunk = await reader.read();
              if (chunk.done) break;
              buffer += chunk.value;
              const events = buffer.split("\n\n");
              buffer = events.pop() || "";
              for (const event of events) {
                if (event.startsWith("event: snapshot\n")) {
                  lastSnapshotEvent.current = Date.now();
                  if (!document.hidden) void refresh(token);
                } else if (!document.hidden && event.startsWith("data: ")) {
                  const tick: LiveQuote = JSON.parse(event.slice(6));
                  setQuote(previous => !previous || tick.broker_ms >= previous.broker_ms ? tick : previous);
                }
              }
            }
          } finally {
            await reader.cancel().catch(() => {});
          }
        } catch {
          // The regular dashboard poll covers gaps while the stream reconnects.
        }
        if (!controller.signal.aborted) await new Promise(resolve => setTimeout(resolve, 1200));
      }
    }
    lastSnapshotEvent.current = 0;
    setQuote(null);
    void subscribe();
    return () => controller.abort();
  }, [token, localSession, desktopConnected, request, refresh]);

  useEffect(() => {
    if (window.location.origin === hostedOrigin) {
      setCanPairDesktop(true);
      setCloudSetupNeeded(true);
      const controller = new AbortController();
      void fetch("/desktop-access", {cache: "no-store", signal: controller.signal}).then(response => {
        if (response.ok) setHostedAccess(true);
      }).catch(() => {}).finally(() => {
        if (!controller.signal.aborted) setCheckingSession(false);
      });
      return () => controller.abort();
    }
    if (!auth) {
      if (!["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname)) {
        setCloudSetupNeeded(true);
        setCheckingSession(false);
        return;
      }
      const controller = new AbortController();
      async function restore() {
        try {
          for (let attempt = 0; attempt < 8 && !controller.signal.aborted; attempt++) {
            try {
              await fetchEngine("session", "", {signal: controller.signal});
              if (!controller.signal.aborted) setLocalSession(true);
              return;
            } catch (error) {
              if (controller.signal.aborted || (error instanceof EngineError && error.status === 401)) return;
              if (attempt < 7) await new Promise(resolve => setTimeout(resolve, 900));
            }
          }
          if (!controller.signal.aborted) setSessionProblem(true);
        } finally {
          if (!controller.signal.aborted) setCheckingSession(false);
        }
      }
      void restore();
      return () => controller.abort();
    }
    const {data} = auth.auth.onAuthStateChange((_event, session) => setToken(session?.access_token ?? ""));
    return () => data.subscription.unsubscribe();
  }, []);

  useEffect(() => {
    if (!closeRequest || !state?.connected) return;
    const row = state.commands.find(command => command.id === closeRequest.id);
    if (!row) return;
    if (!state.account?.positions.some(position => position.ticket === closeRequest.ticket)) {
      setMessage(`MT5 confirms position #${closeRequest.ticket} is closed.`);
      setCloseRequest(null);
    } else if (row.state === "rejected" || row.state === "cancelled" || row.state === "expired") {
      const detail = row.broker_code === 10004 ? "Exness requoted the close price. Position is still open." :
        `Close ${row.state}${row.broker_code ? " (MT5 " + row.broker_code + ")" : ""}. Position is still open.`;
      setMessage(detail);
      setCloseRequest(null);
    } else if (row.state === "unknown") {
      setMessage("MT5 did not confirm the close. Check the broker position before trying again.");
    }
  }, [closeRequest, state]);

  useEffect(() => {
    if (!closeRequest) return;
    const interval = setInterval(() => {if (!document.hidden) void refresh(token);}, 500);
    const end = setTimeout(() => clearInterval(interval), 8000);
    return () => {clearInterval(interval); clearTimeout(end);};
  }, [closeRequest, refresh, token]);

  useEffect(() => {
    if (view !== "Backtest") return;
    let current = true;
    let fetching = false;
    async function updateHistory() {
      if (fetching || document.hidden) return;
      fetching = true;
      try {
        const history = await engine<BacktestHistory>("backtest/history", token);
        if (!current) return;
        setTestHistory(history);
        if (uploadedResults.current) return;
        if (history.result) {
          setTest(history.result);
          setTestSource("MT5 history");
        }
        if (history.ready && !history.current) {
          setAutoTesting(true);
          try {
            const result = await engine<Backtest>("backtest/history", token, {method: "POST"});
            if (current && !uploadedResults.current) setTest(result);
          } finally {
            if (current) setAutoTesting(false);
          }
        }
      } catch (error) {
        if (current && !(error instanceof EngineError && error.status === 429)) {
          setMessage(error instanceof Error ? error.message : "Could not read MT5 history.");
        }
      } finally {
        fetching = false;
      }
    }
    void updateHistory();
    const timer = window.setInterval(updateHistory, 15_000);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, [view, engine, token]);

  async function signIn(e: React.FormEvent) {
    e.preventDefault();
    setWorking(true);
    setMessage("");
    try {
      if (canPairDesktop) {
        const response = await fetch("/desktop-access", {method: "POST", headers: {"Content-Type":"application/json"},
          body: JSON.stringify({token: password.trim()})});
        if (!response.ok) throw new Error((await response.json()).detail);
        setHostedAccess(true);
      } else if (auth) {
        const {error} = await auth.auth.signInWithPassword({email, password});
        if (error) throw error;
      } else {
        await engine("session", password, {method: "POST"});
        setLocalSession(true);
      }
      setPassword("");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Sign-in failed");
    } finally {
      setWorking(false);
    }
  }

  function changePage(page: View) {
    setView(page);
    setMessage("");
    if (state && ["Risk","Strategy","API settings"].includes(page)) setSettings(state.settings);
  }

  async function signOut() {
    try {
      if (desktopConnected) {
        disconnect();
        setCloseRequest(null);
      } else if (auth) {
        const {error} = await auth.auth.signOut();
        if (error) throw error;
      } else {
        await engine("session/logout", "", {method: "POST"});
      }
      setToken("");
      setLocalSession(false);
      setState(null);
      setSettings(null);
      setMessage("");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Sign-out failed.");
    }
  }

  async function signOutHosted() {
    const response = await fetch("/desktop-access", {method: "DELETE", cache: "no-store"});
    if (response.ok) {
      disconnect();
      setHostedAccess(false);
      setState(null);
      setSettings(null);
      setMessage("");
    }
  }

  async function action(path: string, description: string, data?: Settings) {
    if (working) return false;
    setWorking(true);
    setMessage("");
    try {
      await engine(path, token, {method: data ? "PUT" : "POST", body: data ? JSON.stringify(data) : undefined});
      setMessage(description);
      await refresh(token, Boolean(data));
      return true;
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Action failed");
      return false;
    } finally {
      setWorking(false);
    }
  }

  async function backtest(useHistory: boolean) {
    if (working || (useHistory ? !testHistory?.ready : !testFile)) return;
    setWorking(true);
    setMessage("");
    try {
      if (!useHistory && testFile && testFile.size > 2_000_000) throw new Error("Select a JSON file under 2 MB.");
      const result = await engine<Backtest>(useHistory ? "backtest/history" : "backtest", token, {
        method: "POST", body: useHistory ? undefined : await testFile?.text(),
      });
      setTest(result);
      uploadedResults.current = !useHistory;
      setTestSource(useHistory ? "MT5 history" : "Uploaded candles");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Backtest failed");
    } finally {
      setWorking(false);
    }
  }

  const theme = light ? "frame light" : "frame";
  const desktopConnect = canPairDesktop && hostedAccess && <div className="desktop-connect-control">
    {desktopApproved ? <button className="primary" type="button" onClick={() => void finish()}>Finish desktop connection</button> :
      <button className="primary" type="button" onClick={() => {
      setState(null);
      setSettings(null);
      setCloseRequest(null);
      setMessage("");
      connect();
    }}>Connect Desktop MT5</button>}
    <p className="muted">Open this page on the same PC as MT5 and the Gold AI Trader local dashboard.</p>
    {desktopStatus && <p role="status">{desktopStatus}</p>}
  </div>;
  if (checkingSession) return <main className={theme}><div className="signin" role="status">Checking dashboard session…</div></main>;
  if (canPairDesktop && !hostedAccess) return <main className={theme}><div className="signin">
    <div className="brand"><ChartCandlestick size={22}/> Gold AI Trader</div>
    <h1>Operator sign-in</h1>
    <form onSubmit={signIn}>
      <label>Hosted operator token<input type="password" value={password} onChange={e => setPassword(e.target.value)}
        autoComplete="off" required/></label>
      <button type="submit" className="primary" disabled={working}>Sign in</button>
    </form>
    {message && <p role="alert" className="notice">{message}</p>}
  </div></main>;
  if (cloudSetupNeeded && !desktopConnected) return <main className={theme}>
    <div className="cloud-setup">
      <div className="brand"><ChartCandlestick size={22}/> Gold AI Trader</div>
      <h1>Market overview</h1>
      {desktopConnect}
      {hostedAccess && <button onClick={() => void signOutHosted().catch(() => setMessage("Could not sign out."))}>Sign out</button>}
      {message && <p role="alert" className="notice">{message}</p>}
      <Card title="Session schedule"><SessionClock/></Card>
    </div>
  </main>;
  if (sessionProblem) return <main className={theme}><div className="signin">
    <h1>Dashboard reconnecting</h1><p className="muted">The local service could not check your saved session.</p>
    <button onClick={() => location.reload()}>Retry connection</button></div></main>;
  if (!token && !localSession && !desktopConnected) return <main className={theme}><div className="signin"><div className="brand"><ChartCandlestick size={22}/> Gold AI Trader</div>
    <h1>Operator sign-in</h1><p className="muted">Exness MT5 demo workspace</p>
    <form onSubmit={signIn}>
      {auth && <label>Email<input type="email" autoComplete="email" value={email} onChange={e => setEmail(e.target.value)} required /></label>}
      <label>{auth ? "Password" : "Local operator token"}<input type="password" autoComplete={auth ? "current-password" : "off"} value={password}
        onChange={e => setPassword(e.target.value)} required /></label>
      <button className="primary" type="submit" disabled={working}>Sign in</button>
    </form>{desktopConnect}{message && <p role="alert" className="notice">{message}</p>}<SessionClock collapsed/></div></main>;

  const account = state?.account;
  const liveTick = quote && quote.symbol === account?.symbol && Date.now() - quote.received_ms < 5000 ? quote : null;
  const chartTimeframe = String(state?.settings.timeframe || "M1");
  const period = PERIOD_SECONDS[chartTimeframe] ?? 60;
  const forming = liveTick?.forming[chartTimeframe] || state?.forming_candle || null;
  const closesIn = forming ? Math.max(0, forming.t + period - Math.floor(clock / 1000)) : null;
  const preview = state?.connected && state.analysis_preview && state.analysis_preview.candle_t === forming?.t &&
    Date.now() - (state.analysis_preview.evaluated_at || 0) * 1000 < 15_000 ? state.analysis_preview : null;
  const analysis = preview || state?.analysis;
  const skippedEntries = state?.entry_decisions?.filter(row => row.outcome !== "Queued") ?? [];
  const p = state?.performance;
  const floating = account?.positions.reduce((sum, row) => sum + row.net_floating, 0);
  const feedStatus = state?.feed?.status ?? (state?.connected ? "live" : "offline");
  const status = {live: "MT5 connected", quote_paused: "MT5 connected · quotes paused",
    reconnecting: "MT5 reconnecting", offline: "MT5 offline"}[feedStatus];
  const canClose = !working && !closeRequest && Boolean(state?.execution_enabled && state.trade_ready);
  async function closePosition(position: Position) {
    if (!canClose || !position.managed) return;
    setWorking(true);
    setMessage("Sending close request to MT5…");
    try {
      const result = await engine<{command: string}>(`positions/${position.ticket}/close`, token, {method:"POST"});
      setCloseRequest({ticket: position.ticket, id: result.command});
      setMessage("Close requested. Waiting for MT5 confirmation.");
      await refresh(token);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not send close request.");
    } finally {
      setWorking(false);
    }
  }
  const activePreset = state ? exitPresetValue(state.settings) : "";
  const selectedPreset = overviewPreset ?? activePreset;
  const selectedAmounts = exitPresets.find(item => item.join("/") === selectedPreset);
  const canApplyPreset = Boolean(state && selectedAmounts && selectedPreset !== activePreset &&
    state.engine !== "running" && !working);
  async function applyOverviewPreset(e: React.FormEvent) {
    e.preventDefault();
    if (!canApplyPreset || !state || !selectedAmounts) return;
    const [profit, loss] = selectedAmounts;
    if (await action("settings", "Preset applied to new bot trades.", {...state.settings, profit_target: profit, loss_cap: loss})) {
      setOverviewPreset(null);
    }
  }
  const settingsForm = (predicate: (key: string) => boolean) => settings &&
    <form className="settings-form" onSubmit={e => {e.preventDefault(); void action("settings", "Settings saved.", settings);}}>
      {predicate("profit_target") && <>
        <ExitPresetSelect value={exitPresetValue(settings)} helpId="exit-preset-help" onChange={value => {
          const preset = exitPresets.find(item => item.join("/") === value);
          if (preset) setSettings({...settings, profit_target: preset[0], loss_cap: preset[1]});
        }}/>
        <p className="muted" id="exit-preset-help">Save to use these USD amounts for new bot trades. The bot skips setups that exceed the loss cap or fail the 2:1 reward-to-risk check.
          {state && <><br/>Active settings: {usd(Number(state.settings.profit_target))} profit / {usd(Number(state.settings.loss_cap))} max loss.</>}
        </p>
      </>}
      {Object.entries(settings).filter(([key]) => predicate(key)).map(([key, value]) =>
        <label key={key}>{settingLabels[key] ?? readable(key)}{typeof value === "boolean" ?
          <input type="checkbox" checked={value} onChange={e => setSettings({...settings, [key]: e.target.checked})} /> :
          key === "timeframe" ? <select value={value} onChange={e => setSettings({...settings, [key]: e.target.value})}>
            {["M1","M5","M15","H1","H4"].map(tf => <option key={tf}>{tf}</option>)}</select> :
          <input type="number" value={value} step="any" required
            onChange={e => setSettings({...settings, [key]: Number(e.target.value)})}/>}</label>)}
      <button className="primary" type="submit" disabled={working || state?.engine === "running"}>Save settings</button>
      {state?.engine === "running" && <p className="muted">Stop the demo bot to edit settings.</p>}
    </form>;

  return <div className={theme}>
    <header className="top"><div className="brand"><ChartCandlestick size={21} /> Gold AI Trader</div>
      <div className="top-tools"><span className="connection"><i className={state?.connected ? "online" : ""}/>{status}</span>
      <button className="icon" aria-label={light ? "Dark theme" : "Light theme"} onClick={() => setLight(!light)}>{light ? <Moon size={18}/> : <Sun size={18}/>}</button>
      <button className="icon" aria-label={desktopConnected ? "Disconnect desktop" : "Sign out"} onClick={() => void signOut()}><LogOut size={18}/></button></div></header>
    <div className="shell">
      <aside><nav aria-label="Workspace">{pages.map(page => <button key={page} aria-current={page === view ? "page" : undefined}
        onClick={() => changePage(page)}>{page}</button>)}</nav></aside>
      <main>
        <div className="page-heading"><div><div className="eyeline">EXNESS / DEMO</div><h1>{view}</h1></div>
          <div className="controls"><button className="primary" disabled={working || !state?.execution_enabled || !state.trade_ready || state.engine !== "stopped"}
            onClick={() => {if (window.confirm("Start automated execution on the connected Exness demo account?")) void action("control/start", "Demo bot started.");}}><Play size={14}/>Start bot</button>
            <button disabled={working || !state} onClick={() => void action("control/stop", state?.engine === "emergency" ? "Emergency reset. The bot is stopped." : "Demo entries stopped.")}>{state?.engine === "emergency" ? "Reset emergency stop" : "Stop bot"}</button>
            <button className="danger" disabled={working || !state} onClick={() => void action("control/emergency-stop", "Emergency stop engaged.")}><CircleStop size={15}/>Emergency stop</button></div></div>
        {message && <div className="notice" role="status">{message}</div>}
        {desktopConnected && <p className="muted">Desktop paired · This PC’s Exness demo MT5</p>}
        {state?.feed?.last_sync && feedStatus !== "live" && <div className="notice" role="status">
          {status}. Chart and balances show the last broker snapshot from {at(state.feed.last_sync)}.
        </div>}
        {(view === "Overview" || view === "Market" || view === "Performance") && <div className="metrics pnl-summary">
          <Metric label="Realized profit" value={pnl(p?.realized_profit)} tone="gain"/>
          <Metric label="Realized loss" value={pnl(p?.realized_loss)} tone="loss"/>
          <Metric label="Floating P&L" value={pnl(floating)} tone={floating == null ? undefined : floating < 0 ? "loss" : "gain"}/>
          <Metric label="Net realized P&L" value={pnl(p?.realized)} tone={!p ? undefined : p.realized < 0 ? "loss" : "gain"}/>
        </div>}
        {(view === "Overview" || view === "Performance") && <div className="metrics">
          <Metric label="Balance" value={usd(account?.balance)}/><Metric label="Equity" value={usd(account?.equity)}/>
          <Metric label="Free margin" value={usd(account?.free_margin)}/><Metric label="Realized today" value={usd(p?.today)}/>
          <Metric label="Drawdown" value={p?.drawdown_pct == null ? "—" : fmt(p.drawdown_pct) + "%"}/>
        </div>}
        {(view === "Overview" || view === "Market") && <div className="market">
          <Card title={`${account?.symbol || "XAU/USD"} · ${chartTimeframe}`}>
            <p className="muted">{feedStatus === "live" ? state?.forming_candle ? "Live MT5 candle" : "Closed MT5 candles" : "Last MT5 candles received"}
              {closesIn != null && <> · Closes in {countdown(closesIn)}</>}</p>
            <MarketChart candles={state?.candles || []} forming={forming}
              positions={account?.positions || []} deals={state?.deals || []} light={light}
              timeframe={chartTimeframe}/>
            <SessionClock/>
            {account?.positions.filter(position => position.managed).map(position =>
              <div className="trade-overlay-details" key={position.ticket}>
                <span><strong>{position.side} {fmt(position.lots)} lot</strong> · Entry {price(position.open)}</span>
                <span className="loss">Stop {price(position.sl)} · Est. {pnl(position.estimated_sl)}</span>
                <span className="gain">Target {price(position.tp)} · Est. {pnl(position.estimated_tp)}</span>
                <button className="danger" type="button" disabled={!canClose} onClick={() => closePosition(position)}>Close trade</button>
              </div>)}
          </Card>
          <div className="stack"><Card title="Live quote">
            <strong className="price">{liveTick ? fmt(liveTick.bid, liveTick.digits) : price(account?.bid ?? 0)}</strong>
            <p className="muted">Bid · Ask {liveTick ? fmt(liveTick.ask, liveTick.digits) : price(account?.ask ?? 0)}</p>
            <p className="muted">{liveTick ? `${new Date(liveTick.broker_ms).toISOString().slice(11, 23)} UTC · ${Math.round((liveTick.ask - liveTick.bid) / liveTick.point)} points spread` : at(account?.tick_time)}</p>
            {closesIn != null && <p className="muted">{chartTimeframe} candle closes in {countdown(closesIn)}</p>}
          </Card>
          <Card title="Engine status"><p className="state">{state?.engine || "Waiting for backend"}</p>
            <p className="muted">{state?.engine === "emergency" ?
              "New entries are blocked. Reset emergency stop to return to Stopped." :
              state && !state.execution_enabled ? "The server is in read-only mode." :
              state && !state.trade_ready ? "Waiting for the MT5 demo execution bridge." :
              state?.engine === "stopped" ? "MT5 demo is ready. Select Start bot to enable entries." :
              state?.decision || "Waiting for the next closed candle."}</p>
            {state?.engine === "running" && state.settings.require_overlap && state.market_context &&
              state.market_context.active.length < 2 && <p className="muted">Waiting for overlapping market sessions.</p>}
            {state?.engine === "running" && state.settings.require_news && !state.calendar &&
              <p className="muted">Verified economic calendar is unavailable. New entries are blocked.</p>}
            {state && <p className="muted">{Number(state.settings.fixed_lot) > 0 ?
              `${state.settings.fixed_lot} fixed lot` : "Dynamic lots"} · Net target {usd(Number(state.settings.profit_target))} · Stop cap {usd(Number(state.settings.loss_cap))}</p>}</Card>
          {view === "Overview" && <Card title="Trade preset">
            <form className="trade-preset-form" onSubmit={applyOverviewPreset}>
              <ExitPresetSelect value={selectedPreset} onChange={setOverviewPreset}
                disabled={!state || working} helpId="overview-preset-help"/>
              <p className="muted" id="overview-preset-help">{state?.engine === "running" ?
                "Stop the bot to apply a preset." : "Applies to new bot trades."}</p>
              <button className="primary" type="submit" disabled={!canApplyPreset}>Apply preset</button>
            </form>
          </Card>}
          <Card title="Technical analysis"><strong>{analysis?.side || "WAIT"}</strong>
            <p className="muted">{analysis ? `${preview ? "Live candle preview" : "Last closed candle"} · Score ${analysis.score}/100` : "Waiting for candle history"}</p>
            {analysis?.evaluated_at && <p className="muted">Last checked {calendarClock.format(analysis.evaluated_at * 1000)} PKT</p>}
            {preview && state?.analysis && <p className="muted">Trade basis · Last closed {state.analysis.side} · {state.analysis.score}/100</p>}
            {analysis?.reasons.map(reason => <p className="muted" key={reason}>{reason}</p>)}
            <p><strong>Last entry decision</strong><br/>{state?.decision || "Waiting for a closed candle."}</p>
          </Card></div>
        </div>}
        {view === "Overview" && <Card title="Why trades were skipped">
          {skippedEntries.length ? <Rows header={["Checked (PKT)","Candle","Decision","Reason"]}
            rows={skippedEntries.slice(0, 8).map(row => {
              const [frame, stamp] = row.candle.split(":");
              return [calendarClock.format(row.checked_at * 1000), `${frame} · ${calendarClock.format(Number(stamp) * 1000)}`,
                row.outcome, row.reason];
            })}/> : <p className="muted">{state?.decision || "Waiting for the bot to check a closed candle."}</p>}
        </Card>}
        {view === "Market" && <>
          <Card title="Pattern scan">
            {Object.entries(analysis?.patterns || {}).map(([kind, names]) =>
              <p key={kind}><strong>{readable(kind)}</strong> · {names.length ? names.join(", ") : "None confirmed"}</p>)}
            {!analysis?.patterns && <p className="muted">Waiting for candle history.</p>}
          </Card>
          <Card title="Technical indicators">
            <Rows header={["Confirmation","Status"]} rows={Object.entries(analysis?.confirmations || {})
              .map(([name, confirmed]) => [name, confirmed ? "Confirmed" : "Not confirmed"])}/>
            <Rows header={["Indicator","Value"]} rows={Object.entries(analysis?.indicators || {})
              .map(([name,val]) => [readable(name), typeof val === "number" ? fmt(val) : val == null ? "—" : String(val)])}/>
          </Card>
        </>}
        {view === "AI signals" && <Card title="Latest OpenAI advisory">{state?.advisory ?
          <><h3>{state.advisory.decision} · {fmt(100 * state.advisory.confidence, 0)}% model confidence</h3>
          <p>{state.advisory.reasoning}</p><p className="muted">{state.advisory.risk_assessment}</p><p className="muted">Expires {state.advisory.expires_at}</p></>
          : <p className="muted">No AI decision has been recorded.</p>}</Card>}
        {view === "Positions" && <Card title="Open demo positions"><Rows header={["Ticket","Side","Lots","Stop","Target","Floating P&L","Action"]}
          rows={(account?.positions || []).map(row => [row.ticket,row.side,fmt(row.lots),price(row.sl),price(row.tp),pnl(row.net_floating),
            row.managed ? <button key={row.ticket} className="danger" disabled={!canClose}
              onClick={() => closePosition(row)}>Close trade</button> : "External"])}/></Card>}
        {view === "Trade history" && <Card title="Broker-confirmed closed deals"><button onClick={() => exportCSV(state?.deals || [])} disabled={!state?.deals.length}>
          <ArrowDownToLine size={15}/>Export CSV</button><Rows header={["Time","Side","Ticket","Net P&L"]}
            rows={(state?.deals || []).map(deal => [at(deal.t),deal.side,deal.ticket,usd(deal.net)])}/></Card>}
        {view === "Strategy" && <Card title="Strategy settings">{settingsForm(key => configFields.has(key))}</Card>}
        {view === "Risk" && <Card title="Risk settings"><p className="muted">$5 on a $100 account is 5% per trade. Set risk percent to 0.5–1 to use a more conservative limit.</p>{settingsForm(key => riskFields.has(key))}</Card>}
        {view === "API settings" && <Card title="AI settings"><p className="muted">Model, key, token rates and budget are configured on the backend.</p>{settingsForm(key => key.startsWith("ai_"))}</Card>}
        {view === "Backtest" && <Card title="Historical evaluation">
          <p className="muted">{testHistory ? `${testHistory.bars} closed ${testHistory.timeframe} candles from MT5.`
            : "Checking available MT5 history…"}</p>
          {testHistory?.start && testHistory.end && <p className="muted">
            Available evaluation range {calendarClock.format(testHistory.start * 1000)} to {calendarClock.format(testHistory.end * 1000)} PKT.
          </p>}
          {testHistory && !testHistory.ready && <p className="muted">Waiting for enough closed MT5 candles and higher-timeframe history.</p>}
          {autoTesting && <p className="muted" role="status">Running historical evaluation from MT5…</p>}
          <button className="primary" disabled={!testHistory?.ready || working || autoTesting} onClick={() => void backtest(true)}>Run on MT5 history</button>
          <details className="session-overlaps"><summary>Use a JSON file</summary>
            <input type="file" aria-label="Historical backtest JSON" accept=".json,application/json" onChange={e => setTestFile(e.target.files?.[0] || null)}/>
            <button disabled={!testFile || working} onClick={() => void backtest(false)}>Run uploaded backtest</button>
          </details>
          {test && <><p><strong>{testSource}</strong> · {test.method}</p><div className="metrics">
            <Metric label="Trades" value={test.count}/><Metric label="Net result" value={usd(test.net)}/>
            <Metric label="Ending equity" value={usd(test.ending_equity)}/><Metric label="Max drawdown" value={fmt(test.max_drawdown) + "%"}/>
          </div><Rows header={["Opened","Side","Net"]} rows={test.trades.map(row => [at(row.opened),row.side,usd(row.net)])}/></>}</Card>}
        {view === "Performance" && <Card title="Managed deal performance"><div className="metrics">
          <Metric label="Net realized" value={usd(p?.realized)}/><Metric label="Closed deals" value={p?.count ?? "—"}/>
          <Metric label="Win rate" value={p?.count ? fmt(p.wins / p.count * 100) + "%" : "—"}/>
          <Metric label="Profit factor" value={fmt(p?.profit_factor)}/><Metric label="Average win" value={usd(p?.average_win)}/>
          <Metric label="Average loss" value={usd(p?.average_loss)}/></div></Card>}
        {view === "Calendar" && <Card title="Economic calendar">
          {state?.calendar ? <>
            <p className={state.connected ? "gain" : "muted"}>{state.connected ? "Auto-updating" : "Waiting for MT5 to reconnect"} · {state.calendar.source}</p>
            {state.calendar.observed_at && <p className="muted">Last verified {calendarClock.format(state.calendar.observed_at * 1000)} PKT</p>}
            {state.calendar.coverage_until && <p className="muted">Scheduled coverage through {calendarClock.format(state.calendar.coverage_until * 1000)} PKT</p>}
            <Rows header={["Time (PKT)","Currency","Event","Impact","Actual","Forecast","Previous"]}
              rows={[...state.calendar.events].sort((a, b) => a.t - b.t).map(row => [
                row.timed ? calendarClock.format(row.t * 1000) : `${calendarDay.format(row.t * 1000)} · Time unconfirmed`,
                row.currency, row.title, row.importance, row.actual ?? "—", row.forecast ?? "—", row.previous ?? "—",
              ])}/>
          </> : <p className="muted">{state?.connected ?
            "Waiting for a verified calendar update from MT5." : "Connect MT5 to fetch the economic calendar automatically."}</p>}
        </Card>}
        {view === "Broker" && <Card title="Exness demo connection"><p>{status}</p><p className="muted">{account?.symbol || "No symbol received"}</p>
          <p className="muted">Last broker quote {at(account?.tick_time)}</p></Card>}
        {view === "API usage" && <Card title="OpenAI API usage this month"><div className="metrics">
          <Metric label="Requests reserved" value={state?.usage.calls ?? "—"}/><Metric label="Input tokens" value={state?.usage.input_tokens ?? "—"}/>
          <Metric label="Output tokens" value={state?.usage.output_tokens ?? "—"}/><Metric label="Estimated USD" value={fmt(state?.usage.estimated_usd, 4)}/>
        </div></Card>}
        {view === "System logs" && <Card title="Audit log"><Rows header={["Time","Event","Details"]}
          rows={(state?.events || []).map(row => [at(row.t),readable(row.code),row.detail])}/></Card>}
        {view === "Notifications" && <Card title="Risk and broker alerts"><Rows header={["Time","Event","Details"]}
          rows={(state?.events || []).filter(row => row.code === "reconcile_required" || row.code === "broker_ack").map(row => [at(row.t),readable(row.code),row.detail])}/></Card>}
        {view === "Settings" && <Card title="Display preferences"><button onClick={() => setLight(!light)}>
          {light ? <Moon size={16}/> : <Sun size={16}/>} {light ? "Use dark theme" : "Use light theme"}</button></Card>}
        <footer><ShieldCheck size={15}/> Demo account only <Activity size={15}/> Broker stops are independent of AI</footer>
      </main>
    </div>
  </div>;
}
