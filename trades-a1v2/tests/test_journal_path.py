"""The journal path must be overridable, or a container loses its stop book."""

from pathlib import Path

from trades_ai.runner.main import DEFAULT_JOURNAL, journal_path


def test_defaults_to_the_project_root(monkeypatch):
    monkeypatch.delenv("JOURNAL_PATH", raising=False)
    assert journal_path() == DEFAULT_JOURNAL


def test_env_var_overrides_the_default(monkeypatch, tmp_path):
    target = tmp_path / "volume" / "journal.sqlite"
    monkeypatch.setenv("JOURNAL_PATH", str(target))
    assert journal_path() == target


def test_blank_env_var_is_ignored(monkeypatch):
    monkeypatch.setenv("JOURNAL_PATH", "   ")
    assert journal_path() == DEFAULT_JOURNAL


def test_the_override_is_what_the_cli_opens(monkeypatch, tmp_path):
    """Not just the helper: the command has to use it."""
    from trades_ai.runner import main as cli

    target = tmp_path / "journal.sqlite"
    monkeypatch.setenv("JOURNAL_PATH", str(target))

    opened = {}

    class FakeBroker:
        def __init__(self, settings):
            raise RuntimeError("no broker in this test")

    monkeypatch.setattr("trades_ai.broker.alpaca.Broker", FakeBroker)

    # Broker construction fails, which returns 2 before any order is placed,
    # but the journal is opened first.
    assert cli.main(["run", "--once"]) == 2
    assert target.exists(), "the journal should have been created at JOURNAL_PATH"
