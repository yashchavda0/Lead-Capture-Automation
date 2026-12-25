"""Flexible leads: strong leads that miss one or two bendable checks (plan of 2026-12-22)."""
import copy
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot import config_io  # noqa: E402
from bot import rules as R  # noqa: E402
from bot.parser import Lead  # noqa: E402
from bot.store import Store  # noqa: E402
from main import pick_backup, slow_day_active  # noqa: E402

# The user's rules on 2026-12-22, flexible on with the planned defaults.
RULES = R.normalize({
    "lead": {"daily_capture_cap": 2, "max_age_minutes": 300},
    "product": {"accept_any": ["nitrile", "powder free"], "must_have_all": ["glove"],
                "reject_if_any": ["latex", "powdered"]},
    "quantity": {"units": ["box", "pack", "pair"], "min": 10},
    "order_value": {"min": 100, "if_missing": "allow_if_quantity", "min_quantity_if_missing": 10},
    "location": {"exclude": ["Delhi", "Haryana"]},
    "buyer": {"require_gst": True},
    "flexible": {"enabled": True},
})


def lead(**kw):
    base = dict(lead_id="1", title="Nitrile Gloves", text="", city="Surat", state="Gujarat", country="India",
                age_minutes=1, quantity=20, unit="box", order_value=5000, gst=True, mobile_verified=True)
    base.update(kw)
    return Lead(**base)


# Leads like the real ones saved on 2026-12-21/22 (only the fields the rules use).
TEGAMEN = lead(title="Tegamen Nitrile Gloves Powder Free", quantity=10, order_value=2200, gst=False,
               member_since="2+ years", member_months=24)
KIMTECH = lead(title="Kimtech Purple Powder Free Nitrile Gloves", quantity=10, unit="box of", order_value=None,
               gst=False, email_verified=True, whatsapp=True, member_months=24)
Q_LOVES = lead(title="Q Loves Gloves Nitrile Blue -large", quantity=None, unit=None, order_value=None,
               email_verified=True, whatsapp=True, member_months=24)
PINK = lead(title="Pink Nitrile Powder Free Gloves", quantity=2, order_value=300, gst=False, age_minutes=7,
            email_verified=True, whatsapp=True, member_months=24, retail_hint=True)
IMPECT = lead(title="Impect Powder Free Nitrile Gloves", quantity=10000, unit="pair", order_value=100000,
              whatsapp=True, member_months=24)


# The same buyer as TEGAMEN, but on IndiaMART 4 years with 20 requirements posted.
TEGAMEN_ACTIVE = lead(title="Tegamen Nitrile Gloves Powder Free", quantity=10, order_value=2200, gst=False,
                      member_since="4+ years", member_months=48, buyer_requirements=20)


# Points of 2026-12-23 (value, quantity and a real buyer count most): small GST-less
# orders from little-known buyers (TEGAMEN, KIMTECH) are no longer strong enough.
@pytest.mark.parametrize("ld, tier, strength", [
    (TEGAMEN, "reject", 47.5), (KIMTECH, "reject", 45), (Q_LOVES, "reject", 35), (PINK, "reject", 21.7),
    (IMPECT, "match", 90), (TEGAMEN_ACTIVE, "flex", 57.5),
])
def test_calibration_leads(ld, tier, strength):
    d = R.evaluate(ld, RULES)
    assert (d.tier, d.strength) == (tier, strength), d.reasons
    assert d.match == (tier in ("match", "flex"))


def test_flex_records_the_missed_check():
    d = R.evaluate(TEGAMEN_ACTIVE, RULES)
    assert d.misses == ["buyer GST not verified"]
    labels = [label for label, _ in d.strength_parts]
    assert "GST verified" not in labels and "Requirements posted (10+ requirements)" in labels


def test_strict_checks_are_never_bent():
    strong = dict(email_verified=True, whatsapp=True, member_months=24, order_value=50000, quantity=100)
    assert R.evaluate(lead(title="Latex Nitrile Gloves", **strong), RULES).tier == "reject"
    assert R.evaluate(lead(title="Vinyl Gloves", **strong), RULES).tier == "reject"
    assert R.evaluate(lead(title="Nitrile Mittens", **strong), RULES).tier == "reject"
    assert R.evaluate(lead(city="Delhi", state="Delhi", **strong), RULES).tier == "reject"


