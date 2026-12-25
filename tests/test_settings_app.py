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
    settings["paths"]["logs"] = str(tmp_path / "logs")  # never show the real bot's alerts
    (cfg / "settings.yaml").write_text(config_io.render_settings(settings), encoding="utf-8")
    monkeypatch.setenv("IMBOT_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("IMBOT_ACCOUNTS_DIR", str(tmp_path / "accounts"))  # never the real accounts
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
    monkeypatch.setenv("IMBOT_ACCOUNTS_DIR", str(tmp_path / "accounts"))  # never the real accounts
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
    assert fx["score"]["gst"] == 10  # points of 2026-12-23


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
    by_label(at.slider, "GST verified").set_value(40).run()   # total 130 (GST was 10)
    assert not at.exception, at.exception
    save = next(b for b in at.button if b.label == "Save points")
    assert save.disabled
    assert any("over 100 by 30" in str(w.value) for w in at.warning)
    next(b for b in at.button if b.label == "Scale to 100").click().run()
    total = sum(s.value for s in at.slider if s.label in R.SCORE_LABELS.values())
    assert total == 100
    next(b for b in at.button if b.label == "Save points").click().run()
    assert not at.exception, at.exception
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == [] and R.score_total(rules["flexible"]["score"]) == 100
    assert 30 <= rules["flexible"]["score"]["gst"] <= 31  # 40 of 130, scaled to 100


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
    monkeypatch.setenv("IMBOT_ACCOUNTS_DIR", str(tmp_path / "accounts"))  # never the real accounts
    at = AppTest.from_file(str(ROOT / "settings_app.py"), default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    page = " ".join(str(m.value) for m in at.markdown)
    assert "Not bought: could not click" in page


def test_save_minimum_per_unit(app):
    at, cfg = app
    by_label(at.multiselect, "Allowed quantity units").set_value(["box", "pair", "carton"]).run()
    # Every allowed unit gets its own minimum box at once, before saving.
    assert {"Minimum box", "Minimum pair", "Minimum carton"} <= {n.label for n in at.number_input}
    assert by_label(at.number_input, "Minimum carton").value is None or \
        by_label(at.number_input, "Minimum carton").value >= 0
    by_label(at.number_input, "Minimum box").set_value(10)
    by_label(at.number_input, "Minimum pair").set_value(500)
    by_label(at.number_input, "Minimum carton").set_value(2)
    by_label(at.button, "Save rules").click()
    at.run()
    assert not at.exception, at.exception
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == []
    assert rules["quantity"]["units"] == ["box", "pair", "carton"]
    assert rules["quantity"]["min_per_unit"] == {"box": 10, "pair": 500, "carton": 2}
    # A unit taken out of the list loses its box and its minimum.
    by_label(at.multiselect, "Allowed quantity units").set_value(["box", "pair"]).run()
    assert "Minimum carton" not in {n.label for n in at.number_input}


def test_blank_unit_minimum_uses_general_minimum(app):
    at, cfg = app
    by_label(at.multiselect, "Allowed quantity units").set_value(["box", "carton"]).run()
    by_label(at.number_input, "Minimum quantity").set_value(10)
    by_label(at.number_input, "Minimum carton").set_value(None)
    by_label(at.button, "Save rules").click()
    at.run()
    assert not at.exception, at.exception
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == [] and rules["quantity"]["units"] == ["box", "carton"]
    assert "carton" not in rules["quantity"]["min_per_unit"]  # falls back to 10


def test_save_other_products_and_place_bend(app):
    at, cfg = app
    by_label(at.multiselect, "Other products (counts as one missed check)").set_value(["coated", "mask"])
    by_label(at.number_input, "Excluded place only when order value is at least (₹)").set_value(150000)
    by_label(at.button, "Save rules").click()
    at.run()
    assert not at.exception, at.exception
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == []
    assert rules["product"]["other_products"] == ["coated", "mask"]
    assert rules["flexible"]["location_min_order_value"] == 150000
    labels = {s.label for s in at.slider}
    assert {"Buyer years on IndiaMART", "Requirements posted", "Calls (engagement)",
            "Replies (engagement)"} <= labels


def test_beep_alerts_show_and_dismiss(app):
    from bot import alerts
    at, cfg = app
    path = Path(config_io.load_yaml(cfg / "settings.yaml")["paths"]["logs"]) / alerts.FILE_NAME
    assert not at.error and not at.warning  # no alerts, nothing shown
    alerts.add(path, "restart", "bot program updated; restart to use it")
    alerts.add(path, "chrome", "login page. Fix it in the Chrome window")
    at.run()
    assert "Restart the bot (Chrome is fine)" in [w.title for w in at.warning] or any(
        "restart to use it" in w.value for w in at.warning)
    assert any("login page" in e.value for e in at.error)
    first = alerts.load(path)[0]["id"]
    at.button(key=f"dismiss_main_{first}").click().run()
    assert [a["kind"] for a in alerts.load(path)] == ["chrome"]
    assert not at.warning


def test_refresh_button_shows_a_lead_seen_after_the_page_opened(tmp_path, monkeypatch):
    from bot.parser import Lead
    from bot.store import Store

    db = tmp_path / "leads.db"
    store = Store(db)
    first = Lead(lead_id="201", title="First Nitrile Gloves", text="t", city="Surat", quantity=20, unit="box")
    store.mark_seen(first)
    cfg = tmp_path / "config"
    cfg.mkdir()
    shutil.copy(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml", cfg / "rules.yaml")
    settings = config_io.load_yaml(ROOT / "config" / "settings.yaml")
    settings["paths"]["db"] = str(db)
    (cfg / "settings.yaml").write_text(config_io.render_settings(settings), encoding="utf-8")
    monkeypatch.setenv("IMBOT_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("IMBOT_ACCOUNTS_DIR", str(tmp_path / "accounts"))  # never the real accounts
    at = AppTest.from_file(str(ROOT / "settings_app.py"), default_timeout=30)
    at.run()
    page = lambda: " ".join(str(e.proto) for e in at.main)  # noqa: E731
    assert "First Nitrile Gloves" in page() and "Second Nitrile Gloves" not in page()

    store.mark_seen(Lead(lead_id="202", title="Second Nitrile Gloves", text="t", city="Pune",
                         quantity=20, unit="box"))
    at.run()
    assert "Second Nitrile Gloves" not in page()  # still the 30 s cache
    by_label(at.button, "Refresh").click()
    at.run()
    assert not at.exception, at.exception
    assert "Second Nitrile Gloves" in page()
    assert any("Leads as of" in str(c.value) for c in at.caption)


def test_sold_out_before_seen_shows_in_leads_tab(tmp_path, monkeypatch):
    from bot.parser import Lead
    from bot.store import Store

    db = tmp_path / "leads.db"
    store = Store(db)
    sold = Lead(lead_id="302", title="Nitrile Examination Gloves", text="Sold Out!", city="Bulandshahr",
                quantity=5000, unit="pair", order_value=50000, gst=True, sold_out_on_arrival=True)
    store.mark_seen(sold)
    store.record_capture(sold, "sold_out_before_seen", "already sold out when it reached the list", "match")
    cfg = tmp_path / "config"
    cfg.mkdir()
    shutil.copy(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml", cfg / "rules.yaml")
    settings = config_io.load_yaml(ROOT / "config" / "settings.yaml")
    settings["paths"]["db"] = str(db)
    (cfg / "settings.yaml").write_text(config_io.render_settings(settings), encoding="utf-8")
    monkeypatch.setenv("IMBOT_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("IMBOT_ACCOUNTS_DIR", str(tmp_path / "accounts"))  # never the real accounts
    at = AppTest.from_file(str(ROOT / "settings_app.py"), default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    assert "Sold out before the bot saw it" in " ".join(str(e.proto) for e in at.main)


def test_category_check_box_and_engagement_levels(app):
    at, cfg = app
    assert "Category must have one of" not in {m.label for m in at.multiselect}  # hidden until ticked
    by_label(at.checkbox, "Check IndiaMART category").check().run()
    by_label(at.multiselect, "Category must have one of").set_value(["nitrile"])
    by_label(at.multiselect, "Category must not have").set_value(["surgical"])
    by_label(at.number_input, "Calls: full points from").set_value(40)
    by_label(at.button, "Save rules").click()
    at.run()
    assert not at.exception, at.exception
    rules, errors = R.load(cfg / "rules.yaml")
    assert errors == []
    assert rules["product"]["category_check"] is True
    assert rules["product"]["category_include"] == ["nitrile"]
    assert rules["product"]["category_exclude"] == ["surgical"]
    assert rules["flexible"]["calls_full"] == 40


def test_second_account_picker_and_its_alerts(app):
    from bot import alerts
    at, cfg = app
    acc = Path(cfg).parent / "accounts" / "acc2"
    (acc / "logs").mkdir(parents=True)
    at.run()
    picker = by_label(at.segmented_control, "Account")
    assert picker.value == "main"
    alerts.add(acc / "logs" / alerts.FILE_NAME, "chrome", "login page for acc2")
    at.run()
    assert any("login page for acc2" in e.value for e in at.error)
    a = alerts.load(acc / "logs" / alerts.FILE_NAME)[0]
    at.button(key=f"dismiss_acc2_{a['id']}").click().run()
    assert alerts.load(acc / "logs" / alerts.FILE_NAME) == []
    by_label(at.segmented_control, "Account").set_value("acc2").run()
    assert not at.exception, at.exception
