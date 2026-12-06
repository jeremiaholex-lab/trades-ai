"""Configuration loading: YAML file, defaults, environment overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml


class ConfigError(Exception):
    """Raised when configuration is missing or invalid."""


VALID_MODES = ("paper", "live")

DEFAULTS = {
    "mode": "paper",
    "equity": 100000.0,
    "risk": {
        "risk_per_trade_pct": 1.0,
        "daily_loss_limit_pct": 3.0,
        "max_positions": 5,
    },
    "universe": {
        "stocks": [],
        "crypto": [],
    },
    "strategies": {},
    "advisor": {"enabled": False},
    "costs": {"slippage_bps": 5.0, "crypto_fee_bps": 10.0},
    "data": {"stock_feed": "iex"},
    "schedule": {"crypto_interval_minutes": 15, "stock_interval_minutes": 15},
}


@dataclass
class Settings:
    mode: str = "paper"
    equity: float = 100000.0
    risk_per_trade_pct: float = 1.0
    daily_loss_limit_pct: float = 3.0
    max_positions: int = 5
    universe_stocks: list[str] = field(default_factory=list)
    universe_crypto: list[str] = field(default_factory=list)
    strategies: dict = field(default_factory=dict)
    advisor_enabled: bool = False
    slippage_bps: float = 5.0
    crypto_fee_bps: float = 10.0
    stock_feed: str = "iex"
    schedule: dict = field(default_factory=dict)
    api_key: str = ""
    secret_key: str = ""
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    telegram_token: str = ""
    telegram_chat_id: str = ""

    def strategy_config(self, name: str) -> dict:
        """Return the config dict for one strategy, or {} when absent."""
        cfg = self.strategies.get(name) or {}
        return dict(cfg) if isinstance(cfg, dict) else {}

    def strategy_enabled(self, name: str) -> bool:
        cfg = self.strategy_config(name)
        return bool(cfg.get("enabled", False))


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:  # pragma: no cover - defensive
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    return raw


def load_settings(path: Path | str | None = None) -> Settings:
    """Load settings from YAML, applying defaults and environment overrides."""
    try:  # keys normally live in .env, which is gitignored
        from dotenv import load_dotenv

        load_dotenv(Path.cwd() / ".env", override=False)
    except ImportError:  # pragma: no cover - dependency is declared
        pass

    cfg_path = Path(path) if path is not None else Path("config/settings.yaml")
    merged = _deep_merge(DEFAULTS, _read_yaml(cfg_path))

    mode = str(merged.get("mode", "paper")).strip().lower()
    if mode not in VALID_MODES:
        raise ConfigError(f"mode must be one of {VALID_MODES}, got {mode!r}")

    risk = merged.get("risk") or {}
    universe = merged.get("universe") or {}
    costs = merged.get("costs") or {}
    advisor = merged.get("advisor") or {}
    data = merged.get("data") or {}

    settings = Settings(
        mode=mode,
        equity=float(merged.get("equity", DEFAULTS["equity"])),
        risk_per_trade_pct=float(risk.get("risk_per_trade_pct", 1.0)),
        daily_loss_limit_pct=float(risk.get("daily_loss_limit_pct", 3.0)),
        max_positions=int(risk.get("max_positions", 5)),
        universe_stocks=list(universe.get("stocks") or []),
        universe_crypto=list(universe.get("crypto") or []),
        strategies=dict(merged.get("strategies") or {}),
        advisor_enabled=bool(advisor.get("enabled", False)),
        slippage_bps=float(costs.get("slippage_bps", 5.0)),
        crypto_fee_bps=float(costs.get("crypto_fee_bps", 10.0)),
        stock_feed=str(data.get("stock_feed", "iex")),
        schedule=dict(merged.get("schedule") or {}),
        api_key=os.environ.get("ALPACA_API_KEY", ""),
        secret_key=os.environ.get("ALPACA_SECRET_KEY", ""),
        llm_base_url=os.environ.get("LLM_BASE_URL", ""),
        llm_api_key=os.environ.get("LLM_API_KEY", ""),
        llm_model=os.environ.get("LLM_MODEL", ""),
        telegram_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
    )
    return settings


__all__ = ["ConfigError", "Settings", "load_settings"]