def test_two_misses_need_the_higher_bar():
    two = lead(title="Powder Free Nitrile Gloves", gst=False, unit="piece", order_value=50000,
               email_verified=True, whatsapp=True, member_months=48, buyer_requirements=20)
    d = R.evaluate(two, RULES)  # misses unit + GST; strength fresh 10 + value 25 + words 10 + not retail 10 + member 10 + active 5 = 70
    assert d.tier == "flex" and len(d.misses) == 2 and d.strength >= 70
    weak = lead(gst=False, unit="piece", order_value=500)
    assert R.evaluate(weak, RULES).tier == "reject"


def test_three_misses_rejected_even_if_strong():
    d = R.evaluate(lead(gst=False, unit="piece", age_minutes=400, order_value=99999), RULES)
    assert d.tier == "reject" and "missed 3 checks" in d.reasons[-1]


def test_slow_day_checks_make_a_backup():
    d = R.evaluate(lead(quantity=5, order_value=20000, member_months=48, buyer_requirements=20), RULES)
    assert d.tier == "backup" and not d.match


def test_age_ceiling_is_never_bent():
    rules = copy.deepcopy(RULES)
    assert R.evaluate(lead(age_minutes=400, order_value=50000, email_verified=True), rules).tier == "flex"
    d = R.evaluate(lead(age_minutes=800, order_value=50000, email_verified=True), rules)
    assert d.tier == "reject" and "never bent" in d.reasons[-1]


def test_strict_mode_per_check():
    rules = copy.deepcopy(RULES)
    rules["flexible"]["bend"]["gst"] = "strict"
    d = R.evaluate(TEGAMEN_ACTIVE, rules)
    assert d.tier == "reject" and d.reasons[-1] == "buyer GST not verified"


def test_flexible_off_is_like_before():
    rules = copy.deepcopy(RULES)
    rules["flexible"]["enabled"] = False
    for ld in (TEGAMEN, KIMTECH, Q_LOVES, PINK):
        d = R.evaluate(ld, rules)
        assert d.tier == "reject" and not d.misses
    assert R.evaluate(TEGAMEN, rules).reasons[-1] == "buyer GST not verified"
    assert R.evaluate(IMPECT, rules).tier == "match"


def test_validation_of_flexible_section():
    bad = R.normalize({"flexible": {"bend": {"gst": "sometimes", "colour": "anytime"}, "max_misses": 3,
                                    "min_score_one_miss": 80, "min_score_two_misses": 60,
                                    "score": {"gst": -5}}})
    text = " | ".join(R.validate(bad))
    for part in ["flexible.bend.gst", "flexible.bend.colour", "max_misses", "min_score_two_misses",
                 "flexible.score.gst"]:
        assert part in text, part


def test_flexible_section_round_trip(tmp_path):
    rules = copy.deepcopy(RULES)
    rules["flexible"]["score"]["gst"] = 25
    rules["flexible"]["bend"]["unit"] = "slow_day"
    path = tmp_path / "rules.yaml"
    path.write_text(config_io.render_rules(rules), encoding="utf-8")
    back, errors = R.load(path)
    assert errors == [] and back["flexible"] == rules["flexible"]


def test_live_rules_file_is_valid_and_flexible():
    rules, errors = R.load(ROOT / "config" / "rules.yaml")
    assert errors == []
    assert set(rules["flexible"]["bend"]) == set(R.BENDABLE)


# ---------------------------------------------------------------- slow day
NOW = datetime(2026, 12, 22, 15, 0)
START = datetime(2026, 12, 22, 9, 0)


