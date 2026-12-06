import pytest

from trades_ai.config import ConfigError, load_settings


def test_load_settings_defaults(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("mode: paper\nequity: 100000\n")
    s = load_settings(p)
    assert s.mode == "paper"
    assert s.equity == 100000
    assert s.risk_per_trade_pct == 1.0
    assert s.daily_loss_limit_pct == 3.0
    assert s.max_positions == 5


def test_env_overrides_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "k")
    p = tmp_path / "settings.yaml"
    p.write_text("mode: paper\nequity: 100000\n")
    s = load_settings(p)
    assert s.api_key == "k"


def test_invalid_mode_raises(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("mode: yolo\n")
    with pytest.raises(ConfigError):
        load_settings(p)
