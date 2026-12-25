"""rules.yaml is re-read when saved; a broken edit keeps the old rules."""
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import main  # noqa: E402


def _save(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    t = time.time() + 5  # make sure the modified time changes
    os.utime(path, (t, t))


def test_recheck_prints_decisions(tmp_path, monkeypatch, capsys):
    from bot.parser import Lead
    from bot.store import Store
    db = tmp_path / "leads.db"
    store = Store(db)
    store.mark_seen(Lead(lead_id="1", title="Blue Nitrile Gloves", text="", category="Gloves",
                         quantity=20, unit="box", order_value=20000, gst=True, age_minutes=3))
    store.mark_seen(Lead(lead_id="2", title="Latex Gloves", text="", category="Gloves", gst=True))
    monkeypatch.setattr(main, "load_yaml", lambda name: {"paths": {"db": str(db)}})
    main.recheck()
    out = capsys.readouterr().out
    assert "MATCH  Blue Nitrile Gloves" in out
    assert "reject Latex Gloves" in out and "reject word: latex" in out
    assert "Of 2 leads seen today: 1 match" in out


def test_reload_and_bad_edit(tmp_path, monkeypatch):
    monkeypatch.setattr(main.guard, "alert", lambda msg, kind="chrome": None)
    f = tmp_path / "rules.yaml"
    shutil.copy(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml", f)
    rf = main.RulesFile(f)
    assert rf.rules["lead"]["daily_capture_cap"] == 2

    _save(f, f.read_text(encoding="utf-8").replace("daily_capture_cap: 2", "daily_capture_cap: 5"))
    rf.reload_if_changed()
    assert rf.rules["lead"]["daily_capture_cap"] == 5

    _save(f, f.read_text(encoding="utf-8").replace("if_missing: allow_if_quantity", "if_missing: maybe"))
    rf.reload_if_changed()
    assert rf.rules["lead"]["daily_capture_cap"] == 5          # old rules kept
    assert rf.rules["order_value"]["if_missing"] == "allow_if_quantity"


def _bad_reload(tmp_path, monkeypatch, caplog, started: float, now: float):
    alerts = []
    monkeypatch.setattr(main.guard, "alert", lambda msg, kind="chrome": alerts.append((msg, kind)))
    monkeypatch.setattr(main, "STARTED_CODE_STAMP", started)
    monkeypatch.setattr(main, "code_stamp", lambda: now)
    f = tmp_path / "rules.yaml"
    shutil.copy(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml", f)
    rf = main.RulesFile(f)
    _save(f, f.read_text(encoding="utf-8") + "\nnew_section_from_newer_program:\n  x: 1\n")
    with caplog.at_level("ERROR"):
        rf.reload_if_changed()
    assert rf.rules["lead"]["daily_capture_cap"] == 2  # old rules kept either way
    return caplog.text, alerts


def test_reload_error_after_program_update_says_restart(tmp_path, monkeypatch, caplog):
    text, alerts = _bad_reload(tmp_path, monkeypatch, caplog, started=100.0, now=200.0)
    assert "Restart the bot" in text and "NOT reloaded" not in text
    assert alerts == [("restart the bot to use the updated program", "restart")]


def test_reload_error_without_update_is_a_mistake(tmp_path, monkeypatch, caplog):
    text, alerts = _bad_reload(tmp_path, monkeypatch, caplog, started=200.0, now=200.0)
    assert "NOT reloaded" in text and "new_section_from_newer_program" in text
    assert alerts == [("rules.yaml has a mistake", "rules")]


def test_code_stamp_is_latest_program_file():
    newest = max(p.stat().st_mtime for p in [ROOT / "main.py", *(ROOT / "bot").glob("*.py")])
    assert main.code_stamp() == newest