def test_slow_day_active():
    assert slow_day_active(NOW, 0, 2, None, START, 3)                          # nothing since 09:00
    assert not slow_day_active(NOW, 2, 2, None, START, 3)                      # credits used up
    assert not slow_day_active(NOW, 1, 2, NOW - timedelta(hours=1), START, 3)  # bought 1 h ago
    assert slow_day_active(NOW, 1, 2, NOW - timedelta(hours=4), START, 3)
    assert not slow_day_active(START + timedelta(hours=2), 0, 2, None, START, 3)  # day just started


def test_pick_backup_takes_strongest_on_screen():
    weak = lead(lead_id="11", quantity=5, order_value=20000)
    strong = lead(lead_id="12", quantity=5, order_value=20000, member_months=48, buyer_requirements=20)
    gone = lead(lead_id="13", quantity=5, order_value=90000, email_verified=True, whatsapp=True, member_months=30)
    picked, d = pick_backup([weak, strong], {"11", "12", "13"}, RULES)
    assert picked.lead_id == "12" and d.tier == "backup"
    assert pick_backup([weak], {"12"}, RULES) is None                       # held one not on screen
    aged = lead(lead_id="11", quantity=5, order_value=20000, age_minutes=900)
    assert pick_backup([aged], {"11"}, RULES) is None                       # too old by now


def test_store_held_leads_and_last_buy(tmp_path):
    store = Store(tmp_path / "leads.db")
    held = lead(lead_id="21", quantity=5, order_value=20000, member_months=48, buyer_requirements=20)
    match = lead(lead_id="22")
    for ld in (held, match):
        store.mark_seen(ld)
        store.record_decision(ld, R.evaluate(ld, RULES))
    assert store.held_leads_today() == {"21"}
    assert store.last_capture_at() is None
    store.record_capture(match, "dry_run", "would buy", "match")
    assert store.last_capture_at() is None and store.last_capture_at(include_dry_run=True)
    store.record_capture(held, "captured", "ok", "backup")
    assert store.held_leads_today() == set() and store.last_capture_at()
    assert store.db.execute("SELECT tier FROM captured_leads WHERE lead_id='21'").fetchone()[0] == "backup"


# ---------------------------------------------------------------- reject-word exceptions
def test_latex_free_is_not_latex():
    rules = copy.deepcopy(RULES)
    rules["product"]["reject_unless_part_of"] = ["latex free"]
    for title in ["Latex Free Nitrile Gloves", "Latex-free Nitrile Gloves", "LATEXFREE nitrile gloves"]:
        d = R.evaluate(lead(title=title), rules)
        assert not any("reject word" in x for x in d.reasons), (title, d.reasons)
    for title in ["Latex Nitrile Gloves", "Latex Examination Gloves, latex free packing"]:
        assert R.evaluate(lead(title=title), rules).reasons[-1] == "reject word: latex", title
    # without the exception the old behaviour stays
    assert R.evaluate(lead(title="Latex Free Nitrile Gloves"), RULES).reasons[-1] == "reject word: latex"


def test_exception_round_trip_and_live_file(tmp_path):
    rules = copy.deepcopy(RULES)
    rules["product"]["reject_unless_part_of"] = ["latex free"]
    path = tmp_path / "rules.yaml"
    path.write_text(config_io.render_rules(rules), encoding="utf-8")
    back, errors = R.load(path)
    assert errors == [] and back["product"]["reject_unless_part_of"] == ["latex free"]
    assert R.validate(R.normalize({"product": {"reject_unless_part_of": "latex free"}}))  # must be a list
    live, errors = R.load(ROOT / "config" / "rules.yaml")
    assert errors == [] and "Ghaziabad" in live["location"]["exclude"]


# ---------------------------------------------------------------- strength points
def test_default_points_add_up_to_100():
    assert R.score_total(R.DEFAULTS["flexible"]["score"]) == 100
    live, _ = R.load(ROOT / "config" / "rules.yaml")
    assert R.score_total(live["flexible"]["score"]) == 100


