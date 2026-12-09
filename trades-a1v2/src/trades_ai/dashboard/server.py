"""Dashboard server: ThreadingHTTPServer + JSON API over broker + journal.

GET endpoints only:
  /                 static single-page app (static/index.html)
  /api/summary      everything the page needs (cached broker snapshot 10s)
  /api/healthz      plain "ok"

Broker construction failure (missing/invalid keys) degrades to journal-only
mode with broker_error set - the dashboard never fabricates account data.
Event detail strings are built server-side from journal payloads; no
credential values exist in journal payloads by construction.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STATIC_HTML = Path(__file__).resolve().parent / "static" / "index.html"
FALLBACK_HTML = b"<!doctype html><title>Trading Dashboard</title><p>static/index.html missing from this install.</p>"


@dataclass(frozen=True)
class DashboardConfig:
    title: str
    journal_path: str | Path
    ai_enabled: bool = False
    broker_cache_seconds: float = 10.0


def _parse_ts(value):
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts


def _read_events(path) -> list[dict]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        rows = con.execute(
            "SELECT id, ts, kind, symbol, payload, reason FROM events ORDER BY id ASC"
        ).fetchall()
    finally:
        con.close()
    events = []
    for row in rows:
        try:
            payload = json.loads(row[4])
        except (TypeError, json.JSONDecodeError):
            payload = {}
        events.append({
            "id": row[0], "ts": row[1], "kind": row[2], "symbol": row[3],
            "payload": payload if isinstance(payload, dict) else {}, "reason": row[5] or "",
        })
    return events


def _detail(event: dict) -> str:
    p = event["payload"]
    kind = event["kind"]
    if kind == "order_filled":
        return f"exit {p.get('exit')} · P&L {p.get('pnl')}"
    if kind == "order_submitted":
        side = "exit" if p.get("exit") else "entry"
        return f"{side} qty={p.get('qty')} price={p.get('price')} stop={p.get('stop_price')}"
    if kind == "ai_decision":
        return f"{p.get('action')} conf={p.get('confidence')} accepted={p.get('accepted')}"
    if kind in ("signal", "veto", "risk_reject"):
        return str(event["reason"])[:160]
    return str(event["reason"])[:120]


def _equity_series(events, settings, broker_snapshot):
    fills = [e for e in events if e["kind"] == "order_filled" and e["payload"].get("pnl") is not None]
    start_equity = float(settings.equity)
    points = []
    if fills:
        points.append({"ts": fills[0]["ts"], "equity": start_equity})
        running = start_equity
        for f in fills:
            try:
                running += float(f["payload"]["pnl"])
            except (TypeError, ValueError):
                continue
            points.append({"ts": f["ts"], "equity": round(running, 2)})
    elif broker_snapshot and broker_snapshot.get("equity") is not None:
        now = datetime.now(timezone.utc).isoformat()
        points.append({"ts": now, "equity": float(broker_snapshot["equity"])})
    if broker_snapshot and broker_snapshot.get("equity") is not None and points:
        points.append({"ts": datetime.now(timezone.utc).isoformat(),
                       "equity": float(broker_snapshot["equity"])})
    return points


def _ai_summary(events):
    decisions = [e for e in events if e["kind"] == "ai_decision"]
    accepted = [e for e in decisions if e["payload"].get("accepted")]
    rejected = [e for e in decisions if not e["payload"].get("accepted")]
    by_action = Counter(str(e["payload"].get("action")) for e in accepted)
    param_usage = Counter(
        str(e["payload"].get("parameter_set") or "default/unspecified")
        for e in accepted if e["payload"].get("action") == "ENTER"
    )
    def _row(e):
        p = e["payload"]
        execution = p.get("execution") or {}
        return {
            "ts": e["ts"], "action": p.get("action"), "symbol": e["symbol"],
            "strategy": p.get("strategy"), "parameter_set": p.get("parameter_set"),
            "confidence": p.get("confidence"), "accepted": bool(p.get("accepted")),
            "rejection_reason": p.get("rejection_reason"),
            "execution_status": execution.get("status") if isinstance(execution, dict) else None,
            "thesis": str(p.get("thesis") or "")[:160],
        }
    return {
        "available": True,
        "total": len(decisions),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "by_action": dict(by_action),
        "parameter_usage": dict(param_usage),
        "recent": [_row(e) for e in reversed(decisions[-15:])],
        "series": [
            {"ts": e["ts"], "confidence": e["payload"].get("confidence"),
             "action": e["payload"].get("action"), "accepted": bool(e["payload"].get("accepted"))}
            for e in decisions[-100:]
        ],
    }


def build_summary(config: DashboardConfig, settings, events, broker_snapshot, broker_error) -> dict:
    now = datetime.now(timezone.utc)
    fills = [e for e in events if e["kind"] == "order_filled"]
    pnls = []
    for f in fills:
        try:
            pnls.append(float(f["payload"]["pnl"]))
        except (TypeError, ValueError):
            continue
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_loss = abs(sum(losses))
    profit_factor = (sum(wins) / gross_loss) if gross_loss > 0 else (float("inf") if wins else 0.0)
    if profit_factor == float("inf"):
        profit_factor = None  # JSON has no Infinity; UI renders as ∞ via null+trades check

    heartbeats = [e for e in events if e["kind"] == "heartbeat"]
    last_hb_ts = _parse_ts(heartbeats[-1]["ts"]) if heartbeats else None
    today = now.date().isoformat()
    todays = Counter(e["kind"] for e in events if str(e["ts"]).startswith(today))

    summary = {
        "app_name": config.title,
        "generated_at": now.isoformat(),
        "mode": settings.mode,
        "ai_mode": getattr(settings, "ai_mode", None),
        "broker_error": broker_error,
        "broker": broker_snapshot,
        "journal": {
            "total_events": len(events),
            "by_kind": dict(Counter(e["kind"] for e in events)),
            "today_by_kind": dict(todays),
            "last_heartbeat_ts": heartbeats[-1]["ts"] if heartbeats else None,
            "last_heartbeat_age_sec": int((now - last_hb_ts).total_seconds()) if last_hb_ts else None,
            "fills": len(pnls),
            "realized_pnl": round(sum(pnls), 2),
            "wins": len(wins),
            "win_rate": (len(wins) / len(pnls)) if pnls else None,
            "profit_factor": profit_factor,
            "avg_pnl": (sum(pnls) / len(pnls)) if pnls else None,
            "equity_series": _equity_series(events, settings, broker_snapshot),
            "recent": [
                {"id": e["id"], "ts": e["ts"], "kind": e["kind"], "symbol": e["symbol"],
                 "detail": _detail(e), "reason": str(e["reason"])[:160]}
                for e in reversed(events[-40:])
            ],
        },
        "ai": _ai_summary(events) if config.ai_enabled else {"available": False},
    }
    return summary


class _DashboardState:
    def __init__(self, config: DashboardConfig, settings, broker):
        self.config = config
        self.settings = settings
        self.broker = broker
        self.broker_error = None
        if broker is None:
            try:
                from trades_ai.broker.alpaca import Broker

                self.broker = Broker(settings)
            except Exception as exc:  # journal-only mode
                self.broker_error = f"{type(exc).__name__}: {exc}"
        self._lock = threading.Lock()
        self._cache_at = 0.0
        self._cache_data = None
        self._last_events: list[dict] = []

    def _broker_snapshot(self):
        if self.broker is None:
            return None, self.broker_error
        now = time.monotonic()
        with self._lock:
            if self._cache_data is not None and now - self._cache_at < self.config.broker_cache_seconds:
                return self._cache_data, self.broker_error
        try:
            positions = []
            for p in self.broker.positions():
                positions.append({
                    "symbol": str(p.symbol), "qty": float(p.qty),
                    "avg_entry_price": float(p.avg_entry_price),
                    "market_value": float(p.market_value),
                })
            data = {
                "equity": float(self.broker.account_equity()),
                "day_pnl": float(self.broker.day_pnl()) if hasattr(self.broker, "day_pnl") else None,
                "positions": positions,
                "open_orders": len(self.broker.open_order_symbols()) if hasattr(self.broker, "open_order_symbols") else None,
            }
            error = None
        except Exception as exc:
            data, error = None, f"{type(exc).__name__}: {exc}"
        with self._lock:
            if data is not None:
                self._cache_data, self._cache_at, self.broker_error = data, now, None
            else:
                self.broker_error = error
                return self._cache_data, error
        return data, error

    def summary(self) -> dict:
        try:
            events = _read_events(self.config.journal_path)
            self._last_events = events
        except Exception:
            events = self._last_events
        snapshot, error = self._broker_snapshot()
        return build_summary(self.config, self.settings, events, snapshot, error)


def create_server(config: DashboardConfig, settings, host: str = "127.0.0.1", port: int = 8787, broker=None):
    state = _DashboardState(config, settings, broker)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep console clean
            pass

        def _send(self, code, body: bytes, content_type: str):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            try:
                if self.path in ("/", "/index.html"):
                    body = STATIC_HTML.read_bytes() if STATIC_HTML.exists() else FALLBACK_HTML
                    self._send(200, body, "text/html; charset=utf-8")
                elif self.path == "/api/healthz":
                    self._send(200, b"ok", "text/plain; charset=utf-8")
                elif self.path == "/api/summary":
                    payload = json.dumps(state.summary()).encode("utf-8")
                    self._send(200, payload, "application/json")
                else:
                    self._send(404, b"not found", "text/plain; charset=utf-8")
            except BrokenPipeError:
                pass
            except Exception as exc:
                try:
                    body = json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode("utf-8")
                    self._send(500, body, "application/json")
                except Exception:
                    pass

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def serve_dashboard(config: DashboardConfig, settings, host: str = "127.0.0.1", port: int = 8787, broker=None) -> int:
    server = create_server(config, settings, host=host, port=port, broker=broker)
    actual_port = server.server_address[1]
    print(f"{config.title} dashboard: http://{host}:{actual_port}  (read-only, Ctrl+C to stop)")
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("WARNING: bound beyond localhost with NO authentication - anyone on the network can read this dashboard.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\ndashboard stopped")
    finally:
        server.server_close()
    return 0
