import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path
from secrets import token_hex

from .market_context import overlap_guard
from .models import Settings
from .risk import demo_test_buy, market_guard

# M15 feeds the 10-second session profile, so it stays small. M1 and M5 only feed operator-run backtests.
ARCHIVE_BARS = {"M1": 10000, "M5": 6000, "M15": 2400}

SCHEMA = """
create table if not exists state (key text primary key, value text not null);
create table if not exists nonces (nonce text primary key, t integer not null);
create index if not exists nonces_time on nonces(t);
create table if not exists browser_sessions (digest text primary key, expires integer not null);
create table if not exists desktop_links (digest text primary key, session text not null, expires integer not null);
create table if not exists commands (
  id text primary key, dedupe text not null unique, action text not null,
  state text not null, payload text not null, created integer not null,
  expires integer not null, updated integer not null, broker_code integer
);
create table if not exists events (
  id integer primary key, t integer not null, code text not null, detail text not null
);
create table if not exists usage (
  id text primary key, t integer not null, model text not null, input_tokens integer not null,
  output_tokens integer not null, estimated_usd real not null
);
"""


class Store:
    def __init__(self, location):
        self.location = str(location)
        Path(location).parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("pragma journal_mode=WAL")
            db.executescript(SCHEMA)
            db.execute("insert or ignore into state values (?, ?)", ("mode", json.dumps("stopped")))
            db.commit()

    def connect(self):
        db = sqlite3.connect(self.location, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def transaction(self):
        with closing(self.connect()) as db, db:
            db.execute("begin immediate")
            yield db

    @staticmethod
    def value(db, key, default=None):
        row = db.execute("select value from state where key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    @staticmethod
    def put(db, key, value):
        db.execute("insert into state values (?,?) on conflict(key) do update set value=excluded.value",
                   (key, json.dumps(value, allow_nan=False)))

    def read(self, key, default=None):
        with closing(self.connect()) as db:
            return self.value(db, key, default)

    def write(self, key, value):
        with self.transaction() as db:
            self.put(db, key, value)

    def _entry_decision(self, db, candle, now, outcome, reason):
        history = self.value(db, "entry_decisions", [])
        rows = [row for row in history if row["candle"] != candle]
        self.put(db, "entry_decisions", [
            {"candle": candle, "checked_at": now, "outcome": outcome, "reason": reason}, *rows[:19],
        ])
        self.put(db, "decision", reason)

    def entry_decision(self, candle, now, outcome, reason):
        with self.transaction() as db:
            self._entry_decision(db, candle, now, outcome, reason)

    def settings(self):
        return Settings.model_validate(self.read("settings") or {})

    def add_browser_session(self, digest, previous, now, expires):
        with self.transaction() as db:
            db.execute("delete from browser_sessions where expires<=? or digest=?", (now, previous))
            db.execute("insert into browser_sessions values (?,?)", (digest, expires))

    def browser_session_valid(self, digest, now):
        with closing(self.connect()) as db:
            return db.execute("select 1 from browser_sessions where digest=? and expires>?",
                              (digest, now)).fetchone() is not None

    def remove_browser_session(self, digest):
        with self.transaction() as db:
            db.execute("delete from browser_sessions where digest=?", (digest,))

    def add_desktop_link(self, digest, session, now, expires):
        with self.transaction() as db:
            db.execute("delete from desktop_links where expires<=?", (now,))
            db.execute("insert into desktop_links values (?,?,?)", (digest, session, expires))

    def desktop_link_valid(self, digest, now):
        with closing(self.connect()) as db:
            return db.execute(
                "select 1 from desktop_links d join browser_sessions b on d.session=b.digest "
                "where d.digest=? and d.expires>? and b.expires>?", (digest, now, now),
            ).fetchone() is not None

    def remove_desktop_link(self, digest):
        with self.transaction() as db:
            db.execute("delete from desktop_links where digest=?", (digest,))

    def log(self, db, now, code, detail):
        db.execute("insert into events(t,code,detail) values (?,?,?)", (now, code, detail))

    @staticmethod
    def _test_companion(db, snapshot):
        if not snapshot.hedging or len(snapshot.positions) != 1:
            return None
        position = snapshot.positions[0]
        if not position.managed or not position.command_id:
            return None
        row = db.execute("select payload from commands where id=? and state='filled'",
                         (position.command_id,)).fetchone()
        if not row:
            return None
        payload = json.loads(row["payload"])
        if payload.get("demo_test") is True and payload.get("allow_companion") is True:
            return position.ticket, float(payload["budget"])
        return None

    def test_companion(self, snapshot):
        with closing(self.connect()) as db:
            return self._test_companion(db, snapshot)

    def position_exit_limits(self, command_id):
        if not command_id:
            return None
        with closing(self.connect()) as db:
            row = db.execute("select payload from commands where id=? and state='filled'", (command_id,)).fetchone()
        if not row:
            return None
        payload = json.loads(row["payload"])
        if payload.get("demo_test") is True:
            return payload.get("profit_target", 10), payload["budget"]
        if "profit_target" in payload and "loss_cap" in payload:
            return payload["profit_target"], payload["loss_cap"]
        return None

    def set_mode(self, mode, now):
        with self.transaction() as db:
            self.put(db, "mode", mode)
            self.put(db, "operator_revision", self.value(db, "operator_revision", 0) + 1)
            if mode != "running":
                db.execute("update commands set state='cancelled', updated=? where state='queued' "
                           "and action in ('BUY','SELL')", (now,))
            self.log(db, now, "operator_mode", mode)

    def queue(self, action, dedupe, data, now, lifetime=20, *, demo_test=False):
        with self.transaction() as db:
            mode = self.value(db, "mode")
            if demo_test and (action != "BUY" or mode != "stopped"):
                return None
            if not demo_test and action in {"BUY", "SELL"} and mode != "running":
                return None
            if db.execute("select 1 from commands where state in ('queued','sent','unknown')").fetchone():
                return None
            command = token_hex(12)
            payload = {**data, "demo_test": True,
                       "operator_revision": self.value(db, "operator_revision", 0)} if demo_test else data
            saved = db.execute("insert or ignore into commands values (?,?,?,'queued',?,?,?,?,null)",
                               (command, dedupe, action, json.dumps(payload), now, now + lifetime, now))
            if not saved.rowcount:
                return None
            self.log(db, now, "command_queued", action)
            return command

    def ingest(self, nonce, snapshot, now, allow_orders, calendar=None):
        with self.transaction() as db:
            db.execute("delete from nonces where t < ?", (now - 90,))
            nonce_row = db.execute("insert or ignore into nonces values (?,?)", (nonce, now))
            if not nonce_row.rowcount:
                return None, False
            prior = self.value(db, "snapshot")
            if prior and snapshot.t < prior["t"]:
                return None, False
            self.put(db, "snapshot",
                     snapshot.model_dump(mode="json", exclude={"history_m15", "history_m5", "history_m1"}))
            self._archive(db, snapshot, "M15", snapshot.history_m15)
            self._archive(db, snapshot, "M5", snapshot.history_m5)
            self._archive(db, snapshot, "M1", snapshot.history_m1)
            self.put(db, "heartbeat", now)
            self.put(db, "equity_peak", max(snapshot.equity, self.value(db, "equity_peak", 0)))
            if snapshot.ack:
                ack = snapshot.ack
                acknowledged = db.execute("select payload,dedupe from commands where id=? and state='sent'",
                                          (ack.id,)).fetchone()
                changed = db.execute("update commands set state=?, updated=?, broker_code=? "
                                     "where id=? and state='sent'",
                                     (ack.status.lower(), now, ack.code, ack.id))
                if changed.rowcount:
                    self.log(db, now, "broker_ack", f"{ack.status} {ack.code}")
                    sent_data = json.loads(acknowledged["payload"])
                    if "signal_time" in sent_data and ack.status == "REJECTED":
                        entry = acknowledged["dedupe"].partition(":")[2]
                        self._entry_decision(db, entry, now, "Rejected", f"MT5 rejected the entry (code {ack.code})")
                    if (ack.status == "FILLED" and sent_data.get("demo_test") is True and
                            sent_data.get("resume_after_fill") is True and self.value(db, "mode") == "stopped" and
                            sent_data.get("operator_revision") == self.value(db, "operator_revision", 0)):
                        self.put(db, "mode", "running")
                        configuration = Settings.model_validate(self.value(db, "settings") or {})
                        bars = snapshot.candles.get(configuration.timeframe, [])
                        if bars:
                            self.put(db, "evaluated", f"{configuration.timeframe}:{bars[-1].t}")
                        self.log(db, now, "operator_mode", "running")
            db.execute("update commands set state='expired', updated=? where state='queued' and expires < ?",
                       (now, now))
            updated = db.execute("update commands set state='unknown', updated=? "
                                 "where state='sent' and expires < ?", (now, now - 15))
            if updated.rowcount:
                self.log(db, now, "reconcile_required", "Broker response timed out. Orders remain blocked.")
            if not allow_orders or not snapshot.trade_allowed or not snapshot.connected:
                return None, True
            row = db.execute("select * from commands where state='queued' limit 1").fetchone()
            if not row:
                return None, True
            row = dict(row)
            action = row["action"]
            payload = json.loads(row["payload"])
            demo_test = payload.get("demo_test") is True
            required_mode = "stopped" if demo_test else "running"
            companion = self._test_companion(db, snapshot) if snapshot.positions and not demo_test else None
            unexpected_position = bool(snapshot.positions) and (
                not companion or companion[0] != payload.get("ticket")
            )
            missing_companion = bool(payload.get("ticket")) and not companion
            if action in {"BUY", "SELL"} and (snapshot.pending or unexpected_position or missing_companion or
                    not snapshot.session_open or self.value(db, "mode") != required_mode):
                db.execute("update commands set state='cancelled', updated=? where id=?", (now, row["id"]))
                return None, True
            if demo_test:
                settings = Settings.model_validate(self.value(db, "settings") or {})
                settings = settings.model_copy(update={
                    "profit_target": payload.get("profit_target", 10),
                    "loss_cap": min(settings.loss_cap, payload.get("loss_cap", 5)),
                })
                order = demo_test_buy(snapshot, settings, now)
                if not order or action != "BUY" or (payload.get("allow_companion") and not snapshot.hedging):
                    db.execute("update commands set state='cancelled', updated=? where id=?", (now, row["id"]))
                    self.log(db, now, "demo_test_blocked", "Quote, volume, margin or modeled risk invalid")
                    return None, True
                row["payload"] = json.dumps({**payload, **asdict(order)})
            elif action in {"BUY", "SELL"} and "signal_time" in payload:
                settings = Settings.model_validate(self.value(db, "settings") or {})
                signal = payload["signal_time"]
                bars = snapshot.candles.get(settings.timeframe, [])
                guard = market_guard(snapshot, settings, calendar, self.value(db, "equity_peak", 0), now,
                                     test_companion=companion is not None)
                if not guard and (not bars or bars[-1].t != signal):
                    guard = "The confirming candle changed before dispatch"
                if not guard and settings.require_overlap:
                    context = self.value(db, "market_context")
                    guard = overlap_guard(context, settings, signal, now) if context else "Overlap history is unavailable"
                if guard:
                    db.execute("update commands set state='cancelled', updated=? where id=?", (now, row["id"]))
                    self._entry_decision(db, row["dedupe"].partition(":")[2], now, "Skipped", guard)
                    self.log(db, now, "entry_recheck_blocked", guard)
                    return None, True
            db.execute("update commands set state='sent', payload=?, updated=? where id=?",
                       (row["payload"], now, row["id"]))
            return row, True

    def _archive(self, db, snapshot, timeframe, history):
        recent = snapshot.candles.get(timeframe, [])
        if not recent and not history:
            return
        key = f"{timeframe.lower()}_archive"
        archive = self.value(db, key, [])
        if archive and not history and recent[-1].t <= archive[-1]["t"]:
            return
        merged = {bar["t"]: bar for bar in archive}
        for bars in (history, recent):
            for bar in bars:
                merged[bar.t] = bar.model_dump()
        self.put(db, key, [merged[t] for t in sorted(merged)[-ARCHIVE_BARS[timeframe]:]])

    def audit(self):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("select * from events order by id desc limit 100")]

    def commands(self):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("select * from commands order by created desc limit 100")]

    def reserve_usage(self, call_id, now, month_start, model, reserve, cap):
        with self.transaction() as db:
            used = db.execute("select coalesce(sum(estimated_usd),0) from usage where t>=?",
                              (month_start,)).fetchone()[0]
            if used + reserve > cap:
                return False
            db.execute("insert into usage values (?,?,?,0,0,?)", (call_id, now, model, reserve))
            return True

    def account_usage(self, call_id, input_tokens, output_tokens, cost):
        with self.transaction() as db:
            db.execute("update usage set input_tokens=?, output_tokens=?, estimated_usd=? where id=?",
                       (input_tokens, output_tokens, cost, call_id))

    def usage(self, since):
        with closing(self.connect()) as db:
            row = db.execute("select count(*) calls, coalesce(sum(input_tokens),0) input_tokens, "
                             "coalesce(sum(output_tokens),0) output_tokens, "
                             "coalesce(sum(estimated_usd),0) estimated_usd from usage where t>=?",
                             (since,)).fetchone()
            return dict(row)