def test_steps_give_part_of_the_points():
    rules = copy.deepcopy(RULES)
    w = rules["flexible"]["score"]
    w.update({k: 0 for k in w})
    w.update({"fresh": 30, "value": 40, "qty": 30})
    def pts(**kw):
        return R.strength(lead(gst=False, mobile_verified=False, **kw), rules)[0]
    assert pts(age_minutes=3, order_value=None, quantity=None) == 30
    assert pts(age_minutes=20, order_value=None, quantity=None) == 20
    assert pts(age_minutes=100, order_value=None, quantity=None) == 10
    assert pts(age_minutes=500, order_value=6000, quantity=None) == 10      # 1/4 of 40
    assert pts(age_minutes=500, order_value=1500, quantity=20) == 4 + 15    # 1/10 of 40, half of 30
    assert pts(age_minutes=500, order_value=25000, quantity=50) == 30 + 30  # 3/4 of 40, full 30


def test_old_points_layout_still_reads():
    old = {"flexible": {"score": {"gst": 20, "fresh_5min": 15, "fresh_30min": 10, "fresh_2h": 5,
                                  "value_10k": 20, "value_5k": 10, "value_1k": 5, "qty_50": 10, "qty_10": 5}}}
    rules = R.normalize(old)
    assert R.validate(rules) == []
    s = rules["flexible"]["score"]
    assert (s["fresh"], s["value"], s["qty"]) == (15, 20, 10) and "fresh_30min" not in s


# Minimum quantity per unit (plan of 2026-12-23): 10 box is fine, pairs need 500.
UNIT_RULES = R.normalize({**copy.deepcopy(RULES), "quantity": {"units": ["box", "pack", "pair"], "min": 10,
                                                               "min_per_unit": {"pair": 500}}})


def test_box_uses_general_minimum():
    d = R.evaluate(lead(quantity=10, unit="box"), UNIT_RULES)
    assert d.tier == "match", d.reasons


def test_ten_pairs_is_too_small():
    d = R.evaluate(lead(quantity=10, unit="pair", gst=False), UNIT_RULES)
    assert d.tier != "match"
    assert any("quantity 10 pair < 500 pair" in r for r in d.reasons)


def test_pairs_plural_and_enough():
    assert R.evaluate(lead(quantity=600, unit="Pairs"), UNIT_RULES).tier == "match"
    assert R.evaluate(lead(quantity=499, unit="Pairs"), UNIT_RULES).tier != "match"


def test_no_order_value_uses_unit_minimum():
    d = R.evaluate(lead(quantity=50, unit="pair", order_value=None), UNIT_RULES)
    assert d.tier != "match" and any("< 500" in r for r in d.reasons)
    d = R.evaluate(lead(quantity=50, unit="box", order_value=None), UNIT_RULES)
    assert d.tier == "match", d.reasons


def test_big_quantity_points_follow_unit_minimum():
    def qty_points(ld):
        return sum(p for label, p in R.strength(ld, UNIT_RULES)[1] if label.startswith("Big quantity"))
    w = UNIT_RULES["flexible"]["score"]["qty"]
    assert qty_points(lead(quantity=600, unit="pair")) == w / 2
    assert qty_points(lead(quantity=2500, unit="pair")) == w
    assert qty_points(lead(quantity=100, unit="pair")) == 0
    assert qty_points(lead(quantity=50, unit="box")) == w  # box unchanged: full at 50
    assert qty_points(lead(quantity=10, unit="box")) == w / 2


def test_min_per_unit_file_checks():
    assert R.validate(R.normalize({"quantity": {"min_per_unit": {"pair": 500}}})) == []
    errs = R.validate(R.normalize({"quantity": {"min_per_unit": {"pair": "lots"}}}))
    assert errs and "min_per_unit.pair" in errs[0]
    assert R.validate(R.normalize({"quantity": {"min_per_unit": {"pair": -1}}}))
    old = R.normalize({"quantity": {"units": ["box"], "min": 10}})  # old file without the key
    assert old["quantity"]["min_per_unit"] == {} and R.validate(old) == []


def test_min_per_unit_written_and_read_back(tmp_path):
    f = tmp_path / "rules.yaml"
    f.write_text(config_io.render_rules(UNIT_RULES), encoding="utf-8")
    rules, errors = R.load(f)
    assert errors == [] and rules["quantity"]["min_per_unit"] == {"pair": 500}


