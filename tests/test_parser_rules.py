import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot.parser import (apply_json, parse_age_minutes, parse_card, parse_member_months,  # noqa: E402
                        parse_money, parse_quantity)
from bot.rules import evaluate  # noqa: E402

# Shape of one SCAN_JS item, copied from the real page (2026-12-21).
RAW = {
    "idx": 0,
    "lead_id": "156592602146",
    "title": "Latex Examination Hand Gloves",
    "location": ["Jaipur", "Rajasthan"],
    "category": ["Disposable Gloves", "Examination Gloves"],
    "rows": [
        ["Quantity", ": 5000 Box", ""], ["Material", ": Latex", ""], ["Size", ": Medium", ""],
        ["Buyer Filled Details", ": Box", ""], ["Order Value", ": Rs. 7.5 - 9 Lakh", ""],
        ["Probable Requirement Type", ": Business Use", ""],
        ["Buys", ": Gauze Swab, Absorbent Gauze", ""], ["Business type", ": Wholesaler", ""],
    ],
    "tips": ["Mobile Number Available", "Email ID Available", "WhatsApp Available"],
    "text": "Latex Examination Hand Gloves\nJaipur,\nRajasthan\n6 mins ago\nBuyer Details\n"
            "Member since 10+ years\nGST Verified\nBuys\n:\nGauze Swab, Absorbent Gauze\nContact Buyer Now",
}
JSON = {"ETO_OFR_ID": "156592602146", "ETO_OFR_BUYER_IS_MOB_VERF": "1", "ETO_OFR_EMAIL_VERIFIED": "1",
        "ETO_OFR_BUYER_IS_GST_VERF": "1", "GLUSR_CITY": "Jaipur", "GLUSR_STATE": "Rajasthan",
        "GLUSR_COUNTRY": "India", "GL_BIZ_TYPE": "Wholesaler", "GLUSR_USR_MEMBERSINCE": "10+ years"}

RULES = {
    "max_lead_age_minutes": 30,
    "keywords": {"include_any": ["latex", "nitrile"], "require_all": [], "exclude": ["sample"]},
    "quantity": {"min": 100, "max": None, "units": ["box", "pair"]},
    "min_order_value": 100000,
    "location": {"countries": ["India"], "states": [], "cities": [], "exclude": ["Kerala"]},
    "buyer": {"require_mobile_verified": True, "require_gst": True, "skip_retail_leads": True,
              "min_member_months": 12, "business_types": ["Wholesaler", "Manufacturer"]},
}


def lead(raw=None, js=JSON):
    ld = parse_card(raw or RAW)
    if js:
        apply_json(ld, js)
    return ld


def test_money():
    assert parse_money("Rs. 7.5 - 9 Lakh") == 750000
    assert parse_money("Rs. 4,300 - 5,600") == 4300
    assert parse_money("Rs. 1,000 to 3,000") == 1000
    assert parse_money("Above 5 Lakh") == 500000
    assert parse_money("Upto 1,000") == 0
    assert parse_money("") is None


def test_small_parsers():
    assert parse_quantity("5000 Box") == (5000, "box")
    assert parse_quantity("1 box of 100 pair")[0] == 1
    assert parse_quantity("") == (None, None)
    assert parse_age_minutes("6 mins ago") == 6
    assert parse_age_minutes("1 hr ago") == 60
    assert parse_age_minutes("Just now") == 0
    assert parse_member_months("10+ years") == 120
    assert parse_member_months("1 month") == 1


def test_parse_card_and_json():
    ld = lead()
    assert ld.lead_id == "156592602146"
    assert (ld.city, ld.state, ld.country) == ("Jaipur", "Rajasthan", "India")
    assert ld.category == "Disposable Gloves > Examination Gloves"
    assert ld.quantity == 5000 and ld.unit == "box"
    assert ld.order_value == 750000
    assert ld.mobile_verified and ld.email_verified and ld.gst and ld.whatsapp
    assert ld.business_type == "Wholesaler" and ld.member_months == 120
    assert "Buys" not in ld.fields and "Gauze" not in ld.lead_text


def test_match():
    d = evaluate(lead(), RULES)
    assert d.match, d.reasons


def _variant(**changes):
    raw = {**RAW, **changes}
    return raw


def test_old_layout_still_works():
    retail = _variant(text=RAW["text"] + "\nThis might be a retail lead")
    small = _variant(rows=[["Quantity", ": 20 Box", ""]] + RAW["rows"][1:])
    cheap = _variant(rows=[r if r[0] != "Order Value" else ["Order Value", ": Rs. 4,300 - 5,600", ""] for r in RAW["rows"]])
    other = _variant(title="Copper Wire", category=["Wires"],
                     rows=[r for r in RAW["rows"] if r[0] not in ("Material",)])
    cases = [
        (lead(retail), "retail lead"),
        (lead(small), "quantity 20"),
        (lead(cheap), "order value"),
        (lead(other), "none of the product words"),
        (lead(js={**JSON, "ETO_OFR_BUYER_IS_MOB_VERF": "0"}), "mobile not verified"),
        (lead(js={**JSON, "GLUSR_STATE": "Kerala"}), "excluded location"),
        (lead(js={**JSON, "GLUSR_COUNTRY": "Nepal"}), "not in allowed countries"),
        (lead(js={**JSON, "GL_BIZ_TYPE": "Retailer"}), "business type"),
        (lead(js={**JSON, "GLUSR_USR_MEMBERSINCE": "3 months"}), "member only"),
    ]
    for ld, why in cases:
        d = evaluate(ld, RULES)
        assert not d.match, why
        assert why in d.reasons[-1], (why, d.reasons)


def test_buys_list_does_not_trigger_keywords():
    # "Gauze" is only in the buyer's Buys row; it must not count as a requirement keyword.
    d = evaluate(lead(), {"keywords": {"include_any": ["gauze"]}})
    assert not d.match


def test_empty_rules_accept_all():
    assert evaluate(lead(), {}).match


def test_buyer_requirements_from_card_and_json():
    from bot.parser import Lead, apply_json, parse_requirements
    assert parse_requirements("Requirements: 348|Calls: 6050|Replies: 24925") == 348
    assert parse_requirements("Requirements: 1,204") == 1204
    assert parse_requirements("") is None
    lead = Lead(lead_id="1", title="t", text="")
    apply_json(lead, {"eto_ofr_buyer_tot_requirement": "57"})
    assert lead.buyer_requirements == 57
