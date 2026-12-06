import pytest

from trades_ai.journal.trade_log import Journal
from trades_ai.runner import main as cli


@pytest.fixture
def parser():
    return cli.build_parser()


def test_every_subcommand_accepts_a_config_path(parser):
    cases = {
        "backtest": ["--strategy", "breakout", "--symbol", "SPY"],
        "run": ["--once", "--dry-run"],
        "report": [],
    }
    for command, extra in cases.items():
        args = parser.parse_args([command, *extra, "--config", "some.yaml"])
        assert args.config == "some.yaml"


def test_config_defaults_to_none(parser):
    assert parser.parse_args(["report"]).config is None


def test_report_without_a_broker_says_so(monkeypatch, tmp_path):
    """A report must never invent equity or claim you are flat."""
    monkeypatch.setattr("trades_ai.broker.alpaca.Broker", _UnreachableBroker)
    monkeypatch.setattr(cli, "Journal", lambda *a, **k: Journal(tmp_path / "j.sqlite"))
    monkeypatch.chdir(tmp_path)

    code = cli.main(["report", "--date", "2026-12-06"])

    assert code == 0
    report = (tmp_path / "reports" / "2026-12-06.md").read_text(encoding="utf-8")
    assert "BROKER UNREACHABLE" in report
    assert "Flat." not in report


class _UnreachableBroker:
    def __init__(self, settings):
        raise ConnectionError("api down")