# Points of 2026-12-23 and the two new bendable checks.
def test_new_points_add_up_to_100():
    assert R.score_total(R.DEFAULTS["flexible"]["score"]) == 100
    live, _ = R.load(ROOT / "config" / "rules.yaml")
    assert R.score_total(live["flexible"]["score"]) == 100


def test_member_and_active_buyer_steps():
    def parts(**kw):
        return dict(R.strength(lead(**kw), RULES)[1])
    assert parts(member_months=48)["Buyer years on IndiaMART (3+ years)"] == 10
    assert parts(member_months=14)["Buyer years on IndiaMART (1+ year)"] == 5
    assert not any(k.startswith("Buyer years") for k in parts(member_months=6))
    assert parts(buyer_requirements=348)["Requirements posted (10+ requirements)"] == 5
    assert parts(buyer_requirements=4)["Requirements posted (3+ requirements)"] == 2.5
    assert not any(k.startswith("Requirements posted") for k in parts(buyer_requirements=1))


def test_value_steps():
    v = lambda x: dict(R.strength(lead(order_value=x), RULES)[1])  # noqa: E731
    assert v(60000)["Big order value (Rs 50,000+)"] == 25
    assert v(25000)["Big order value (Rs 20,000+)"] == 18.8
    assert v(1000)["Big order value (Rs 1,000+)"] == 2.5


def test_old_member_1y_key_is_read_as_member():
    rules = R.normalize({"flexible": {"score": {"member_1y": 7}}})
    assert rules["flexible"]["score"]["member"] == 7 and "member_1y" not in rules["flexible"]["score"]
    assert R.validate(rules) == []


OTHER = R.normalize({**copy.deepcopy(RULES), "product": {**RULES["product"], "other_products": ["coated", "mask"]}})
STRONG = dict(order_value=60000, quantity=100, member_months=48, buyer_requirements=20)


def test_other_product_is_one_miss():
    d = R.evaluate(lead(title="Nitrile Coated Safety Gloves", **STRONG), OTHER)
    assert d.tier == "flex" and d.misses == ["other product: coated"]
    weak = R.evaluate(lead(title="Nitrile Coated Safety Gloves", order_value=500), OTHER)
    assert weak.tier == "reject"
    assert R.evaluate(lead(title="Nitrile Gloves", **STRONG), OTHER).tier == "match"


def test_other_product_rejected_when_flexible_off_or_strict():
    off = copy.deepcopy(OTHER)
    off["flexible"]["enabled"] = False
    assert R.evaluate(lead(title="Nitrile Gloves and Face Mask", **STRONG), off).tier == "reject"
    strict = copy.deepcopy(OTHER)
    strict["flexible"]["bend"]["other_product"] = "strict"
    d = R.evaluate(lead(title="Nitrile Gloves and Face Mask", **STRONG), strict)
    assert d.tier == "reject" and d.reasons[-1] == "other product: mask"


def test_excluded_place_bent_only_for_a_really_big_order():
    big = R.evaluate(lead(city="Delhi", state="Delhi", order_value=120000, quantity=100,
                          member_months=48, buyer_requirements=20), RULES)
    assert big.tier == "flex" and big.misses[0].startswith("excluded location: Delhi")
    mid = R.evaluate(lead(city="Delhi", state="Delhi", order_value=50000, quantity=100,
                          member_months=48, buyer_requirements=20), RULES)
    assert mid.tier == "reject" and mid.reasons[-1] == "excluded location: Delhi"
    strict = copy.deepcopy(RULES)
    strict["flexible"]["bend"]["location"] = "strict"
    assert R.evaluate(lead(city="Delhi", state="Delhi", order_value=120000), strict).tier == "reject"
    never = copy.deepcopy(RULES)
    never["flexible"]["location_min_order_value"] = None
    assert R.evaluate(lead(city="Delhi", state="Delhi", order_value=900000), never).tier == "reject"


