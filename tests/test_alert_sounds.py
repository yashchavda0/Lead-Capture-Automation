"""Chrome problems and restart/rules alerts must sound different."""
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot import guard  # noqa: E402


def _beeps(monkeypatch, kind=None):
    calls = []
    monkeypatch.setitem(sys.modules, "winsound",
                        types.SimpleNamespace(Beep=lambda f, ms: calls.append((f, ms))))
    monkeypatch.setattr(guard.time, "sleep", lambda s: None)
    if kind is None:
        guard.alert("x")
    else:
        guard.alert("x", kind=kind)
    return calls


def test_chrome_alert_is_three_high_beeps(monkeypatch):
    assert _beeps(monkeypatch) == [(1200, 400)] * 3


def test_restart_and_rules_alerts_are_two_low_beeps(monkeypatch, caplog):
    assert _beeps(monkeypatch, "restart") == [(600, 700)] * 2
    assert _beeps(monkeypatch, "rules") == [(600, 700)] * 2
    assert "Chrome is fine" in caplog.text


def test_alert_is_saved_for_settings_app_and_repeat_counted(monkeypatch, tmp_path):
    from bot import alerts
    monkeypatch.setattr(guard, "ALERTS_PATH", tmp_path / "alerts.json")
    _beeps(monkeypatch, "restart")
    _beeps(monkeypatch, "restart")
    saved = alerts.load(tmp_path / "alerts.json")
    assert len(saved) == 1 and saved[0]["kind"] == "restart" and saved[0]["count"] == 2
    alerts.remove(tmp_path / "alerts.json", kinds={"restart"})
    assert alerts.load(tmp_path / "alerts.json") == []


def test_no_alert_file_when_path_not_set(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "ALERTS_PATH", None)
    _beeps(monkeypatch)
    assert not list(tmp_path.iterdir())
