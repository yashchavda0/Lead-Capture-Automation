"""User rules (2026-12-22) in the new rules.yaml layout, plus validation."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot import rules as R  # noqa: E402
from bot.parser import Lead  # noqa: E402


def mk(title="Blue Nitrile Gloves", category="Disposable Gloves > Nitrile Gloves", fields=None,
       qty=20, unit="box", value=2000, gst=True, age=5) -> Lead:
    fields = fields if fields is not None else {"Material": "Nitrile", "Color": "Blue"}
    return Lead(lead_id="1", title=title, text=title, category=category, fields=fields,
                quantity=qty, unit=unit, order_value=value, gst=gst, age_minutes=age,
                city="Pune", state="Maharashtra", country="India")


def user_rules():
    rules, errors = R.load(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml")
    assert errors == [], errors
    return rules


def check(lead, rules=None):
    return R.evaluate(lead, rules or user_rules())


def test_config_file_is_valid():
    rules = user_rules()
    assert rules["product"]["accept_any"] == ["nitrile", "powder free"]
    assert rules["order_value"]["if_missing"] == "allow_if_quantity"


def test_nitrile_or_powder_free_is_enough():
    assert check(mk()).match                                     # nitrile only
    pf = mk(title="Vinyl Powder-free Gloves", category="Disposable Gloves", fields={"Material": "Vinyl"})
    assert check(pf).match                                       # powder free only
    d = check(mk(title="Vinyl Gloves", category="Disposable Gloves", fields={"Material": "Vinyl"}))
    assert not d.match and "none of the product words" in d.reasons[-1]


def test_reject_words_everywhere_including_category():
    d = check(mk(title="Latex Examination Powder Free Gloves"))
    assert not d.match and "reject word: latex" in d.reasons[-1]
    d = check(mk(category="Disposable Gloves > Powder Free Examination Gloves"))
    assert not d.match and "examination" in d.reasons[-1]
    d = check(mk(fields={"Material": "Nitrile", "Powder Type": "Powdered"}))
    assert not d.match and "powdered" in d.reasons[-1]


def test_colour_ignored():
    assert check(mk(fields={"Material": "Nitrile", "Color": "Black"})).match


def test_units_box_or_pack():
    assert check(mk(unit="pack")).match
    assert check(mk(unit="packet")).match
    assert check(mk(unit="boxes")).match
    d = check(mk(qty=100, unit="pair"))
    assert not d.match and "unit 'pair'" in d.reasons[-1]


def test_order_value():
    assert check(mk(value=1000)).match                           # "Rs. 1,000 to 3,000" lower end
    d = check(mk(value=400))
    assert not d.match and "order value 400 < 1,000" in d.reasons[-1]


def test_missing_value_uses_quantity():
    assert check(mk(value=None, qty=10, unit="box")).match
    d = check(mk(value=None, qty=2, unit="box"))
    assert not d.match and "quantity 2" in d.reasons[-1]
    d = check(mk(value=None, qty=None, unit=None))
    assert not d.match and "not shown" in d.reasons[-1]


def test_gst_required():
    d = check(mk(gst=False))
    assert not d.match and "GST" in d.reasons[-1]


def test_glove_required():
    d = check(mk(title="Nitrile Sheet", category="Rubber Sheets", fields={}))
    assert not d.match and "missing word: glove" in d.reasons[-1]


def test_check_in_title_only_ignores_category():
    rules = user_rules()
    rules["product"]["check_in"] = ["title", "details"]
    assert check(mk(category="Disposable Gloves > Powder Free Examination Gloves"), rules).match


def test_validation_messages():
    errs = R.validate(R.normalize({
        "lead": {"daily_cap": 2},
        "product": {"accept_any": "nitrile", "check_in": ["titel"]},
        "order_value": {"min": "1000", "if_missing": "maybe"},
        "buyer": {"require_gst": "yes"},
        "extra": {},
    }))
    text = " | ".join(errs)
    assert "unknown setting 'lead.daily_cap'" in text
    assert "'product.accept_any' must be a list" in text
    assert "'order_value.min' must be a number" in text
    assert "'order_value.if_missing' must be one of" in text
    assert "'buyer.require_gst' must be true or false" in text
    assert "unknown section 'extra'" in text
    assert "check_in" in text


def test_load_reports_broken_file(tmp_path):
    f = tmp_path / "rules.yaml"
    f.write_text("lead:\n  daily_capture_cap: [\n", encoding="utf-8")
    rules, errors = R.load(f)
    assert errors and "cannot be read" in errors[0]


def test_live_rules_file_is_valid():
    """The user's own config/rules.yaml must always load without errors."""
    _, errors = R.load(ROOT / "config" / "rules.yaml")
    assert errors == [], errors


def test_settings_page_writes_files_that_read_back_the_same(tmp_path):
    from bot import config_io
    rules, _ = R.load(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml")
    rules["product"]["accept_any"] = ["nitrile", "powder free", "vinyl: clear"]  # odd text needs quoting
    out = tmp_path / "rules.yaml"
    config_io.write_atomic(out, config_io.render_rules(rules))
    again, errors = R.load(out)
    assert errors == [] and again == rules

    settings = config_io.load_yaml(ROOT / "config" / "settings.yaml")
    out = tmp_path / "settings.yaml"
    config_io.write_atomic(out, config_io.render_settings(settings))
    assert config_io.load_yaml(out) == settings
