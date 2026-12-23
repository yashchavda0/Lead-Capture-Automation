"""Settings page: loads, saves valid rules/settings, refuses bad input. Runs on a copy of config/."""
import shutil
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot import config_io  # noqa: E402
from bot import rules as R  # noqa: E402


def by_label(elements, label):
    return next(e for e in elements if e.label == label)


@pytest.fixture()
def app(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    shutil.copy(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml", cfg / "rules.yaml")
    settings = config_io.load_yaml(ROOT / "config" / "settings.yaml")
    settings["paths"]["db"] = str(tmp_path / "none.db")
    (cfg / "settings.yaml").write_text(config_io.render_settings(settings), encoding="utf-8")
    monkeypatch.setenv("IMBOT_CONFIG_DIR", str(cfg))
    at = AppTest.from_file(str(ROOT / "settings_app.py"), default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    return at, cfg


def test_page_loads_with_current_values(app):
    at, _ = app
    assert at.title[0].value == "IndiaMART lead bot"
    assert by_label(at.multiselect, "At least one of these must appear").value == ["nitrile", "powder free"]
    assert by_label(at.toggle, "GST verified").value is True


def test_save_rules(app):
    at, cfg = app
    by_label(at.number_input, "Leads to buy per day").set_value(5)
    by_label(at.multiselect, "Allowed quantity units").set_value(["box", "pack", "pair"])
    by_label(at.toggle, "GST verified").set_value(False)
    by_label(at.button, "Save rules").click()
    at.run()
    assert not at.exception, at.exception
    assert any("Rules saved" in str(s.proto) for s in at.success)
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == []
    assert rules["lead"]["daily_capture_cap"] == 5
    assert rules["quantity"]["units"] == ["box", "pack", "pair"]
    assert rules["buyer"]["require_gst"] is False
    assert rules["product"]["reject_if_any"] == ["latex", "examination", "powdered"]  # untouched


def test_save_settings_and_bad_hours(app):
    at, cfg = app
    by_label(at.toggle, "Test mode: never buy, only log decisions").set_value(False)
    by_label(at.slider, "Wait between two checks of the lead list (seconds, random in this range)").set_value((8, 20))
    by_label(at.button, "Save bot settings").click()
    at.run()
    assert not at.exception, at.exception
    s = config_io.load_yaml(cfg / "settings.yaml")
    assert s["dry_run"] is False and s["refresh_seconds"] == {"min": 8, "max": 20}

    from datetime import time
    by_label(at.time_input, "Start").set_value(time(21, 0))
    by_label(at.button, "Save bot settings").click()
    at.run()
    assert any("End time must be after start time" in e.value for e in at.error)
    assert config_io.load_yaml(cfg / "settings.yaml")["active_hours"]["start"] == "09:00"


def test_leads_tab_shows_bought_and_rejected_details(tmp_path, monkeypatch):
    """Fake DB with one bought lead and one rejected lead: both show with details."""
    import json
    from dataclasses import asdict

    from bot.parser import Lead
    from bot.store import Store

    db = tmp_path / "leads.db"
    store = Store(db)
    good = Lead(lead_id="101", title="Powder Free Nitrile Gloves", text="card text 101", city="Surat",
                state="Gujarat", quantity=20, unit="box", order_value=5000, gst=True,
                fields={"Quantity": "20 Box"}, buyer_fields={"Buys": "Gloves"})
    bad = Lead(lead_id="102", title="Latex Examination Gloves", text="card text 102", city="Pune",
               quantity=5, unit="box", order_value=2000)
    rules, _ = R.load(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml")
    rules["lead"]["max_age_minutes"] = None
    for lead in (good, bad):
        store.mark_seen(lead)
        store.record_decision(lead, R.evaluate(lead, rules))
    store.record_capture(good, "captured", "contact: 98765 43210; reply sent")
    assert json.loads(store.db.execute("SELECT lead_json FROM seen_leads WHERE lead_id='101'").fetchone()[0])
    store.db.close()

    cfg = tmp_path / "config"
    cfg.mkdir()
    shutil.copy(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml", cfg / "rules.yaml")
    settings = config_io.load_yaml(ROOT / "config" / "settings.yaml")
    settings["paths"]["db"] = str(db)
    (cfg / "settings.yaml").write_text(config_io.render_settings(settings), encoding="utf-8")
    monkeypatch.setenv("IMBOT_CONFIG_DIR", str(cfg))
    at = AppTest.from_file(str(ROOT / "settings_app.py"), default_timeout=30)
    at.run()
    assert not at.exception, at.exception

    page = " ".join(str(m.value) for m in at.markdown)
    assert "Bought" in page and "Rejected" in page
    assert any("reply sent" in str(x.value) for x in at.text)  # buy result in the table
    assert "Location" not in page  # details stay hidden until a View button is pressed
    view = next(b for b in at.button if b.key == "view_102")
    view.click().run()
    assert not at.exception, at.exception
    page = " ".join(str(m.value) for m in at.markdown)
    assert "Pune" in page  # rejected lead's details now shown
    assert "reject word: latex" in page


def test_save_flexible_section(app):
    at, cfg = app
    by_label(at.toggle, "Buy strong leads that miss some checks").set_value(True)
    by_label(at.number_input, "Strength needed with 1 miss").set_value(50)
    by_label(at.segmented_control, "Buyer gst verified").set_value("slow_day")
    by_label(at.button, "Save rules").click()
    at.run()
    assert not at.exception, at.exception
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == []
    fx = rules["flexible"]
    assert fx["enabled"] is True and fx["min_score_one_miss"] == 50
    assert fx["bend"]["gst"] == "slow_day" and fx["bend"]["unit"] == "anytime"
    assert fx["score"]["gst"] == 20


def test_save_reject_exception(app):
    at, cfg = app
    by_label(at.multiselect, "Not a reject word when part of").set_value(["latex free"])
    by_label(at.button, "Save rules").click()
    at.run()
    assert not at.exception, at.exception
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == [] and rules["product"]["reject_unless_part_of"] == ["latex free"]


def test_strength_points_total_scale_and_save(app):
    at, cfg = app
    by_label(at.slider, "GST verified").set_value(40).run()   # total 120
    assert not at.exception, at.exception
    save = next(b for b in at.button if b.label == "Save points")
    assert save.disabled
    assert any("over 100 by 20" in str(w.value) for w in at.warning)
    next(b for b in at.button if b.label == "Scale to 100").click().run()
    total = sum(s.value for s in at.slider if s.label in R.SCORE_LABELS.values())
    assert total == 100
    next(b for b in at.button if b.label == "Save points").click().run()
    assert not at.exception, at.exception
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == [] and R.score_total(rules["flexible"]["score"]) == 100
    assert 33 <= rules["flexible"]["score"]["gst"] <= 34  # 40 of 120, scaled to 100


def test_not_bought_reason_shows_in_leads_tab(tmp_path, monkeypatch):
    from bot.parser import Lead
    from bot.store import Store
    db = tmp_path / "leads.db"
    store = Store(db)
    ld = Lead(lead_id="41", title="Powder Free Nitrile Gloves", text="", city="Agra", quantity=20, unit="box",
              order_value=10000, gst=True, age_minutes=1)
    store.mark_seen(ld)
    rules, _ = R.load(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml")
    store.record_decision(ld, R.evaluate(ld, rules))
    store.record_capture(ld, "not_clicked", "could not click Contact Buyer Now: Timeout (3 tries)", "match")
    store.db.close()
    cfg = tmp_path / "config"
    cfg.mkdir()
    shutil.copy(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml", cfg / "rules.yaml")
    settings = config_io.load_yaml(ROOT / "config" / "settings.yaml")
    settings["paths"]["db"] = str(db)
    (cfg / "settings.yaml").write_text(config_io.render_settings(settings), encoding="utf-8")
    monkeypatch.setenv("IMBOT_CONFIG_DIR", str(cfg))
    at = AppTest.from_file(str(ROOT / "settings_app.py"), default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    page = " ".join(str(m.value) for m in at.markdown)
    assert "Not bought: could not click" in page


def test_save_minimum_per_unit(app):
    at, cfg = app
    by_label(at.multiselect, "Allowed quantity units").set_value(["box", "pack", "pair"])
    by_label(at.button, "Save rules").click()
    at.run()
    assert any("Rules saved" in str(s.proto) for s in at.success)
    by_label(at.number_input, "Minimum pair").set_value(500)
    by_label(at.button, "Save rules").click()
    at.run()
    assert not at.exception, at.exception
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == []
    assert rules["quantity"]["min_per_unit"] == {"pair": 500}
    assert by_label(at.number_input, "Minimum box").value is None  # blank = general minimum