def test_new_keys_written_and_read_back(tmp_path):
    rules = copy.deepcopy(OTHER)
    rules["flexible"]["location_min_order_value"] = 150000
    f = tmp_path / "rules.yaml"
    f.write_text(config_io.render_rules(rules), encoding="utf-8")
    back, errors = R.load(f)
    assert errors == []
    assert back["product"]["other_products"] == ["coated", "mask"]
    assert back["flexible"]["location_min_order_value"] == 150000
    assert back["flexible"]["bend"]["location"] == "anytime"


# ---------------------------------------------------------------- category words, engagement (2026-12-25)
def test_engagement_parsed_from_card_text_and_json():
    from bot.parser import apply_json, parse_engagement
    e = "Requirements: 83|Calls: 81|Replies: 7"
    assert [parse_engagement(e, k) for k in ("Requirements", "Calls", "Replies")] == [83, 81, 7]
    assert parse_engagement("Requirements: 5|Replies: 2", "Calls") is None  # some buyers show no Calls
    ld = Lead(lead_id="1", title="t", text="")
    apply_json(ld, {"eto_ofr_buyer_tot_unq_calls_cnt": "12", "eto_ofr_buyer_reply_cnt": 4})
    assert (ld.buyer_calls, ld.buyer_replies) == (12, 4)


def test_calls_and_replies_points_follow_levels():
    rules = copy.deepcopy(RULES)
    rules["flexible"]["score"].update({"buyer_calls": 10, "buyer_replies": 10})
    parts = lambda **kw: dict(R.strength(lead(**kw), rules)[1])  # noqa: E731
    p = parts(buyer_calls=81, buyer_replies=7)
    assert p["Calls (engagement) (20+ calls)"] == 10 and p["Replies (engagement) (5+ replies)"] == 5
    none = parts()  # no engagement row: no points, and not rejected
    assert not any("engagement" in k for k in none)
    assert R.evaluate(lead(), rules).tier == "match"


def test_engagement_levels_validated_and_written(tmp_path):
    bad = R.normalize({"flexible": {"calls_full": 5, "calls_half": 20}})
    assert any("calls_half" in e for e in R.validate(bad))
    rules = copy.deepcopy(RULES)
    rules["flexible"]["replies_full"] = 50
    f = tmp_path / "rules.yaml"
    f.write_text(config_io.render_rules(rules), encoding="utf-8")
    back, errors = R.load(f)
    assert errors == [] and back["flexible"]["replies_full"] == 50


CAT = R.normalize({**copy.deepcopy(RULES), "product": {**RULES["product"], "category_check": True,
                                                       "category_include": ["nitrile"],
                                                       "category_exclude": ["surgical"]}})


def test_category_words_checked_in_category_only():
    ok = lead(title="Nitrile Gloves", category="Disposable Gloves > Powder Free Nitrile Gloves")
    assert R.evaluate(ok, CAT).tier == "match"
    wrong = lead(title="Nitrile Gloves", category="Disposable Gloves > Examination Gloves")
    d = R.evaluate(wrong, CAT)
    assert d.tier == "reject" and d.reasons[-1].startswith("category has none of: nitrile")
    excl = lead(title="Nitrile Gloves", category="Surgical Gloves > Nitrile Surgical Gloves")
    assert R.evaluate(excl, CAT).reasons[-1] == "category word: surgical"
    # title words do not count for the category check
    assert R.evaluate(lead(title="Surgical Nitrile Gloves", category="Disposable Gloves > Nitrile Gloves"),
                      CAT).tier == "match"


def test_category_check_off_by_default_and_when_unticked():
    off = copy.deepcopy(CAT)
    off["product"]["category_check"] = False
    wrong = lead(title="Nitrile Gloves", category="Surgical Gloves")
    assert R.evaluate(wrong, off).tier == "match"
    assert R.DEFAULTS["product"]["category_check"] is False


def test_category_words_written_and_read_back(tmp_path):
    f = tmp_path / "rules.yaml"
    f.write_text(config_io.render_rules(CAT), encoding="utf-8")
    back, errors = R.load(f)
    assert errors == []
    assert (back["product"]["category_check"], back["product"]["category_include"],
            back["product"]["category_exclude"]) == (True, ["nitrile"], ["surgical"])
